"""dispatch 的 --coordinator 名稱檢查（#301）：名稱不是現有的 herdr agent 就不派工、結束碼 1、不開 tab。

假 herdr：agent list 回傳固定的 agent；名稱不存在、空字串、只有空白都要被擋；agent list 失敗時拒絕（不放行）。
沒給 --coordinator 時沿用現行行為，但在標準錯誤警告一次。
"""
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))
import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import coordinator  # noqa: E402
from init_helpers import complete_marker  # noqa: E402

CFG = ('[roles]\ncoding="codex"\nsupervise="claude"\nreview="claude"\ntriage="claude"\nresearch="agy"\n'
       '[forge]\nrepo="o/r"\n[forge.accounts]\nadmin="adm"\nlead="lead-acct"\nbuilder="bld"\nreviewer="rev"\n')
DOC = os.path.join(os.path.dirname(__file__), "..", "skills", "tdd-workflow", "references", "coordinator.md")


class Env(unittest.TestCase):
    AGENTS = [{"name": "boss", "pane_id": "w1:p1"}, {"name": "i9-claude-lead", "pane_id": "w1:p2"}]

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.ws = os.path.join(self.tmp, "p_ws")
        os.makedirs(self.ws)
        complete_marker(self.ws)
        self.cfg = os.path.join(self.tmp, "c.toml")
        with open(self.cfg, "w", encoding="utf-8") as f:
            f.write(CFG)
        self.state = os.path.join(self.tmp, "s.json")
        self.calls = []
        self.list_result = (0, json.dumps({"result": {"agents": self.AGENTS}}))
        self.launcher = mock.Mock(return_value="i7-claude-lead")

    def herdr(self, argv):
        self.calls.append(list(argv))
        if argv[-2:] == ["agent", "list"]:
            return self.list_result
        return 0, json.dumps({"result": {}})

    def dispatch(self, *extra):
        out, err = io.StringIO(), io.StringIO()
        argv = ["dispatch", "--config", self.cfg, "--issue", "7", "--slug", "demo", "--ws", self.ws, "--cwd", self.tmp,
                "--state", self.state, *extra]
        with redirect_stdout(out), redirect_stderr(err):
            rc = coordinator.main(argv, run=self.herdr, launcher=self.launcher, now=100)
        return rc, out.getvalue(), err.getvalue()

    def assert_blocked(self, rc, out):
        self.assertEqual(rc, 1)
        self.launcher.assert_not_called()
        self.assertTrue(all(c[-2:] == ["agent", "list"] for c in self.calls), f"名稱錯誤時只能讀 agent list：{self.calls}")
        self.assertFalse(os.path.exists(self.state), "名稱錯誤時不得寫入狀態表")
        self.assertIn("error", json.loads(out.splitlines()[0]))


class NameCheckTest(Env):
    def test_existing_name_dispatches_as_before(self):
        rc, out, err = self.dispatch("--coordinator", "boss")
        self.assertEqual(rc, 0, out + err)
        self.launcher.assert_called_once()
        self.assertIn("--coordinator boss", self.launcher.call_args.kwargs["cmd"])
        self.assertIn(["agent", "list"], self.calls)
        self.assertEqual(coordinator.StatusTable.load(self.state).rows[7]["state"], "進行中")

    def test_unknown_name_is_refused_with_rename_hint(self):
        rc, out, _ = self.dispatch("--coordinator", "nobody")
        self.assert_blocked(rc, out)
        msg = json.loads(out.splitlines()[0])
        self.assertIn("nobody", msg["error"])
        self.assertIn("herdr agent rename <pane> nobody", msg["hint"])

    def test_bypass_empty_and_whitespace_names_are_refused(self):
        for name in ("", " ", "   ", "\t", " boss", "boss ", "Boss", "bos", "i9-claude"):
            with self.subTest(name=repr(name)):
                self.setUp()
                rc, out, _ = self.dispatch("--coordinator", name)
                self.assert_blocked(rc, out)

    def test_agent_list_failure_refuses_fail_closed(self):
        for result in ((1, "connection refused"), (0, "not json"), (0, json.dumps({"result": {}}))):
            with self.subTest(result=result):
                self.setUp()
                self.list_result = result
                rc, out, _ = self.dispatch("--coordinator", "boss")
                self.assert_blocked(rc, out)
                self.assertIn("agent list", json.loads(out.splitlines()[0])["error"])

    def test_remote_machine_checks_names_on_that_machine(self):
        rc, out, err = self.dispatch("--coordinator", "boss", "--machine", "m1")
        self.assertEqual(rc, 0, out + err)
        self.assertIn(["--machine", "m1", "agent", "list"], self.calls)

    def test_check_happens_after_use_precheck(self):
        shutil.rmtree(os.path.join(self.ws, ".herdr-tracks"))
        rc, _, _ = self.dispatch("--coordinator", "nobody")
        self.assertEqual(rc, 6)
        self.assertEqual(self.calls, [])


class NoCoordinatorTest(Env):
    def test_without_coordinator_dispatches_and_warns_once(self):
        rc, out, err = self.dispatch()
        self.assertEqual(rc, 0, out + err)
        self.launcher.assert_called_once()
        self.assertNotIn("--coordinator", self.launcher.call_args.kwargs["cmd"])
        self.assertEqual(err.count("--coordinator"), 1, err)
        self.assertIn("不會通知", err)
        self.assertNotIn(["agent", "list"], self.calls)


class DocTest(unittest.TestCase):
    def test_doc_says_coordinator_names_its_own_pane_first(self):
        with open(DOC, encoding="utf-8") as f:
            text = f.read()
        self.assertTrue("herdr agent rename" in text, "coordinator.md 未說明先以 herdr agent rename 命名自己的 pane")
        self.assertTrue("#301" in text, "coordinator.md 未標註 #301")


if __name__ == "__main__":
    unittest.main()
