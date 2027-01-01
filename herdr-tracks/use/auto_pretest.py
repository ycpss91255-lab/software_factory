import fcntl
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import time
import tomllib

import final_queue
import full_suite
import herdr_drive
import round_restart

HERE = Path(__file__).resolve().parent
TIMEOUT = 3600
TICK_S = 0.5
TIP_S = 2
RETRY_S = 60
KILL_S = 3
YOUNG_S = 10


class Evicted(Exception):
    def __init__(self, row):
        super().__init__(row["status"])
        self.row = row


def timeout(config):
    with open(config, "rb") as stream:
        forge = tomllib.load(stream).get("forge", {})
    return full_suite._limit(forge, "final_timeout_s", TIMEOUT)


def entries(box, key):
    waiting, active = [], []
    snapshots = {}
    for path in Path(box).glob("lead-*.state.json"):
        issue = int(path.name.split("-")[1].split(".")[0])
        state = round_restart.read_state(box, issue)
        ticket = state.get("final_ticket") or {}
        holder = state.get("active_final") or {}
        if ticket.get("key") == key and final_queue.position(state, snapshots) is not None:
            waiting.append(dict(issue=issue, pr=ticket["pr"], head=ticket["head"], number=ticket["number"]))
        elif holder.get("key") == key:
            active.append(dict(issue=issue, pr=holder["pr"], head=holder["head"], number=None))
    current = final_queue.owner(key)
    return [row for row in active if row["pr"] == current] + sorted(waiting, key=lambda row: row["number"])


def remaining(key, ahead):
    live = final_queue.numbers(key)
    current = final_queue.owner(key)
    return [row for row in ahead if row["number"] in live or row["pr"] == current]


def merged(box, ahead):
    for row in ahead:
        if not Path(round_restart.state_path(box, row["issue"])).exists():
            return True
        if round_restart.read_state(box, row["issue"]).get("final_merged") == row["pr"]:
            return True
    return False


def descendants(pid):
    found = []
    for path in Path(f"/proc/{pid}/task").glob("*/children"):
        try:
            children = list(map(int, path.read_text().split()))
        except OSError:
            continue
        for child in children:
            try:
                if os.getpgid(child) == os.getpgrp():
                    found += [child, *descendants(child)]
            except ProcessLookupError:
                continue
    return found


def send(pids, sig):
    for pid in pids:
        try:
            if os.getpgid(pid) == os.getpgrp():
                os.kill(pid, sig)
        except ProcessLookupError:
            continue


class Pretest:
    def __init__(self, box, key, config, sh, worktree, base):
        self.box, self.key, self.config = Path(box), key, str(config)
        self.sh, self.worktree, self.branch = sh, worktree, base
        self.report = self.box / f"final-pretest-{key[:12]}.json"
        self.lock = self.proc = self.seen = self.stopped = self.sha = None
        self.next_tick = self.next_tip = self.next_start = 0

    def __call__(self, number):
        now = time.monotonic()
        if now < self.next_tick:
            return
        self.next_tick = now + TICK_S
        report = self._read()
        row = report.get("evicted", {}).get(str(number))
        if row and self._tip() == report["base"]:
            raise Evicted(row)
        if self._lead():
            self._run(report)

    def _read(self):
        try:
            return json.loads(self.report.read_text())
        except (OSError, ValueError):
            return {}

    def _tip(self):
        now = time.monotonic()
        if now >= self.next_tip:
            ref = f"refs/heads/{self.branch}"
            rc, out = self.sh(["git", "-C", self.worktree, "--git-dir=.git", "ls-remote", "origin", ref], timeout=30)
            match = re.search(rf"^([0-9a-f]{{40}})\s+{re.escape(ref)}$", out, re.M)
            self.sha = match[1] if not rc and match else None
            self.next_tip = time.monotonic() + TIP_S
        return self.sha

    def _lead(self):
        if self.lock is None:
            lock = open(self.report.with_suffix(".lock"), "a")
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                lock.close()
                return False
            self.lock = lock
        return True

    def _run(self, report):
        base = self._tip()
        if not base:
            return
        rows = entries(self.box, self.key)
        if report.get("base") == base:
            rows = [row for row in rows if str(row["number"]) not in report["evicted"]]
        stable = self.seen == (base, rows)
        self.seen = (base, rows)
        if self.proc:
            if self.proc.poll() is None:
                young = time.monotonic() - self.started < YOUNG_S
                kept = rows if young else rows[:len(self.rows)]
                if self.stopped or self.base != base or (stable and kept != self.rows):
                    self._stop()
                return
            if not self.stopped:
                self._finish()
            self._forget()
            return
        if (not stable or (report.get("base"), report.get("rows")) == (base, rows)
                or time.monotonic() < self.next_start):
            return
        self.base, self.rows, self.started = base, rows, time.monotonic()
        self.out, self.err = (tempfile.TemporaryFile("w+", dir=self.box) for _ in range(2))
        holder = [] if rows[0]["number"] else ["--holder", str(rows[0]["pr"])]
        self.proc = subprocess.Popen(
            [sys.executable, "-I", str(HERE / "merge_pretest.py"), "--config", self.config,
             "--queue", ",".join(str(row["pr"]) for row in rows), "--auto", *holder],
            stdin=subprocess.DEVNULL, stdout=self.out, stderr=self.err)

    def _finish(self):
        self.out.seek(0)
        self.err.seek(0)
        found = {}
        for line in self.out:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            found[row["pr"]] = row
        complete = self.proc.returncode == 0
        evicted, ahead = {}, []
        for entry in self.rows:
            row = found.get(entry["pr"], {})
            if (row.get("head"), row.get("base")) != (entry["head"], self.base) or row["status"] == "skipped":
                complete = False
            elif row["status"] in ("passed", "assumed"):
                ahead.append(entry)
            elif entry["number"] is not None:
                evicted[str(entry["number"])] = dict(
                    entry, status=row["status"], base=self.base, alone=row["alone"],
                    failed_tests=row["failed_tests"], ahead=list(ahead))
        if not complete:
            self.next_start = time.monotonic() + RETRY_S
            detail = herdr_drive.redact(self.err.read()[-500:].strip())
            print(f"提前測試未完成，{RETRY_S} 秒後重試。{detail}", file=sys.stderr)
        rows = [row for row in self.rows if str(row["number"]) not in evicted]
        temp = self.report.with_suffix(".tmp")
        temp.write_text(json.dumps(dict(base=self.base, rows=rows if complete else [], evicted=evicted)))
        os.replace(temp, self.report)

    def _stop(self):
        now = time.monotonic()
        if not self.stopped:
            self.stopped = now
            self.proc.terminate()
        elif now - self.stopped >= KILL_S:
            send([*descendants(self.proc.pid), self.proc.pid], signal.SIGKILL)

    def _forget(self):
        self.out.close()
        self.err.close()
        self.proc = self.stopped = None

    def close(self):
        if self.proc:
            self._stop()
            try:
                self.proc.wait(KILL_S)
            except subprocess.TimeoutExpired:
                self._stop()
                self.proc.wait()
            self._forget()
        if self.lock:
            self.lock.close()
            self.lock = None
