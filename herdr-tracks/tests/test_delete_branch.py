import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import preflight  # noqa: E402
import test_preflight as tp  # noqa: E402

F = {"repo": "o/r"}
NAME = "merge 後自動刪除分支"


def make_gh(body=None, rc=0, calls=None):
    """body: repos/o/r 的 JSON（dict）；rc 非 0 代表讀不到。"""
    def gh(args):
        if calls is not None:
            calls.append(args)
        if args == ["api", "repos/o/r"]:
            return (rc, json.dumps(body), "") if rc == 0 else (rc, "", "denied")
        return 1, "", "unexpected"
    return gh


def row_of(**kw):
    rows = []
    preflight.check_delete_branch(lambda *r: rows.append(r), F, make_gh(**kw))
    assert len(rows) == 1, rows
    return rows[0]


class DeleteBranchTest(unittest.TestCase):
    def test_enabled_passes(self):
        r = row_of(body={"delete_branch_on_merge": True})
        self.assertEqual((r[0], r[1]), (True, NAME))

    def test_disabled_fails_with_owner_fix(self):
        r = row_of(body={"delete_branch_on_merge": False})
        self.assertFalse(r[0])
        self.assertIn("Automatically delete head branches", r[3])
        self.assertIn("預檢不會修改", r[3])

    def test_missing_key_is_undeterminable_not_failure(self):
        r = row_of(body={"allow_merge_commit": True})   # 權限不足時 API 不回這個欄位
        self.assertTrue(r[0])
        self.assertIn("無法判定", r[2])

    def test_read_error_is_undeterminable_not_failure(self):
        r = row_of(body=None, rc=1)
        self.assertTrue(r[0])
        self.assertIn("無法判定", r[2])

    def test_only_get_calls(self):
        calls = []
        row_of(body={"delete_branch_on_merge": False}, calls=calls)
        self.assertEqual(calls, [["api", "repos/o/r"]])   # 單一 GET，沒有 -X、沒有 -f／-F


class CollectWiringTest(unittest.TestCase):
    def test_collect_reports_delete_branch_row(self):
        cfg = {"roles": {"coding": "codex"},
               "forge": {"type": "github", "host": "github.com", "repo": "o/r",
                         "accounts": {"admin": "a1", "supervisor": "a3", "builder": "a2"}}}
        rows = preflight.collect(cfg, run=tp.fake_run(), which=lambda c: "/bin/" + c)
        self.assertIn(NAME, [r[1] for r in rows])


if __name__ == "__main__":
    unittest.main()
