import os
import unittest

import _paths  # noqa: F401
import policy  # noqa: E402
import uncovered  # noqa: E402

WT = "/ws/.worktree/feat-584-x"
CTX = {"worktree": WT, "box": "/ws/.box", "ws": "/ws"}
POLICY_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "policy.default.toml")
ENTRIES = (
    ("commit_tdd", "commit_tdd.py --worktree <worktree> --message-file <ws>/.box/"),
    ("push_branch", "push_branch.py --config <設定檔> --worktree <worktree>"),
    ("open_pr", "open_pr.py --config <設定檔> --worktree <worktree> --title-file <標題檔> --body-file <描述檔>"),
    ("post_review", "post_review.py --pr <n> --head <審查對象的 40 位 SHA> --body-file <留言檔>"),
    ("merge_base", "merge_base.py --worktree <worktree>"),
)


class UncoveredFixedEntriesTest(unittest.TestCase):
    def setUp(self):
        self.pol = policy.load()
        with open(POLICY_FILE, encoding="utf-8") as f:
            self.policy_text = f.read()

    def reason(self):
        r = uncovered.classify(self.pol, "builder", "frobnicate --all", CTX, WT)
        self.assertEqual(r["verdict"], "deny", r)
        return r["reason"]

    def test_uncovered_hint_lists_merge_base_entry_for_builder(self):
        reason = self.reason()
        self.assertIn("merge_base.py --worktree <worktree>（builder）", reason)

    def test_every_fixed_entry_in_policy_appears_in_uncovered_hint(self):
        reason = self.reason()
        for name, usage in ENTRIES:
            with self.subTest(entry=name):
                self.assertIn(usage, self.policy_text)
                self.assertIn(usage, reason)


if __name__ == "__main__":
    unittest.main()
