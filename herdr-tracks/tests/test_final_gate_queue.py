import json
import multiprocessing
import shlex
import subprocess
from types import SimpleNamespace
from pathlib import Path
import unittest

import _paths
from _snapshot_gh import snapshot_reply
import lead
import lead_run
import round_restart
import test_coordinator_watch as watch
from fake_herdr import FakeHerdr
from init_helpers import state_file
from test_lead_io import FakeRun, mk
from test_lead_run import GOOD_BUILD, GOOD_ISSUE, SNAP, ok, unknown_quota
from test_merge_conflict_queue import status
from test_red_by_tester_chain import chain_drive, val
from test_review_handoff_gate import GOOD, cmt
from test_two_stage_review import FINAL_FIXES, FINAL_PASS, TWO


class Forge(FakeRun):
    def __init__(self, issue, pr, behind, conflict=False):
        super().__init__()
        self.conflict = conflict
        self.issue, self.pr, self.behind = issue, pr, behind
        self.events = []
        self.merged = False
        self.head = "a" * 40
        self.reviewed = None
        self.suited = None

    def advance(self):
        self.behind = max(0, self.behind - 1)
        self.head = chr(ord(self.head[0]) + 1) * 40

    def reply(self, cmd, env=None):
        op = cmd[1:3]
        state = "MERGED" if self.merged else "OPEN"
        if op == ["issue", "view"]:
            return 0, {".body": GOOD_ISSUE, "state": '{"state":"CLOSED"}'}.get(cmd[-1], "[]")
        if op in (["issue", "comment"], ["pr", "comment"]):
            return 0, f"https://github.com/{self.repo}/issues/{self.issue}#issuecomment-1"
        if op == ["api", "graphql"]:
            if any("pageInfo" in arg for arg in cmd):
                info = dict(commits=[dict(oid=self.head)])
                if self.reviewed == self.head:
                    block = dict(GOOD, issue=self.issue, pr=self.pr, head_sha=self.head)
                    info["comments"] = [cmt(block, dict(login="fin-acct"), "## final-r1 最後把關")]
                return 0, snapshot_reply(cmd[1:], info)
            if self.conflict and self.behind:
                return status(mergeable="CONFLICTING", mss="DIRTY", queue=False, sha=self.head)
            return status(state=state, queue=False, sha=self.head)
        if cmd[1] == "api" and cmd[2].endswith("/commits/" + self.head):
            author = dict(email="1002+bld@users.noreply.github.com")
            return 0, json.dumps(dict(commit=dict(message=f"docs(x): 說明（#{self.issue}）", author=author), files=[]))
        if any("/compare/" in a for a in cmd):
            if getattr(self, "predecessor", None) and self.predecessor.is_set() and self.head == "a" * 40:
                self.behind = 1
            self.events.append("compare")
            return 0, json.dumps(dict(behind_by=self.behind))
        if op == ["pr", "update-branch"] or any(a.endswith("/update-branch") or a.endswith("/merges") for a in cmd):
            assert "--rebase" not in cmd
            if self.conflict and self.behind:
                return 1, "HTTP 409: Merge conflict"
            self.events.append("sync")
            if getattr(self, "pause_sync", False):
                self.observe("sync")
            self.advance()
            return 0, json.dumps(dict(sha=self.head, message="accepted"))
        if any("/statuses" in a for a in cmd):
            row = dict(context="full-suite", sha=self.head, state="success",
                       creator=dict(login="fin-acct"), description="test --all (exit 0) tests=42")
            return 0, json.dumps([[row]] if self.head in (self.reviewed, self.suited) else [[]])
        if op == ["pr", "merge"]:
            if getattr(self, "completed", None):
                self.observe("merging")
            self.events.append("merge")
            self.merged = True
            if getattr(self, "completed", None):
                self.completed.set()
        if op in (["pr", "list"], ["pr", "view"]):
            info = dict(SNAP, number=self.pr, state=state, baseRefName="agent", headRefOid=self.head,
                        headRefName=f"feat/{self.issue}-demo", body=SNAP["body"].replace("#7", f"#{self.issue}"))
            return 0, json.dumps([info] if cmd[2] == "list" else info)
        return super().reply(cmd, env)


def git(path, *args):
    return subprocess.check_output(["git", "-C", path, *args], text=True, stderr=subprocess.PIPE).strip()


class GitForge(Forge):
    def __init__(self, ws, *, file_changes=False):
        super().__init__(7, 12, 1)
        self.remote = Path(ws, "remote")
        self.wt = Path(ws, "worktree/7/demo")
        self.dispatched = []
        git(ws, "init", "-b", "agent", self.remote)
        git(self.remote, "config", "user.name", "test")
        git(self.remote, "config", "user.email", "test@example.invalid")
        git(self.remote, "commit", "--allow-empty", "-m", "initial")
        git(self.remote, "switch", "-c", "feat/7-demo")
        if file_changes:
            (self.remote / "feature.txt").write_text("feature\n")
            git(self.remote, "add", "feature.txt")
        git(self.remote, "commit", "--allow-empty", "-m", "feature")
        self.head = git(self.remote, "rev-parse", "HEAD")
        git(self.remote, "switch", "agent")
        if not file_changes:
            git(self.remote, "commit", "--allow-empty", "-m", "base")
        src = Path(ws, "src")
        git(ws, "clone", self.remote, src)
        git(src, "worktree", "add", "-b", "feat/7-demo", self.wt, "origin/feat/7-demo")

    def advance(self):
        git(self.remote, "switch", "feat/7-demo")
        git(self.remote, "merge", "--no-ff", "--no-edit", "agent")
        self.head = git(self.remote, "rev-parse", "HEAD")
        self.behind = 0


def execute(ws, forge, observe=lambda event: None, verdict=FINAL_PASS, *, base="agent", patch_id_fn=None,
            real_patch_id=False, repo_ws=None, run_issue=lead.run_issue, locked=False, run_suite=None):
    n = forge.issue
    io, _ = mk(forge)
    io.repo = forge.repo = f"org/repo-{Path(repo_ws or ws).name}"
    drive = chain_drive([ok(dict(GOOD_BUILD, pr=f"#{forge.pr}"))])
    drive.on("review-final", ok(verdict))

    def record_suite(args):
        if forge.suited == forge.head:
            return
        forge.suited = forge.head
        if isinstance(forge, GitForge):
            forge.dispatched.append((val(args, "--head"), git(val(args, "--worktree"), "rev-parse", "HEAD")))
        forge.events.append("suite-" + forge.head[0])

    def dispatch(argv):
        name = val(argv, "--name")
        task = Path(val(argv, "--task-file")).read_text()
        if "full_suite.py --pr" in task:
            record_suite(shlex.split(task.split("full_suite.py --pr", 1)[1].splitlines()[0]))
        if "review-final" in name:
            forge.reviewed = forge.head
            forge.events.append("final-" + forge.head[0])
            observe("final")
            if getattr(forge, "running", False):
                observe("running")
                return 5, json.dumps({"status": "running", "agent_status": "working"})
        elif "builder" in name and (getattr(forge, "resumed", False) or len(drive.tasks.get(name, []))):
            forge.events.append("builder")
            observe("builder")
            forge.advance()
        elif "review-spec" in name:
            if getattr(forge, "slow_spec", False) and "sync" in forge.events:
                if forge.exhausted:
                    observe("retry")
                    forge.slow_spec = False
                else:
                    if int(val(argv, "--poll-s")):
                        forge.exhausted = True
                        observe("budget")
                    return 5, json.dumps({"status": "running", "agent_status": "working"})
            else:
                observe("spec")
        return drive(argv)

    def shell(argv, **kw):
        if any(str(arg).endswith("full_suite.py") for arg in argv):
            if run_suite:
                return run_suite(argv)
            record_suite(argv)
            return 0, "test --all (exit 0) tests=42"
        if isinstance(forge, GitForge) and argv[0] == "git":
            proc = subprocess.run(argv, cwd=forge.wt if forge.wt.exists() else ws, text=True, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, **kw)
            return proc.returncode, proc.stdout
        return 0, ""

    unknown_quota(ws)
    runner = lead_run.Runner(io, dispatch, shell,
                             lambda pr: lead_run.fetch_snapshot(io, io.repo, pr, runner.wt_path),
                             TWO, n, "demo", io.repo, ws, ws, str(Path(ws, ".box")),
                             "herdr_drive.py", "w1", base=base, herdr_run=FakeHerdr(),
                             add="worktree-add.sh", prune="worktree-prune.sh",
                             patch_id_fn=None if real_patch_id else patch_id_fn or (lambda: forge.head))
    if locked:
        io.box = str(Path(ws, ".box"))
        round_restart.update_state(io.box, n, created_branch=runner.branch)
        args = SimpleNamespace(ws=ws, issue=n, test_host=None, ignore_pr=[], decision=None,
                               abandon=None, max_failures=1, require_dispatch=False)
        code = lead_run.run_locked(runner, io, args, io.box, TWO,
                                   None, None, None, io.repo)
        return code, forge.events
    runner.bind(io)
    result = run_issue(n, io, max_failures=1)
    return lead_run.exit_code(result["status"]), result


class SyncTest(unittest.TestCase):
    def test_compare_502_waits_before_final_without_escalation(self):
        class Unavailable(Forge):
            def reply(self, cmd, env=None):
                if any("/compare/" in arg for arg in cmd):
                    self.events.append("compare")
                    return 1, "gh: Bad Gateway (HTTP 502)"
                if "compare" in self.events and cmd[1:3] in (["issue", "comment"], ["issue", "edit"]):
                    self.events.append("report")
                return super().reply(cmd, env)

        forge = Unavailable(7, 12, 0)
        code, result = execute(_paths.tmpdir(), forge, run_issue=lead.run_issue_safe)
        self.assertEqual(code, 4, result)
        self.assertEqual((result["status"], result["reason"]), ("waiting", "running"))
        self.assertIn("HTTP 502", result["detail"])
        self.assertIn("compare", forge.events)
        self.assertEqual(set(forge.events), {"compare"})

    def test_unreachable_synced_head_stops_dispatch(self):
        ws = _paths.tmpdir()
        forge = GitForge(ws)
        git(forge.wt, "remote", "set-url", "origin", str(Path(ws, "missing")))
        try:
            code, result = execute(ws, forge)
        except lead_run.Waiting as wait:
            code, result = 5, wait.reason
        self.assertIn("sync", forge.events)
        self.assertFalse([e for e in forge.events if e.startswith(("suite-", "final-", "merge"))])
        self.assertNotEqual(code, 0, result)

    def test_worktree_matches_synced_head_at_dispatch(self):
        ws = _paths.tmpdir()
        forge = GitForge(ws)
        code, result = execute(ws, forge)
        self.assertIn("sync", forge.events)
        self.assertEqual(forge.dispatched, [(forge.head, forge.head)], result)
        self.assertEqual(code, 0, result)

    def test_sync_and_recheck_before_suite_and_final(self):
        ws = _paths.tmpdir()
        forge = Forge(7, 12, 2)
        code, result = execute(ws, forge)
        self.assertEqual([e for e in forge.events if e != "compare"],
                         ["sync", "sync", "suite-c", "final-c", "merge"], result)
        self.assertEqual(code, 0, result)
        state = json.loads(Path(ws, ".box/lead-7.state.json").read_text())
        self.assertEqual(state.get("fix_rounds", 0), 0)

    def test_conflict_returns_to_builder_before_final(self):
        forge = Forge(7, 12, 1, conflict=True)
        code, result = execute(_paths.tmpdir(), forge)
        self.assertEqual([e for e in forge.events if e != "compare"],
                         ["builder", "suite-b", "final-b", "merge"], result)
        self.assertEqual(code, 0, result)


def worker(ws, n, channel, mode, merged, repo_ws):
    forge = Forge(n, n + 5, int(mode in ("sync", "slow-spec")))
    forge.slow_spec = mode == "slow-spec"
    forge.exhausted = False
    forge.pause_sync = mode == "sync"
    forge.running = mode == "running"

    def observe(event):
        if event in ("running", "budget"):
            channel.send(event)
        if event == "retry":
            channel.recv()
        if event in ("spec", "final", "builder", "merging", "sync"):
            channel.send(event)
            if event != "spec":
                channel.recv()

    forge.observe = observe
    forge.predecessor = merged if n == 7 else None
    forge.completed = merged if n == 8 else None
    try:
        code, result = execute(ws, forge, observe, FINAL_FIXES if mode == "return" else FINAL_PASS,
                               repo_ws=repo_ws)
    except lead_run.Waiting as wait:
        if forge.exhausted and wait.reason == "running":
            channel.recv()
            raise
        if not forge.running or wait.reason != "running":
            raise
        channel.recv()
        return
    channel.send((code, result, forge.events))
    if forge.running:
        channel.recv()


class QueueTest(unittest.TestCase):
    def setUp(self):
        self.ws = _paths.tmpdir()
        self.context = multiprocessing.get_context("spawn")
        self.merged = self.context.Event()

    def start(self, n, mode="pass", ws=None):
        channel, child = self.context.Pipe()
        proc = self.context.Process(target=worker, args=(ws or self.ws, n, child, mode, self.merged, self.ws))
        proc.start()
        child.close()
        self.addCleanup(channel.close)
        self.addCleanup(proc.join, 5)
        self.addCleanup(proc.kill)
        self.assertEqual(self.receive(channel), "spec")
        return proc, channel

    def receive(self, channel):
        self.assertTrue(channel.poll(15), "派工逾時")
        return channel.recv()

    def pair(self, mode):
        owner, first = self.start(8, mode)
        self.assertEqual(self.receive(first), "final")
        _, second = self.start(7)
        return owner, first, second

    def finish(self, channel):
        channel.send("continue")
        outcome = self.receive(channel)
        self.assertIsInstance(outcome, tuple, outcome)
        code, result, events = outcome
        self.assertEqual(code, 0, result)
        self.assertEqual(sum(e.startswith("final-") for e in events), 1, events)
        self.assertEqual(events.count("merge"), 1, events)
        return events

    def test_serial_until_merge(self):
        _, first, second = self.pair("pass")
        if second.poll(1):
            self.fail(f"前一個 PR 把關中就收到 {second.recv()}")
        first.send("continue")
        self.assertEqual(self.receive(first), "merging")
        self.assertFalse(second.poll(1), "前一個 PR 尚未合併就派工")
        self.finish(first)
        event = self.receive(second)
        while event == "spec":
            event = self.receive(second)
        self.assertEqual(event, "final")
        self.assertIn("sync", self.finish(second))

    def test_killed_owner_releases_waiter(self):
        owner, _, second = self.pair("pass")
        premature = second.poll(1)
        owner.kill()
        owner.join(5)
        self.assertFalse(owner.is_alive())
        self.assertEqual(self.receive(second), "final")
        self.finish(second)
        self.assertFalse(premature, "持有者被強制結束前已派工")

    def test_same_target_across_workspaces(self):
        owner, first = self.start(8)
        self.assertEqual(self.receive(first), "final")
        _, second = self.start(7, ws=_paths.tmpdir())
        if second.poll(1):
            self.fail(f"不同工作區同時把關 {second.recv()}")
        owner.kill()
        owner.join(5)
        self.assertFalse(owner.is_alive())
        self.assertEqual(self.receive(second), "final")
        self.finish(second)

    def test_synced_spec_poll_budget_keeps_lock_until_merge(self):
        owner, first = self.start(8, "slow-spec")
        self.assertEqual(self.receive(first), "budget")
        _, second = self.start(7)
        self.assertTrue(owner.is_alive())
        if second.poll(2):
            self.fail(f"同步後第一段審查仍在執行，第二個 PR 已派工 {second.recv()}")
        first.send("continue")
        self.assertEqual(self.receive(first), "final")
        first.send("continue")
        self.assertEqual(self.receive(first), "merging")
        self.assertFalse(second.poll(1))
        self.assertIn("sync", self.finish(first))
        event = self.receive(second)
        while event == "spec":
            event = self.receive(second)
        self.assertEqual(event, "final")
        self.finish(second)

    def test_running_final_keeps_lock_until_killed(self):
        owner, first = self.start(8, "running")
        self.assertEqual(self.receive(first), "final")
        first.send("continue")
        self.assertEqual(self.receive(first), "running")
        _, second = self.start(7)
        self.assertTrue(owner.is_alive())
        if second.poll(1):
            self.fail(f"最後把關回傳 5 後第二個 PR 已派工 {second.recv()}")
        owner.kill()
        owner.join(5)
        self.assertFalse(owner.is_alive())
        self.assertEqual(self.receive(second), "final")
        self.finish(second)

    def test_return_releases_before_builder_finishes(self):
        _, first, second = self.pair("return")
        premature = second.poll(1)
        first.send("continue")
        self.assertEqual(self.receive(first), "builder")
        self.assertEqual(self.receive(second), "final")
        self.finish(second)
        self.assertFalse(premature, "把關尚未退回就已派工")

    def test_watch_excludes_lead_waiting_for_pr(self):
        _, _, second = self.pair("pass")
        second.poll(1)
        monitor = watch.WatchTest()
        monitor.ws = self.ws
        monitor.state = state_file(self.ws)
        watch.running().save(monitor.state)
        monitor.herdr = watch.FakeHerdr({"i7-claude-lead": watch.WORK})
        monitor.report = None
        self.assertEqual(monitor.poll(100), "")
        self.assertNotIn("#7 疑似卡住", monitor.poll(3700))
        state = Path(self.ws, ".box/lead-7.state.json").read_text()
        self.assertRegex(state, r"(?i)wait|等待|queue|排隊")
        self.assertRegex(state, r"\b13\b")

    def test_sync_already_holds_lock(self):
        _, first = self.start(8, "sync")
        self.assertEqual(self.receive(first), "sync")
        _, second = self.start(7)
        self.assertFalse(second.poll(1), "同步中不應派第二個 PR 把關")
        first.send("continue")
        event = self.receive(first)
        while event == "spec":
            event = self.receive(first)
        self.assertEqual(event, "final")
        self.assertFalse(second.poll(1), "同步到把關之間不應釋放")
