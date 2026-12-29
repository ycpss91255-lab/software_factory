import json
import subprocess
from pathlib import Path

from test_approve_in_process import ApprovalCase, Screens


class SyncLogin(Screens):
    def __init__(self):
        super().__init__({})
        self.tasks = []
        self.decisions = []

    def drive(self, argv):
        if self.built and argv[argv.index("--name") + 1].endswith("-builder"):
            self.tasks.append(Path(argv[argv.index("--task-file") + 1]).read_text())
            return 3, json.dumps(dict(status="blocked", reason="login_required"))
        return super().drive(argv)

    def run(self, argv, **kw):
        if argv[:4] == ["gh", "api", "-X", "PUT"] and argv[4].endswith("/update-branch"):
            return subprocess.CompletedProcess(argv, 1, "", "HTTP 409 conflict")
        return super().run(argv, **kw)

    def gh(self, args, env):
        if args[0] == "api" and "/compare/" in args[1]:
            return '{"behind_by":1}'
        if args[:2] == ["issue", "view"] and "comments" in args:
            return json.dumps(self.decisions)
        out = super().gh(args, env)
        if args[:2] == ["issue", "view"]:
            return json.dumps(dict(json.loads(out), comments=[dict(c, author=dict(login=c['author'])) for c in self.decisions]))
        return out


class SyncEscalationTest(ApprovalCase):
    def test_sync_login_escalation_rebuilds_task_after_decision(self):
        tmp = self.scenario({})
        self.screen = SyncLogin()
        rc, result = self.cli(tmp)
        self.assertEqual(rc, 2, result)
        self.assertIn("ready-for-human", result["report"])
        original, = self.screen.tasks
        text = "登入已完成，保留兩邊的同步案例"
        self.assertNotIn(text, original)
        self.screen.decisions.append(dict(author="lead-acct", body=(
            f"coordinator 決定（2026-12-24）\n\n決定：{text}\n類型：approve\n\n"
            "[decision:coordinator-0123456789]\n")))
        rc, result = self.cli(tmp)
        self.assertEqual(rc, 2, result)
        self.assertEqual(len(self.screen.tasks), 2)
        self.assertIn(text, self.screen.tasks[-1])
