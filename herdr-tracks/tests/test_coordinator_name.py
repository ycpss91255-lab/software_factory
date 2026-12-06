"""dispatch 的 --coordinator（#301 → #371）：lead 不回傳 coordinator，名稱不再使用。

#301 曾要求名稱必須是現有的 herdr agent；#371 起 lead 完成與上報只寫到 forge，--coordinator 只為相容舊指令而保留：
給了只警告一次，不查 agent list、不傳給 lead_run，照常派工。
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
       '[coordinator]\nname="coord-main"\n[forge]\nrepo="o/r"\n[forge.accounts]\nadmin="adm"\nlead="lead-acct"\nbuilder="bld"\ntest_writer="tw"\nacceptance="acc"\nfinal_reviewer="fin"\nreviewer="rev"\n')


def setUpModule():
    from init_helpers import fake_gh_login
    fake_gh_login()


class Env(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.ws = os.path.join(self.tmp, "p_ws")
        os.makedirs(self.ws)
        complete_marker(self.ws)
        self.cfg = os.path.join(self.tmp, "c.toml")
        with open(self.cfg, "w", encoding="utf-8") as f:
            f.write(CFG)
        self.state = os.path.join(self.tmp, "s.json")
        self.calls = []
        self.launcher = mock.Mock(return_value="i7-claude-lead")

    def herdr(self, argv):
        self.calls.append(list(argv))
        return 0, json.dumps({"result": {"agents": []}})

    def dispatch(self, *extra):
        out, err = io.StringIO(), io.StringIO()
        argv = ["dispatch", "--config", self.cfg, "--issue", "7", "--slug", "demo", "--ws", self.ws, "--cwd", self.tmp,
                "--state", self.state, *extra]
        with redirect_stdout(out), redirect_stderr(err):
            rc = coordinator.main(argv, run=self.herdr, launcher=self.launcher, now=100)
        return rc, out.getvalue(), err.getvalue()


class IgnoredNameTest(Env):
    def test_any_name_dispatches_warns_and_is_not_passed_to_lead(self):
        for name in ("boss", "nobody", "", " "):
            with self.subTest(name=repr(name)):
                self.setUp()
                rc, out, err = self.dispatch("--coordinator", name)
                self.assertEqual(rc, 0, out + err)
                self.launcher.assert_called_once()
                self.assertNotIn("--coordinator", self.launcher.call_args.kwargs["cmd"])
                self.assertEqual(err.count("--coordinator 已不使用"), 1, err)
                self.assertNotIn(["agent", "list"], self.calls)
                row = coordinator.StatusTable.load(self.state).rows[7]
                self.assertEqual(row["state"], "進行中")
                self.assertEqual(row["config"], os.path.abspath(self.cfg))

    def test_without_coordinator_no_warning(self):
        rc, out, err = self.dispatch()
        self.assertEqual(rc, 0, out + err)
        self.assertNotIn("--coordinator", err)

    def test_use_precheck_still_first(self):
        shutil.rmtree(os.path.join(self.ws, ".herdr-tracks"))
        rc, _, _ = self.dispatch("--coordinator", "nobody")
        self.assertEqual(rc, 6)
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
