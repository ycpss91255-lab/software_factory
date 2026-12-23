import json
import subprocess
import unittest
from pathlib import Path

import _paths
import test_final_gate_queue as queue
from test_final_gate_queue import git, lead, lead_run, val


class SyncForge(queue.GitForge):
    def __call__(self, cmd, env=None, stdin=None):
        if cmd[1:3] == ["issue", "comment"]:
            self.messages.append(stdin)
        return super().__call__(cmd, env, stdin)


class PendingSyncTest(unittest.TestCase):
    def prepare(self):
        self.ws = _paths.tmpdir()
        self.forge = SyncForge(self.ws)
        self.forge.conflict = True
        self.forge.messages = []
        self.tasks = []
        self.events = []
        self.initial = self.forge.head

    def execute(self, action):
        forge = self.forge
        io, _ = queue.mk(forge)
        io.repo = forge.repo = f"org/repo-{Path(self.ws).name}"
        drive = queue.chain_drive()
        drive.on("review-final", queue.ok(queue.FINAL_PASS))

        def dispatch(argv):
            name = val(argv, "--name")
            task = Path(val(argv, "--task-file")).read_text()
            if "builder" in name and "git merge --no-edit origin/agent" in task:
                self.events.append("sync")
                self.tasks.append(task)
                if action == "approval":
                    screen = "Would you like to run the following command?\n\n  $ git status\n\n› 1. Yes, proceed (y)\n"
                    return 3, json.dumps(dict(status="blocked", reason="approval_prompt", screen=screen))
                if action == "wait":
                    return 5, json.dumps(dict(status="running", agent_status="working"))
                if action == "push":
                    git(forge.wt, "push", "origin", "HEAD:feat/7-demo")
                    forge.head = git(forge.remote, "rev-parse", "feat/7-demo")
                    forge.behind = 0
                if action == "unchanged":
                    forge.behind = 0
            else:
                self.events.append(name)
                if "review-final" in name:
                    forge.reviewed = forge.head
                    if forge.head == self.initial:
                        forge.behind = 1
            return drive(argv)

        def shell(argv, **kw):
            if argv[0] != "git":
                return 0, ""
            proc = subprocess.run(argv, cwd=forge.wt, text=True, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, **kw)
            return proc.returncode, proc.stdout

        runner = lead_run.Runner(io, dispatch, shell,
                                 lambda pr: lead_run.fetch_snapshot(io, io.repo, pr, runner.wt_path),
                                 queue.TWO, 7, "demo", io.repo, self.ws, self.ws, str(Path(self.ws, ".box")),
                                 "herdr_drive.py", "w1", base="agent", herdr_run=queue.FakeHerdr(),
                                 add="worktree-add.sh", prune="worktree-prune.sh", patch_id_fn=lambda: "same")
        runner.bind(io)
        try:
            result = lead.run_issue(7, io, max_failures=1)
        except lead_run.Waiting as wait:
            return lead_run.exit_code("waiting"), wait
        return lead_run.exit_code(result["status"]), result

    def start_sync(self):
        code, result = self.execute("wait")
        self.assertEqual(code, 4, result)
        self.assertEqual(self.events[-1], "sync", self.events)
        self.events.clear()

    def test_resume_twice_for_same_sync(self):
        for at_merge in (True, False):
            with self.subTest(at_merge=at_merge):
                self.prepare()
                self.forge.behind = 0 if at_merge else 1
                self.check_resume(at_merge)

    def check_resume(self, at_merge):
        self.start_sync()
        forge = self.forge
        self.assertEqual(forge.reviewed, self.initial if at_merge else None)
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
        self.assertEqual(state["sync_rounds"], 1)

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
