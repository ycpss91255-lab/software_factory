import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import _paths
import test_final_gate_queue as queue
from test_final_gate_queue import git, lead, lead_run, val
from test_lead_run import unknown_quota


class SyncForge(queue.GitForge):
    decision = None
    relay = None

    def __call__(self, cmd, env=None, stdin=None):
        if cmd[1:3] == ["issue", "comment"]:
            self.messages.append(stdin)
        return super().__call__(cmd, env, stdin)

    def reply(self, cmd, env=None):
        if cmd[1:3] == ["pr", "merge"]:
            git(self.remote, "merge", "--no-ff", "--no-edit", "feat/7-demo")
            pr = dict(state="MERGED", headRefOid=self.head, baseRefName="agent",
                      mergeCommit=dict(oid=git(self.remote, "rev-parse", "HEAD")))
            (self.remote.parent / "pr.json").write_text(json.dumps(pr))
        if self.decision and cmd[1:3] == ["issue", "view"] and "comments" in cmd:
            return 0, json.dumps([dict(author="lead-acct", body=body)
                                  for body in (self.decision, self.relay) if body])
        return super().reply(cmd, env)


class PendingSyncTest(unittest.TestCase):
    def prepare(self):
        self.ws = _paths.tmpdir()
        self.forge = SyncForge(self.ws)
        self.config = None
        listing = json.dumps(dict(result=dict(agents=[], tabs=[])))
        for name, body in (("herdr", f"echo '{listing}'"), ("gh", """case "$1" in
auth) echo fake ;;
pr) cat "$(dirname "$0")/pr.json" ;;
issue) echo '{"state":"CLOSED"}' ;;
*) exit 1 ;;
esac""")):
            script = Path(self.ws, name)
            script.write_text("#!/bin/sh\n" + body + "\n")
            script.chmod(0o755)
        self.forge.conflict = True
        self.forge.messages = []
        self.tasks = []
        self.events = []
        self.waiting_writer = None
        self.initial = self.forge.head

    def prepare_conflict(self):
        forge = self.forge
        self.config = str(Path(self.ws, "config.toml"))
        Path(self.config).write_text("[forge.accounts]\n" + "".join(
            f'{role} = "{queue.TWO["accounts"][role]}"\n' for role in ("builder", "test_writer")))
        self.file = "tests/test_sync.py"
        Path(self.ws, "src/.git/info/exclude").write_text("__pycache__/\n")
        for repo, side in ((forge.remote, "base"), (forge.wt, "feature")):
            path = repo / self.file
            path.parent.mkdir()
            path.write_text("import unittest\nfrom pathlib import Path\nfrom tempfile import TemporaryDirectory\n\n"
                            f"class Sync_{side}(unittest.TestCase):\n"
                            f"    def test_{side}(self):\n"
                            "        with TemporaryDirectory() as tmp:\n"
                            f"            self.assertFalse((Path(tmp) / '{side}').exists())\n")
            git(repo, "add", self.file)
            git(repo, "-c", "user.name=test", "-c", "user.email=test@example.invalid",
                "commit", "-m", "test(sync): red — 同步（#7）")
        git(forge.wt, "fetch", "origin")
        git(forge.wt, "push", "origin", "HEAD:feat/7-demo")
        self.initial = forge.head = git(forge.wt, "rev-parse", "HEAD")
        self.start_sync()

    def execute(self, *actions):
        replies = iter(actions)
        forge = self.forge
        io, _ = queue.mk(forge)
        io.repo = forge.repo = f"org/repo-{Path(self.ws).name}"
        drive = queue.chain_drive()
        drive.on("review-final", queue.ok(queue.FINAL_PASS))

        def dispatch(argv):
            name = val(argv, "--name")
            task = Path(val(argv, "--task-file")).read_text()
            if "builder" in name and ("git merge --no-edit origin/agent" in task or "已交接紅燈測試" in task):
                self.events.append("sync")
                self.tasks.append(task)
                action = next(replies)
                if action == "permission":
                    denied = dict(queue.GOOD_BUILD, status="tests_wrong", pr="", blockers=["缺少同步案例"],
                                  needs_decision=action)
                    return 0, json.dumps(queue.ok(denied)[1])
                if action in ("tests_wrong", "red_conflict"):
                    if action == "red_conflict":
                        proc = subprocess.run([sys.executable, "-I", Path(lead_run.__file__).with_name("merge_base.py"),
                                               "--worktree", forge.wt], capture_output=True, text=True)
                        self.assertEqual(proc.returncode, 3, (proc.stdout, proc.stderr))
                        self.assertEqual(json.loads(proc.stdout)["status"], action)
                    reason = self.file if action == "red_conflict" else "缺少同步案例"
                    wrong = dict(queue.GOOD_BUILD, status=action, pr="", blockers=[reason], needs_decision="none")
                    return 0, json.dumps(queue.ok(wrong)[1])
                if action == "approval":
                    screen = "  Would you like to run the following command?\n\n  $ git status\n\n› 1. Yes, proceed (y)\n"
                    return 3, json.dumps(dict(status="blocked", reason="approval_prompt", screen=screen))
                if action == "wait":
                    return 5, json.dumps(dict(status="running", agent_status="working"))
                if action == "blocked":
                    refused = dict(queue.GOOD_BUILD, status="blocked_real", blockers=["固定入口拒絕合併"])
                    return 0, json.dumps(queue.ok(refused)[1])
                if action == "push":
                    git(forge.wt, "push", "origin", "HEAD:feat/7-demo")
                    forge.head = git(forge.remote, "rev-parse", "feat/7-demo")
                    forge.behind = 0
                if action == "unchanged":
                    forge.behind = 0
            else:
                self.events.append(name)
                if "test-writer" in name and (actions == ("red_conflict",) or name == self.waiting_writer):
                    return 5, json.dumps(dict(status="running", agent_status="working"))
                if "test-writer" in name and "red_conflict" in actions:
                    (forge.wt / self.file).write_text("\n".join(
                        git(forge.wt, "show", f":{stage}:{self.file}") for stage in (2, 3)) + "\n")
                    git(forge.wt, "add", self.file)
                if "review-final" in name:
                    forge.reviewed = forge.head
                    if forge.head == self.initial:
                        forge.behind = 1
            return drive(argv)

        def shell(argv, **kw):
            if any(str(arg).endswith("full_suite.py") for arg in argv):
                forge.suited = forge.head
                return 0, "test --all (exit 0) tests=1"
            return lead_run._default_sh(argv, **kw)

        unknown_quota(self.ws)
        runner = lead_run.Runner(io, dispatch, shell,
                                 lambda pr: lead_run.fetch_snapshot(io, io.repo, pr, runner.wt_path),
                                 queue.TWO, 7, "demo", io.repo, self.ws, self.ws, str(Path(self.ws, ".box")),
                                 "herdr_drive.py", "w1", base="agent", herdr_run=queue.FakeHerdr(),
                                 config=self.config,
                                 prune=str(Path(lead_run.tool_paths.worktree_scripts(), "worktree-prune.sh")))
        runner.bind(io)
        try:
            with patch.dict(os.environ, PATH=self.ws + os.pathsep + os.environ["PATH"]):
                for key in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL"):
                    os.environ.pop(key, None)
                result = lead.run_issue(7, io, max_failures=1)
        except lead_run.Waiting as wait:
            return lead_run.exit_code("waiting"), wait
        return lead_run.exit_code(result["status"]), result

    def start_sync(self):
        code, result = self.execute("wait")
        self.assertEqual(code, 4, result)
        self.assertEqual(self.events[-1], "sync", self.events)
        self.events.clear()

    def start_third_cycle_sync(self, conflict=False):
        self.prepare()
        if conflict:
            self.prepare_conflict()
        else:
            self.start_sync()
        path = Path(self.ws, ".box/lead-7.state.json")
        state = json.loads(path.read_text())
        state.update(writer_cycle=3, writer_base=3, writers_done=3)
        path.write_text(json.dumps(state))
        return path

    def test_resumed_sync_tests_wrong_starts_fourth_cycle(self):
        path = self.start_third_cycle_sync()
        code, result = self.execute("tests_wrong", "wait")
        self.assertEqual(code, 4, result)
        self.assertEqual(json.loads(path.read_text())["writer_cycle"], 4)
        self.assertEqual(self.events, ["sync", "i7-codex-test-writer-r7", "i7-claude-test-writer-r8", "sync"])

    def test_resumed_sync_red_conflict_uses_third_cycle_writer(self):
        self.start_third_cycle_sync(conflict=True)
        code, result = self.execute("red_conflict")
        self.assertEqual(code, 4, result)
        self.assertEqual(self.events, ["sync", "i7-codex-test-writer-r5"])

    def test_resume_latest_sync_task_after_writer_feedback(self):
        self.prepare()
        code, result = self.execute("tests_wrong", "wait")
        self.assertEqual(code, 4, result)
        self.assertEqual(self.events[-4:], ["sync", "i7-codex-test-writer-r3", "i7-claude-test-writer-r4", "sync"])
        original, latest = self.tasks
        self.assertNotEqual(original, latest)
        self.events.clear()
        code, result = self.execute("wait")
        self.assertEqual(code, 4, result)
        self.assertEqual(self.events, ["sync"])
        self.assertEqual(self.tasks[-1], latest)

    def test_resume_interrupted_writer_before_sync(self):
        self.prepare()
        self.waiting_writer = "i7-claude-test-writer-r4"
        code, result = self.execute("tests_wrong")
        self.assertEqual(code, 4, result)
        self.assertEqual(self.events[-3:], ["sync", "i7-codex-test-writer-r3", "i7-claude-test-writer-r4"])
        self.events.clear()
        self.waiting_writer = None
        code, result = self.execute("wait")
        self.assertEqual(code, 4, result)
        self.assertEqual(self.events, ["i7-codex-test-writer-r3", "i7-claude-test-writer-r4", "sync"])

    def test_resume_sync_task_after_red_conflict_handoff(self):
        self.prepare()
        self.prepare_conflict()
        code, result = self.execute("red_conflict", "wait")
        self.assertEqual(code, 4, result)
        self.assertEqual(self.events, ["sync", "i7-codex-test-writer", "sync"])
        latest = self.tasks[-1]
        self.assertIn("已交接紅燈測試", latest)
        self.events.clear()
        code, result = self.execute("wait")
        self.assertEqual(code, 4, result)
        self.assertEqual(self.events, ["sync"])
        self.assertEqual(self.tasks[-1], latest)

    def test_new_decision_after_second_tests_wrong_reopens_writers_before_sync(self):
        self.prepare()
        code, result = self.execute("tests_wrong", "permission")
        self.assertEqual(code, 2, result)
        text = "補上同步案例後再重新合併"
        self.forge.decision = (f"coordinator 決定（2026-12-23）\n\n決定：{text}\n類型：approve\n\n"
                               "[decision:coordinator-0123456789]\n")
        self.events.clear()
        code, result = self.execute("wait")
        self.assertEqual(code, 4, result)
        self.assertEqual(self.events, ["i7-codex-test-writer-r5", "i7-claude-test-writer-r6", "sync"])
        self.assertIn(text, self.tasks[-1])

    def test_resume_twice_for_same_sync(self):
        for at_merge in (True, False):
            with self.subTest(at_merge=at_merge):
                self.prepare()
                self.forge.behind = 0 if at_merge else 1
                self.check_resume(at_merge)

    def check_resume(self, at_merge):
        self.start_sync()
        forge = self.forge
        if at_merge:
            self.assertEqual(forge.reviewed, self.initial)
        git(forge.wt, "-c", "user.name=test", "-c", "user.email=test@example.invalid",
            "merge", "--no-edit", "origin/agent")
        local = git(forge.wt, "rev-parse", "HEAD")
        self.assertNotEqual(local, self.initial)
        code, result = self.execute("approval")
        self.assertEqual(code, 4, (result, forge.messages[-1:]))
        self.assertIn("approvals.py handle", result.approve_cmd or "")
        self.assertEqual(self.events, ["sync"])
        code, result = self.execute("push")
        self.assertEqual(code, 0, result)
        self.assertEqual(self.tasks, [self.tasks[0]] * 3)
        self.assertEqual(self.events[:2], ["sync", "sync"])
        self.assertEqual(forge.reviewed, local)
        self.assertTrue(forge.merged)
        state = json.loads(Path(self.ws, ".box/lead-7.state.json").read_text())
        self.assertNotIn("pending_sync", state)

    def test_done_without_new_head_stops_before_review(self):
        self.prepare()
        code, result = self.execute("unchanged")
        self.assertEqual(len(self.tasks), 1)
        self.assertEqual(self.events[self.events.index("sync"):], ["sync"], result)
        self.assertEqual(code, 2, result)
        self.assertFalse(self.forge.merged)
        self.assertRegex(self.forge.messages[-1], r"(?i)head.*(未|沒|相同|不變)")

    def test_resumed_done_without_push_reports_unchanged_head(self):
        for at_merge in (True, False):
            with self.subTest(at_merge=at_merge):
                self.prepare()
                self.forge.behind = 0 if at_merge else 1
                self.check_unpushed()

    def check_unpushed(self):
        self.start_sync()
        forge = self.forge
        git(forge.wt, "-c", "user.name=test", "-c", "user.email=test@example.invalid",
            "merge", "--no-edit", "origin/agent")
        local = git(forge.wt, "rev-parse", "HEAD")
        self.assertNotEqual(local, self.initial)
        code, result = self.execute("unchanged")
        self.assertEqual(self.events, ["sync"], (result, forge.messages[-1:]))
        self.assertEqual(self.tasks, [self.tasks[0]] * 2)
        self.assertEqual(code, 2, result)
        self.assertNotIn("本機超前", forge.messages[-1])
        self.assertRegex(forge.messages[-1], r"(?i)head.*(未|沒|相同|不變)")
        self.assertEqual(git(forge.wt, "rev-parse", "HEAD"), local)
        self.assertFalse(forge.merged)

    def test_return_with_untyped_relay_after_blocked_sync_dispatches_builder_once(self):
        self.prepare()
        code, result = self.execute("blocked")
        self.assertEqual(code, 2, result)
        self.assertIn("固定入口拒絕合併", self.forge.messages[-1])
        text = "保留雙方的紅燈測試檔，再重新合併目標分支"
        self.forge.decision = (f"coordinator 決定（2026-12-23）\n\n決定：{text}\n類型：return\n\n"
                               "[decision:coordinator-0123456789]\n")
        self.forge.relay = (f"coordinator 決定（2026-12-23）\n\n決定：轉述前一則決定，{text}\n\n"
                            "[decision:coordinator-abcdef0123]\n")
        git(self.forge.wt, "-c", "user.name=test", "-c", "user.email=test@example.invalid",
            "merge", "--no-edit", "origin/agent")
        self.events.clear()
        code, result = self.execute("push")
        self.assertIn(text, self.tasks[-1])
        self.assertEqual([e for e in self.events if e == "sync" or "builder" in e], ["sync"])
        self.assertEqual(code, 0, result)
        self.assertTrue(self.forge.merged)

    def test_return_after_blocked_sync_dispatches_builder_once(self):
        for at_merge in (True, False):
            with self.subTest(at_merge=at_merge):
                self.prepare()
                forge = self.forge
                forge.behind = 0 if at_merge else 1
                code, result = self.execute("blocked")
                self.assertEqual(code, 2, result)
                self.assertEqual(self.events[-1], "sync")
                if at_merge:
                    self.assertEqual(forge.reviewed, self.initial)
                self.assertIn("固定入口拒絕合併", forge.messages[-1])
                text = "保留雙方的紅燈測試檔，再重新合併目標分支"
                forge.decision = (f"coordinator 決定（2026-12-23）\n\n決定：{text}\n類型：return\n\n"
                                  "[decision:coordinator-0123456789]\n")
                git(forge.wt, "-c", "user.name=test", "-c", "user.email=test@example.invalid",
                    "merge", "--no-edit", "origin/agent")
                local = git(forge.wt, "rev-parse", "HEAD")
                self.events.clear()
                code, result = self.execute("push")
                self.assertEqual(forge.head, local)
                self.assertIn(text, self.tasks[-1])
                self.assertEqual([e for e in self.events if e == "sync" or "builder" in e], ["sync"])
                self.assertEqual(code, 0, result)
                self.assertEqual(forge.reviewed, local)

    def test_new_decision_after_blocked_sync_reaches_the_builder(self):
        for at_merge in (True, False):
            with self.subTest(at_merge=at_merge):
                self.prepare()
                self.forge.behind = 0 if at_merge else 1
                self.check_decision()

    def check_decision(self):
        forge = self.forge
        code, result = self.execute("blocked")
        self.assertEqual(code, 2, result)
        self.assertEqual(self.events[-1], "sync", self.events)
        self.assertIn("固定入口拒絕合併", forge.messages[-1])
        text = "保留雙方的紅燈測試檔，再重新合併目標分支"
        self.assertNotIn(text, self.tasks[0])
        forge.decision = (f"coordinator 決定（2026-12-23）\n\n決定：{text}\n類型：approve\n\n"
                          "[decision:coordinator-0123456789]\n")
        git(forge.wt, "-c", "user.name=test", "-c", "user.email=test@example.invalid",
            "merge", "--no-edit", "origin/agent")
        local = git(forge.wt, "rev-parse", "HEAD")
        self.events.clear()
        code, result = self.execute("push")
        self.assertEqual(self.events[:1], ["sync"], result)
        self.assertEqual(len(self.tasks), 2)
        self.assertIn(text, self.tasks[1])
        self.assertEqual(code, 0, (result, forge.messages[-1:]))
        self.assertEqual(forge.reviewed, local)
        self.assertTrue(forge.merged)
        state = json.loads(Path(self.ws, ".box/lead-7.state.json").read_text())
        self.assertNotIn("pending_sync", state)

    def test_interrupted_return_sync_resumes_without_second_dispatch(self):
        for at_merge in (True, False):
            with self.subTest(at_merge=at_merge):
                self.prepare()
                self.forge.behind = 0 if at_merge else 1
                self.check_interrupted_return()

    def check_interrupted_return(self):
        forge = self.forge
        code, result = self.execute("blocked")
        self.assertEqual(code, 2, result)
        text = "保留雙方的紅燈測試檔，再重新合併目標分支"
        forge.decision = (f"coordinator 決定（2026-12-23）\n\n決定：{text}\n類型：return\n\n"
                          "[decision:coordinator-0123456789]\n")
        self.events.clear()
        code, result = self.execute("wait")
        self.assertEqual(code, 4, result)
        self.assertEqual([e for e in self.events if e == "sync" or "builder" in e], ["sync"])
        latest = self.tasks[-1]
        self.assertIn(text, latest)
        git(forge.wt, "-c", "user.name=test", "-c", "user.email=test@example.invalid",
            "merge", "--no-edit", "origin/agent")
        local = git(forge.wt, "rev-parse", "HEAD")
        self.events.clear()
        code, result = self.execute("push")
        self.assertEqual([e for e in self.events if e == "sync" or "builder" in e], ["sync"])
        self.assertEqual(self.tasks[-1], latest)
        self.assertEqual(code, 0, result)
        self.assertEqual(forge.reviewed, local)
        self.assertTrue(forge.merged)
        state = json.loads(Path(self.ws, ".box/lead-7.state.json").read_text())
        self.assertNotIn("pending_sync", state)
