import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import preflight  # noqa: E402

F = {"repo": "o/r", "base": "main"}


def make_gh(settings=None, rules=None, classic=None, calls=None):
    """settings: repo 的 allow_*；rules: ruleset 規則 type 清單；classic: 傳統分支保護 JSON（None 代表沒有）。"""
    def gh(args):
        if calls is not None:
            calls.append(args)
        if args == ["api", "repos/o/r"]:
            return (0, json.dumps(settings), "") if settings is not None else (1, "", "denied")
        if args == ["api", "repos/o/r/rules/branches/main"]:
            return 0, json.dumps([{"type": t} for t in (rules or [])]), ""
        if args == ["api", "repos/o/r/branches/main/protection"]:
            return (0, json.dumps(classic), "") if classic is not None else (1, "", "Branch not protected")
        return 1, "", "unexpected"
    return gh


def rows_of(**kw):
    rows = []
    preflight.check_merge_policy(lambda *r: rows.append(r), F, make_gh(**kw))
    return {r[1]: r for r in rows}


ONLY_MERGE = {"allow_merge_commit": True, "allow_squash_merge": False, "allow_rebase_merge": False}
PROTECTED = ["pull_request", "non_fast_forward", "deletion"]


class MergePolicyTest(unittest.TestCase):
    def test_only_merge_commit_passes(self):
        r = rows_of(settings=ONLY_MERGE, rules=PROTECTED)
        self.assertTrue(r["合併方式：只允許 merge commit"][0])

    def test_squash_enabled_fails_with_fix(self):
        r = rows_of(settings={**ONLY_MERGE, "allow_squash_merge": True}, rules=PROTECTED)["合併方式：只允許 merge commit"]
        self.assertFalse(r[0])
        self.assertIn("squash", r[2])
        self.assertIn("owner", r[3])

    def test_rebase_enabled_fails(self):
        r = rows_of(settings={**ONLY_MERGE, "allow_rebase_merge": True}, rules=PROTECTED)["合併方式：只允許 merge commit"]
        self.assertFalse(r[0])

    def test_merge_commit_disabled_fails(self):
        r = rows_of(settings={**ONLY_MERGE, "allow_merge_commit": False}, rules=PROTECTED)["合併方式：只允許 merge commit"]
        self.assertFalse(r[0])

    def test_settings_unreadable_fails_not_crashes(self):
        r = rows_of(settings=None, rules=PROTECTED)["合併方式：只允許 merge commit"]
        self.assertFalse(r[0])
        self.assertIn("無法查詢", r[2])

    def test_ruleset_requires_pr_and_blocks_force_push(self):
        self.assertTrue(rows_of(settings=ONLY_MERGE, rules=PROTECTED)["main 受保護：需 PR、禁 force push"][0])

    def test_ruleset_without_pull_request_fails(self):
        r = rows_of(settings=ONLY_MERGE, rules=["non_fast_forward"])["main 受保護：需 PR、禁 force push"]
        self.assertFalse(r[0])
        self.assertIn("pull_request", r[2])

    def test_ruleset_without_force_push_block_fails(self):
        r = rows_of(settings=ONLY_MERGE, rules=["pull_request"])["main 受保護：需 PR、禁 force push"]
        self.assertFalse(r[0])
        self.assertIn("non_fast_forward", r[2])

    def test_classic_protection_accepted(self):
        classic = {"required_pull_request_reviews": {"required_approving_review_count": 0},
                   "allow_force_pushes": {"enabled": False}}
        self.assertTrue(rows_of(settings=ONLY_MERGE, rules=[], classic=classic)["main 受保護：需 PR、禁 force push"][0])

    def test_classic_protection_allowing_force_push_fails(self):
        classic = {"required_pull_request_reviews": {}, "allow_force_pushes": {"enabled": True}}
        self.assertFalse(rows_of(settings=ONLY_MERGE, rules=[], classic=classic)["main 受保護：需 PR、禁 force push"][0])

    def test_unprotected_main_fails_with_ruleset_fix(self):
        r = rows_of(settings=ONLY_MERGE, rules=[], classic=None)["main 受保護：需 PR、禁 force push"]
        self.assertFalse(r[0])
        self.assertIn("ruleset", r[3])

    def test_base_branch_is_configurable(self):
        rows, calls = [], []

        def gh(args):
            calls.append(args)
            return (0, json.dumps(ONLY_MERGE), "") if args == ["api", "repos/o/r"] else (0, "[]", "")
        preflight.check_merge_policy(lambda *r: rows.append(r), {"repo": "o/r", "base": "release"}, gh)
        self.assertIn(["api", "repos/o/r/rules/branches/release"], calls)
        self.assertIn("release 受保護：需 PR、禁 force push", [r[1] for r in rows])

    def test_read_only_get_calls(self):
        calls = []
        rows_of(settings=ONLY_MERGE, rules=[], calls=calls)
        for c in calls:
            self.assertEqual(c[0], "api")
            self.assertNotIn("-X", c)
            self.assertNotIn("--method", c)
            self.assertNotIn("-f", c)
            self.assertNotIn("--input", c)


if __name__ == "__main__":
    unittest.main()
