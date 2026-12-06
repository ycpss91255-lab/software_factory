"""agent pane 帶 HERDR_TRACKS_ISSUE（#254）：policy 的 herdr 範圍判定以它為準，由啟動 pane 的工具設定，agent 不自己設。"""
import os
import shutil
import sys
import tempfile
import unittest

import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import herdr_drive as hd  # noqa: E402
import lead  # noqa: E402
from test_lead import FakeHerdr  # noqa: E402


class PaneIssueEnvTest(unittest.TestCase):
    def test_local_pane_exports_issue(self):
        c = hd.pane_init_cmd("acct", "<workdir>", issue=254)
        self.assertIn("HERDR_TRACKS_ISSUE=254", c)
        self.assertIn("HERDR_TRACKS_AGENT=1", c)

    def test_remote_powershell_pane_exports_issue(self):
        c = hd.pane_init_cmd("acct", "<workdir>", remote=True, issue=254)
        self.assertIn("$env:HERDR_TRACKS_ISSUE=254", c)

    def test_no_issue_means_no_variable(self):
        self.assertNotIn("HERDR_TRACKS_ISSUE", hd.pane_init_cmd("acct", "<workdir>"))

    def test_non_numeric_issue_refused_not_injected(self):
        for bad in ("254; rm -rf x", "abc", -1, "", "2 5"):
            with self.subTest(issue=bad):
                with self.assertRaises(ValueError):
                    hd.pane_init_cmd("acct", "<workdir>", issue=bad)

    def test_issue_from_tab_label(self):
        self.assertEqual(hd.issue_from_tab("i35"), 35)
        for other in ("seggpt", "i35-x", "35", "", None, "ix"):
            with self.subTest(label=other):
                self.assertIsNone(hd.issue_from_tab(other))

    def test_lead_launch_sets_issue_in_its_pane(self):
        h = FakeHerdr()
        box = tempfile.mkdtemp()                # 不落到預設的 ~/.cache/herdr-tracks/agents（#329：測試不得寫 HOME）
        self.addCleanup(shutil.rmtree, box, True)
        lead.launch(7, "cfg.toml", "ws1", "/work/ws/src", "lead-acct", coordinator="coord-main", herdr=h, sleep=lambda s: None, box=box)
        run = next(x for x in h.calls if x[:2] == ("pane", "run"))
        self.assertIn("HERDR_TRACKS_ISSUE=7", run[-1])


if __name__ == "__main__":
    unittest.main()
