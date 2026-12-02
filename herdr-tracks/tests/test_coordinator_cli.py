"""coordinator 的命令列入口（#164）：dispatch、status、watch、report。以假的 herdr 與假的 launcher 測試。"""
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import coordinator  # noqa: E402

CFG = ('[roles]\ncoding="codex"\nsupervise="claude"\nreview="claude"\ntriage="claude"\nresearch="agy"\n'
       '[forge]\nrepo="o/r"\n[forge.accounts]\nadmin="adm"\nlead="lead-acct"\nbuilder="bld"\nreviewer="rev"\n')
URL = "https://example.invalid/o/r/issues/7#issuecomment-9"


def cli(argv, **kw):
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = coordinator.main(argv, **kw)
    return rc, buf.getvalue()


class Env(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.cfg = os.path.join(self.tmp, "c.toml")
        with open(self.cfg, "w", encoding="utf-8") as f:
            f.write(CFG)
        self.state = os.path.join(self.tmp, "s.json")


class DispatchTest(Env):
    def test_dispatch_launches_lead_with_lead_run_command_and_saves_state(self):
        seen = {}

        def launcher(issue, config_path, workspace, cwd, gh_user, **kw):
            seen.update(issue=issue, config=config_path, workspace=workspace, cwd=cwd, gh_user=gh_user, cmd=kw.get("cmd"))
            return f"i{issue}-claude-lead"
        rc, out = cli(["dispatch", "--config", self.cfg, "--issue", "7", "--slug", "demo", "--ws", self.tmp + "/p_ws",
                       "--cwd", self.tmp, "--state", self.state, "--workspace", "w2"], launcher=launcher, now=100)
        self.assertEqual(rc, 0)
        self.assertEqual(seen["gh_user"], "lead-acct")
        self.assertEqual(seen["workspace"], "w2")
        self.assertIn("lead_run.py", seen["cmd"])
        self.assertIn("--issue 7", seen["cmd"])
        self.assertIn("--slug demo", seen["cmd"])
        self.assertEqual(json.loads(out)["agent"], "i7-claude-lead")
        t = coordinator.StatusTable.load(self.state)
        self.assertEqual(t.rows[7]["state"], "進行中")

    def test_dispatch_does_not_read_issue_content(self):
        calls = []

        def launcher(issue, config_path, workspace, cwd, gh_user, **kw):
            calls.append("launch")
            return "x"
        cli(["dispatch", "--config", self.cfg, "--issue", "7", "--slug", "demo", "--ws", self.tmp, "--cwd", self.tmp,
             "--state", self.state], launcher=launcher, now=1)
        self.assertEqual(calls, ["launch"])

    def test_bad_config_exit_1(self):
        rc, out = cli(["dispatch", "--config", self.tmp + "/none.toml", "--issue", "7", "--slug", "demo", "--ws", self.tmp,
                       "--cwd", self.tmp, "--state", self.state], launcher=lambda *a, **k: "x", now=1)
        self.assertEqual(rc, 1)
        self.assertIn("error", json.loads(out))


class ReportTest(Env):
    def test_report_updates_table_and_prints_notification(self):
        coordinator.StatusTable().save(self.state)
        t = coordinator.StatusTable()
        t.dispatched(7, 1)
        t.save(self.state)
        rc, out = cli(["report", "--state", self.state, "--line", f"done #7 {URL}"], now=50)
        self.assertEqual(rc, 0)
        self.assertIn("#7 完成", out)
        self.assertEqual(coordinator.StatusTable.load(self.state).rows[7]["state"], "完成")

    def test_needs_owner_is_relayed(self):
        rc, out = cli(["report", "--state", self.state, "--line", f"needs-owner #7 {URL}"], now=50)
        self.assertEqual(rc, 0)
        self.assertIn("issue #7 需要你決定", out)
        self.assertIn(URL, out)

    def test_invalid_line_exit_1(self):
        rc, out = cli(["report", "--state", self.state, "--line", "亂寫"], now=50)
        self.assertEqual(rc, 1)

    def test_notification_only_once(self):
        cli(["report", "--state", self.state, "--line", f"done #7 {URL}"], now=50)
        rc, out = cli(["status", "--state", self.state], now=60)
        self.assertNotIn("通知", out)


class StatusTest(Env):
    def test_status_prints_table(self):
        t = coordinator.StatusTable()
        t.dispatched(7, 1)
        t.save(self.state)
        rc, out = cli(["status", "--state", self.state], now=2)
        self.assertEqual(rc, 0)
        self.assertIn("| #7 | 進行中 |", out)

    def test_status_marks_stale(self):
        t = coordinator.StatusTable()
        t.dispatched(7, 0)
        t.save(self.state)
        rc, out = cli(["status", "--state", self.state, "--stale-timeout", "60"], now=1000)
        self.assertIn("疑似卡住", out)
        self.assertEqual(coordinator.StatusTable.load(self.state).rows[7]["state"], "疑似卡住")

    def test_empty_state_ok(self):
        rc, out = cli(["status", "--state", self.state], now=1)
        self.assertEqual(rc, 0)


class WatchTest(Env):
    def test_watch_records_agent_status(self):
        t = coordinator.StatusTable()
        t.dispatched(7, 1)
        t.save(self.state)
        calls = []

        def run(argv):
            calls.append(argv)
            return 0, json.dumps({"result": {"agent": {"agent_status": "blocked"}}})
        rc, out = cli(["watch", "--issue", "7", "--state", self.state, "--timeout-ms", "5000"], run=run, now=9)
        self.assertEqual(rc, 0)
        self.assertEqual(calls[0][:3], ["agent", "wait", "i7-claude-lead"])
        self.assertEqual(coordinator.StatusTable.load(self.state).rows[7]["state"], "被擋")
        self.assertIn("#7 被擋", out)

    def test_watch_timeout_keeps_state(self):
        t = coordinator.StatusTable()
        t.dispatched(7, 1)
        t.save(self.state)
        rc, out = cli(["watch", "--issue", "7", "--state", self.state], run=lambda a: (1, "timeout"), now=9)
        self.assertEqual(rc, 0)
        self.assertEqual(coordinator.StatusTable.load(self.state).rows[7]["state"], "進行中")

    def test_machine_forwarded(self):
        calls = []

        def run(argv):
            calls.append(argv)
            return 0, "{}"
        cli(["watch", "--issue", "7", "--state", self.state, "--machine", "M"], run=run, now=1)
        self.assertEqual(calls[0][:2], ["--machine", "M"])


class SourceTest(unittest.TestCase):
    def test_cli_does_not_call_gh_issue_or_pr_content(self):
        src = open(os.path.join(os.path.dirname(__file__), "..", "tools", "coordinator.py"), encoding="utf-8").read()
        for bad in ("issue view", "pr view", "pr diff", "issue_body"):
            self.assertNotIn(bad, src)


if __name__ == "__main__":
    unittest.main()
