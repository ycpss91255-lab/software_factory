import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import _paths  # noqa: F401
import coordinator
from test_coordinator_decide import FakeIO, URL

REPORT = URL + "#issuecomment-19"
PR = "https://github.com/o/r/pull/12"
RELATED = "https://github.com/o/r/issues/3"
MARK = "[decision:coordinator-1234567890]"
PRIOR = URL + "#issuecomment-17"
QUESTION = "是否退回補測試？"
ROOT = "案例少了空輸入"


class Digest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = str(Path(tmp.name) / "state.json")
        table = coordinator.StatusTable()
        table.dispatched(7, 100, config="sample.toml")
        table.dispatched(8, 101, config="其他案件.toml")
        table.save(self.state)
        self.forge_io = FakeIO([
            {"author": "lead-acct", "url": PRIOR, "body": MARK + "\n決定：舊決定全文"},
            {"author": "lead-acct", "url": URL + "#issuecomment-18", "body": "問題：過期問題"},
            {"author": "lead-acct", "url": REPORT,
             "body": f"問題：{QUESTION}\n根因：{ROOT}\n依據：{RELATED}\n相關決定：{MARK}"},
        ])
        self.report = {"kind": "needs-coordinator", "handoff_url": REPORT, "title": "補測",
                       "pr": 12, "pr_url": PR, "head_sha": "a" * 40, "state": "needs-coordinator",
                       "comments": self.forge_io.records}
        self.commands = []

    def run_command(self, argv):
        self.commands.append(list(argv))
        return 1, "unexpected command"

    def invoke(self, cmd):
        return coordinator.main(
            [cmd, "--issue", "7", "--state", self.state], run=self.run_command,
            forge=lambda n: self.report if n == 7 else {"title": "其他案件"},
            decide_io=self.forge_io)

    def call(self, cmd):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            try:
                rc = self.invoke(cmd)
            except SystemExit as exc:
                self.fail(f"{cmd} CLI exited {exc.code}: {err.getvalue()[-200:]}")
        return rc, out.getvalue(), err.getvalue()

    def brief(self, truncated):
        rc, raw, err = self.call("brief")
        self.assertEqual(rc, 0, err)
        self.assertFalse(self.commands)
        self.assertLessEqual(len(raw), 6000)
        data = json.loads(raw)
        self.assertIs(data["truncated"], truncated)
        self.assertIn(QUESTION, data["question"])
        links = json.dumps(data["links"])
        for url in (REPORT, PR, RELATED):
            self.assertIn(url, links)
        return data

    def test_brief_current_report_only(self):
        data = self.brief(False)
        self.assertEqual(data["issue"], 7)
        for field in ("title", "pr", "head_sha", "state"):
            self.assertEqual(data[field], self.report[field])
        self.assertIn(ROOT, str(data["evidence"]))
        self.assertIn(RELATED, str(data["evidence"]))
        self.assertIn(MARK.strip("[]"), str(data["decisions"]))
        self.assertIn(PRIOR, str(data["decisions"]))
        for stale in ("其他案件", "過期問題", "舊決定全文"):
            self.assertNotIn(stale, str(data))

    def test_brief_shortens_evidence_first(self):
        self.forge_io.records[-1]["body"] += '\n依據：' + '證"據' * 4000
        data = self.brief(True)
        self.assertLess(len(str(data["evidence"])), 6000)
        self.assertIn(PRIOR, str(data["decisions"]))

    def test_brief_requires_pending_report(self):
        self.report.update(kind=None, state="running")
        rc, out, err = self.call("brief")
        self.assertNotEqual(rc, 0)
        self.assertTrue((out + err).strip())
        self.assertFalse(self.commands)
