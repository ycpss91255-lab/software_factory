import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(__file__)
import _paths  # noqa: F401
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
        self.assertIn("-W", t)
        self.assertIn("PYTHONWARNINGS", t)

    def test_task_lists_pipefail_and_filters_and_they_are_allowed(self):
        _, t = self.task()
        self.assertIn("set -o pipefail;", t)
        self.assertIn("| rg", t)
        self.assertIn("| grep", t)
        pol = policy.load()
        for cmd in ("set -o pipefail; python3 -I -m unittest discover -s herdr-tracks/tests -p test_a.py -q 2>&1 | rg '^(Ran |FAIL)'",
                    "python3 -I -m unittest discover -s herdr-tracks/tests -p test_a.py -q 2>&1 | grep -E '^(Ran|FAIL)'"):
            with self.subTest(cmd=cmd):
                self.assertEqual(policy.decide_command(pol, "builder", cmd, CTX, WT), ("allow", ""))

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
