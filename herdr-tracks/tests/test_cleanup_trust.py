import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import cleanup  # noqa: E402
from test_cleanup import mkplan  # noqa: E402


class TrustCleanupTest(unittest.TestCase):
    def test_no_trust_step_without_script(self):
        self.assertNotIn("trust", [i["kind"] for i in mkplan()["items"]])

    def test_trust_removal_step_after_worktree(self):
        p = mkplan(trust_script="<tools>/trust.py", branch="feat/7-demo", ws="<ws>")
        kinds = [i["kind"] for i in p["items"]]
        self.assertEqual(kinds.index("trust"), kinds.index("worktree") + 1)
        item = [i for i in p["items"] if i["kind"] == "trust"][0]
        self.assertEqual(item["command"][:2], ["python3", "<tools>/trust.py"])
        self.assertIn("--remove", item["command"])
        self.assertIn("--apply", item["command"])
        self.assertEqual(item["command"][item["command"].index("--path") + 1], "<ws>/worktree/7/demo")

    def test_legacy_tree_trust_is_also_removed_when_it_exists(self):
        legacy = "<ws>/.worktree/feat-7-demo"
        p = mkplan(trust_script="<tools>/trust.py", isdir=lambda x: x == legacy)
        paths = [i["command"][i["command"].index("--path") + 1] for i in p["items"] if i["kind"] == "trust"]
        self.assertEqual(paths, ["<ws>/worktree/7/demo", legacy])
        self.assertTrue(all("--role" in i["command"] and "lead" in i["command"] for i in p["items"] if i["kind"] == "trust"))

    def test_dry_run_does_not_run_trust_step(self):
        p = mkplan(trust_script="<tools>/trust.py")
        ran = []
        res = cleanup.execute(p, lambda c: (ran.append(c) or (0, "")), dry_run=True)
        self.assertTrue(all("--remove" not in c for c in ran))
        self.assertEqual([r["status"] for r in res["results"] if r["kind"] == "trust"], ["dry-run"])

    def test_trust_failure_does_not_stop_others(self):
        p = mkplan(trust_script="<tools>/trust.py")
        def run(c):
            return (1, "boom") if "--remove" in c else (0, "")
        res = cleanup.execute(p, run, dry_run=False)
        st = {r["kind"]: r["status"] for r in res["results"]}
        self.assertEqual(st["trust"], "failed")
        self.assertEqual(st["worktree"], "done")


if __name__ == "__main__":
    unittest.main()
