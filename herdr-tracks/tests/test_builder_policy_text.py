"""builder 被政策擋下時的指引（#295）：任務文字只給 push_branch.py 的推送方式與照原樣跑全套測試的指令，
不再教 builder 自己拼 credential helper；被擋時引用理由並指向政策檔，不要請人手動核准單一指令。
政策「未涵蓋」的理由同樣指向政策檔（相對路徑，不含家目錄等個資）。"""
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(__file__)
import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
sys.path.insert(0, HERE)
import policy  # noqa: E402
import test_lead_run as tlr  # noqa: E402

WT = "/w/demo_ws/worktree/1/x"
CTX = {"worktree": WT, "box": "/w/demo_ws/.box", "ws": "/w/demo_ws"}


class TaskTextTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))

    def task(self, **kw):
        r, _, _ = tlr.make(self.tmp, **kw)
        return r, r.build_task()

    def test_push_uses_fixed_script_with_config_and_worktree(self):
        cfg = os.path.join(self.tmp, "config.toml")
        r, t = self.task(config=cfg)
        self.assertIn("push_branch.py", t)
        self.assertIn(f"--config {cfg}", t)
        self.assertIn(f"--worktree {r.wt_path}", t)
        self.assertNotIn("credential.helper", t)
        self.assertNotIn("gh auth token --user bld)\"; }", t)

    def test_push_line_without_config_uses_placeholder(self):
        _, t = self.task()
        self.assertIn("push_branch.py --config <設定檔>", t)

    def test_full_suite_command_and_no_warning_hiding(self):
        _, t = self.task()
        self.assertIn("python3 -I -m unittest discover -s", t)
        self.assertIn("-W", t)          # 明說不得加 -W／PYTHONWARNINGS
        self.assertIn("PYTHONWARNINGS", t)

    def test_blocked_by_policy_points_to_policy_file(self):
        _, t = self.task()
        self.assertIn("policy.default.toml", t)
        self.assertIn("不要請人手動核准", t)

    def test_review_task_has_same_rules(self):
        r, _ = self.task()
        self.assertNotIn("credential.helper", r.review_task("spec", 5))


class UncoveredReasonTest(unittest.TestCase):
    def test_uncovered_reason_points_to_policy_file_relatively(self):
        v, why = policy.decide_command(policy.load(), "builder", "frobnicate --all", CTX, WT)
        self.assertEqual(v, "uncovered")
        self.assertIn("herdr-tracks/policy.default.toml", why)
        self.assertIn("[policy] file", why)
        self.assertIn("不要請人手動核准", why)
        self.assertNotIn(os.path.expanduser("~"), why)


if __name__ == "__main__":
    unittest.main()
