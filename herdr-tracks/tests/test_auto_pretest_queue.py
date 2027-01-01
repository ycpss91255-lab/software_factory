import json
import multiprocessing
from multiprocessing.connection import wait
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

import test_final_gate_queue as gate
import test_merge_pretest as pretest


def run_lead(root, number, head, channel):
    os.setsid()
    os.environ.update(PATH=str(root) + os.pathsep + os.environ["PATH"],
                      HOME=str(root), TMPDIR=str(root), GH_TOKEN="fixture")
    class Forge(gate.GitForge):
        def __init__(self, issue, pr, behind):
            gate.Forge.__init__(self, issue, pr, behind)
            self.wt = root / f"worktree/{issue}/demo"
            self.dispatched = []

        def __call__(self, cmd, *args, **kwargs):
            if cmd[1:3] == ["issue", "comment"]:
                with (root / ".box/comments.jsonl").open("a") as log:
                    print(json.dumps([int(cmd[3]), kwargs.get("stdin", "")]), file=log)
            return super().__call__(cmd, *args, **kwargs)

        def reply(self, cmd, env=None):
            if self.admitted and any("/compare/" in arg for arg in cmd):
                self.admitted = False
                channel.send("admitted")
                channel.recv()
            path = next((arg for arg in cmd if "/branches/" in arg), "")
            enabled = (root / "merge-queue").exists()
            if "/rules/branches/" in path:
                rule = dict(type="merge_queue", parameters=dict(merge_method="MERGE"))
                return 0, json.dumps([rule] if enabled else [])
            if enabled and cmd[1:3] == ["api", "graphql"] and not any("pageInfo" in arg for arg in cmd):
                return gate.status(state="MERGED" if self.merged else "OPEN", sha=self.head)
            if path:
                tip = (root / "base").read_text()
                return 0, tip if "--jq" in cmd else json.dumps(dict(commit=dict(sha=tip)))
            return super().reply(cmd, env)

        def advance(self):
            gate.git(self.wt, "commit", "--allow-empty", "-m", "fix")
            gate.git(self.wt, "push", "-q", "origin", "HEAD")
            self.head = gate.git(self.wt, "rev-parse", "HEAD")
            path = root / str(number)
            path.write_text(json.dumps(dict(json.loads(path.read_text()), headRefOid=self.head)))

    forge = Forge(number + 6, number, 0)
    forge.head = head
    forge.admitted = False
    acquire = gate.final_queue.acquire

    def enter(*args, **kwargs):
        acquire(*args, **kwargs)
        forge.admitted = True

    def observe(event):
        if event == "final":
            with (root / f"finals-{number}").open("a") as log:
                log.write("x")
            return
        channel.send(event)

    create = gate.lead_run.Runner

    def runner(io, drive, shell, *args, **kwargs):
        def run(argv, **options):
            if any(str(arg).endswith("merge_pretest.py") for arg in argv):
                return gate.lead_run._default_sh(argv, **options)
            return shell(argv, **options)

        return create(io, drive, run, *args, config=str(root / "config.toml"), **kwargs)

    with patch.object(gate.lead_run, "Runner", runner), patch.object(gate.final_queue, "acquire", enter):
        try:
            code, result = gate.execute(str(root), forge, observe)
        except gate.lead_run.Waiting as wait:
            channel.send((wait.reason, str(wait), forge.events))
            return
    channel.send((code, result, forge.events))


class AutoQueue(unittest.TestCase):
    def setUp(self):
        self.repo = pretest.MergePretest()
        self.addCleanup(self.repo.doCleanups)
        self.repo.setUp()
        self.root = self.repo.root
        self.procs = {}
        config = self.repo.config
        config.write_text(config.read_text().replace("demo/project", f"org/repo-{self.root.name}"))

    def start(self, number):
        ctx = multiprocessing.get_context("spawn")
        parent, child = ctx.Pipe()
        proc = ctx.Process(target=run_lead, args=(self.root, number, self.repo.heads[number], child))
        proc.start()
        self.procs[number] = proc
        child.close()
        self.addCleanup(parent.close)
        self.addCleanup(proc.join, 60)
        self.addCleanup(self.stop, proc)
        self.expect(parent, "spec")
        return parent

    def stop(self, proc):
        proc.kill()
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass

    def expect(self, channel, event):
        self.assertTrue(channel.poll(60), f"未收到 {event}")
        actual = channel.recv()
        self.assertEqual(actual, event, actual)

    def wait_for(self, condition, message):
        deadline = time.monotonic() + 60
        while not condition():
            self.assertLess(time.monotonic(), deadline, message)
            time.sleep(0.1)

    def queue(self):
        first = self.start(3)
        self.expect(first, "admitted")
        second = self.start(1)
        state = self.root / ".box/lead-7.state.json"
        self.wait_for(lambda: state.exists() and json.loads(state.read_text()).get("waiting_for_pr") == 3,
                      "PR 1 未排到 PR 3 後方")
        return first, second, self.start(2)

    def prepare(self, conflict=False):
        self.repo.prepare(conflict=conflict)
        for n, head in self.repo.heads.items():
            issue = n + 6
            branch = f"feat/{issue}-demo"
            self.repo.git("worktree", "add", "-b", branch, str(self.root / f"worktree/{issue}/demo"), head)
            self.repo.git("push", "-q", "origin", branch)
            path = self.root / str(n)
            row = json.loads(path.read_text())
            row.update(headRefName=branch, body=f"Closes #{issue}", closingIssuesReferences=[dict(number=issue)])
            path.write_text(json.dumps(row))

    def test_automatic_pretest(self):
        self.prepare()
        first, second, third = self.queue()

        def tested():
            return any({"item1", "item2"} <= set(json.loads(path.read_text())[2])
                       for path in (self.root / "events").iterdir() if path.stat().st_size)

        self.wait_for(tested, "把關期間未自動測試兩個等待中的 PR")
        self.assertFalse(any(channel.poll() for channel in (first, second, third)))

    def contents(self):
        return [set(json.loads(path.read_text())[2])
                for path in (self.root / "events").iterdir() if path.stat().st_size]

    def predict_waiting(self):
        env = dict(os.environ, PATH=str(self.root) + os.pathsep + os.environ["PATH"],
                   HOME=str(self.root), TMPDIR=str(self.root), GH_TOKEN="fixture")
        subprocess.run([sys.executable, "-I", str(pretest.CLI), "--config", str(self.repo.config),
                        "--max-parallel", "2"], cwd=self.repo.src, env=env, capture_output=True, timeout=60)
        self.wait_for(lambda: any({"item1", "item2"} <= files for files in self.contents()),
                      "更新前沒有兩個等待者的預測")

    def test_base_update_recomputes(self):
        self.prepare()
        self.queue()
        self.predict_waiting()
        (self.repo.src / "item4").write_text("base")
        self.repo.git("add", "item4")
        self.repo.git("commit", "-m", "advance")
        self.repo.git("push", "-q", "origin", "agent")
        (self.root / "base").write_text(self.repo.git("rev-parse", "HEAD"))
        self.wait_for(lambda: any({"item1", "item2", "item4"} <= files for files in self.contents()),
                      "目標分支更新後未以最新內容重新預測")

    def test_interrupted_waiter_recomputes(self):
        self.prepare()
        owner, _, following = self.queue()
        self.predict_waiting()
        self.procs[1].kill()
        self.procs[1].join(60)
        self.wait_for(lambda: any("item2" in files and "item1" not in files for files in self.contents()),
                      "前面的 PR 中斷離開後，後面的 PR 未重新預測")
        self.assertFalse(following.poll(), "持有者仍在把關，後面的 PR 已取得順位")
        self.finish(owner)
        self.expect(following, "admitted")
        self.finish(following)

    def test_merge_queue_keeps_order_without_pretest(self):
        self.prepare()
        config = self.repo.config
        config.write_text(config.read_text().replace("[forge]", "[forge]\nfinal_timeout_s = 2"))
        (self.root / "merge-queue").touch()
        channels = self.queue()
        log = self.root / ".box/comments.jsonl"
        before = log.read_text()
        self.assertEqual(wait(channels, timeout=5), [], "啟用 merge queue 時順位改變")
        self.assertEqual(self.contents(), [])
        self.assertEqual(log.read_text(), before)

    def finish(self, channel):
        channel.send("continue")
        self.assertTrue(channel.poll(60), "未完成合併")
        code, result, events = channel.recv()
        self.assertEqual(code, 0, result)
        self.assertEqual(events.count("merge"), 1)

    def notice(self, number, reason):
        log = self.root / ".box/comments.jsonl"
        for line in log.read_text().splitlines():
            issue, body = json.loads(line)
            if issue == number + 6 and f"PR #{number}" in body and reason in body:
                self.assertNotIn("排隊位置不變", body)
                return True
        return False

    def test_failed_waiter_yields(self):
        self.prepare()
        (self.root / "fail").touch()
        owner, failed, following = self.queue()
        self.wait_for(lambda: self.notice(1, "failed"), "未通知 issue 7 預測失敗")
        self.finish(owner)
        self.expect(following, "admitted")
        self.finish(following)
        if failed.poll():
            self.assertNotEqual(failed.recv(), "admitted")

    def test_conflicting_waiter_yields(self):
        self.prepare(conflict=True)
        owner, earlier, conflict = self.queue()
        self.wait_for(lambda: self.notice(2, "conflict"), "未通知 issue 8 預測衝突")
        self.finish(owner)
        self.expect(earlier, "admitted")
        self.finish(earlier)
        self.assertTrue(conflict.poll(60), "衝突後仍在等待")
        outcome = conflict.recv()
        self.assertNotEqual(outcome, "admitted")
        if isinstance(outcome, tuple):
            self.assertNotIn("merge", outcome[2])

    def test_owner_timeout(self):
        self.prepare()
        config = self.repo.config
        config.write_text(config.read_text().replace("[forge]", "[forge]\nfinal_timeout_s = 5"))
        started = time.monotonic()
        owner, following, last = self.queue()
        self.expect(following, "admitted")
        self.assertGreaterEqual(time.monotonic() - started, 5, "期限前已讓位")
        owner.send("continue")
        self.assertTrue(owner.poll(60), "持有者逾時後未退出")
        reason, detail, events = owner.recv()
        self.assertEqual(reason, "running", detail)
        self.assertNotIn("merge", events)
        log = self.root / "finals-3"
        dispatched = log.read_text()
        self.finish(following)
        self.expect(last, "admitted")
        self.assertEqual(log.read_text(), dispatched, "移出後仍與後面的 PR 同時把關")
        self.finish(last)
        self.wait_for(lambda: any(self.notice(3, reason) for reason in ("timeout", "超時", "逾時")),
                      "未通知 issue 9 持有順位逾時")
