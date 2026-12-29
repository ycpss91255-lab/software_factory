import subprocess
from pathlib import Path

from test_approve_in_process import ApprovalCase
from test_lead_sync_escalation import SyncLogin


class SyncTimeout(SyncLogin):
    offline = False
    failures = 0

    def drive(self, argv):
        if self.built and not self.tasks and argv[argv.index("--name") + 1].endswith("-builder"):
            self.tasks.append(Path(argv[argv.index("--task-file") + 1]).read_text())
            self.offline = True
            raise KeyboardInterrupt
        return super().drive(argv)

    def run(self, argv, **kw):
        if self.offline and argv[:3] == ["gh", "issue", "view"]:
            self.failures += 1
            return subprocess.CompletedProcess(argv, 1, "", "HTTP 503")
        return super().run(argv, **kw)


class SyncTimeoutTest(ApprovalCase):
    def test_sync_timeout_rebuilds_task_with_new_decision(self):
        tmp = self.scenario({})
        self.screen = SyncTimeout()
        with self.assertRaises(KeyboardInterrupt):
            self.cli(tmp)
        settings = Path(tmp, "p_ws", ".herdr-tracks", "settings")
        settings.mkdir(parents=True, exist_ok=True)
        (settings / "issue_lint_since.json").write_text('{"key":"issue_lint_since","value":"9"}')
        rc, result = self.cli(tmp)
        self.assertGreater(self.screen.failures, 60, result)
        self.assertEqual(rc, 3, result)
        self.assertIn("needs-coordinator", result["report"])
        self.screen.offline = False
        text = "連線已恢復，保留同步測試"
        self.screen.decisions.append(dict(author="lead-acct", body=(
            f"coordinator 決定（2026-12-29）\n\n決定：{text}\n類型：approve\n\n"
            "[decision:coordinator-0123456789]\n")))
        rc, result = self.cli(tmp)
        self.assertEqual(rc, 2, result)
        self.assertEqual(len(self.screen.tasks), 2)
        self.assertNotIn(text, self.screen.tasks[0])
        self.assertTrue(text in self.screen.tasks[1], "重新派工缺少連線恢復後的新決定")
