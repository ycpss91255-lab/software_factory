"""PR gate 的交接判定（#316）：留言建立後不得編輯，所以每個作者與角色只看最新一個區塊。

- 較舊的不合格區塊被同一作者、同一角色較新的合格區塊取代 → 通過；
- 較舊合格、較新不合格 → 失敗（繞過：不能靠舊的合格區塊蓋掉新的錯誤）；
- 不受信任帳號（不在設定檔帳號內）的區塊一律忽略，既不擋也不算數；
- lead_run 的 PR 快照帶留言作者，並以設定檔的帳號作為受信任清單。
"""
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
import _paths  # noqa: F401,E402  (shared、init、use 加入 sys.path，#287)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "gates"))
import lead_run  # noqa: E402
import pr_gates  # noqa: E402
import test_lead_run as tlr  # noqa: E402

GOOD = {"phase": "build", "role": "builder", "issue": 7, "pr": 12, "head_sha": "abc1234",
        "status": "ok", "decisions": [], "blockers": [], "next": "review", "task_hash": "h"}
BAD = dict(GOOD, issue="7")
REQ = {"require_handoff": True}


def cmt(block, author="bld", raw=None):
    text = raw if raw is not None else json.dumps(block, ensure_ascii=False)
    return {"body": "交接說明\n\n```json\n" + text + "\n```\n", "author": author}


def gate(comments, **cfg):
    return pr_gates.gate_handoff({"comments": comments}, dict(pr_gates.DEFAULTS, **dict(REQ, **cfg)))


class LatestPerAuthorRoleTest(unittest.TestCase):
    def test_newer_valid_supersedes_older_invalid(self):
        self.assertEqual(gate([cmt(BAD), cmt(GOOD)])["status"], "pass")

    def test_newer_valid_supersedes_older_unparseable(self):
        self.assertEqual(gate([cmt(None, raw="{壞掉"), cmt(GOOD)])["status"], "pass")

    def test_bypass_older_valid_newer_invalid_fails(self):
        g = gate([cmt(GOOD), cmt(BAD)])
        self.assertEqual(g["status"], "fail")
        self.assertIn("issue 必須是整數", g["detail"])

    def test_bypass_other_role_or_author_does_not_supersede(self):
        rev = dict(GOOD, phase="review", role="reviewer")
        self.assertEqual(gate([cmt(BAD), cmt(rev, author="rev")])["status"], "fail")
        self.assertEqual(gate([cmt(BAD, author="bld"), cmt(GOOD, author="rev")])["status"], "fail")

    def test_bypass_untrusted_author_ignored(self):
        trusted = ["adm", "bld", "rev"]
        self.assertEqual(gate([cmt(GOOD), cmt(BAD, author="mallory")], trusted_authors=trusted)["status"], "pass")
        # 不受信任帳號的合格區塊也不算數：沒有受信任的交接區塊就視同沒有
        self.assertEqual(gate([cmt(GOOD, author="mallory")], trusted_authors=trusted)["status"], "fail")
        # 帳號比對不分大小寫
        self.assertEqual(gate([cmt(BAD, author="BLD")], trusted_authors=trusted)["status"], "fail")


class LeadRunSnapshotTest(unittest.TestCase):
    def test_snapshot_keeps_comment_author(self):
        class G:
            def gh(self, *a):
                return json.dumps({"title": "T", "body": "B", "commits": [], "files": [],
                                   "comments": [{"body": "c", "author": {"login": "bld"}}, {"body": "d"}]})
        snap = lead_run.fetch_snapshot(G(), "o/r", 12)
        self.assertEqual(snap["comments"], [{"body": "c", "author": "bld"}, {"body": "d", "author": None}])

    def _verify(self, author):
        tmp = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, tmp, True)
        snap = dict(tlr.SNAP, comments=[cmt(BAD, author=author)])
        d = tlr.FakeDrive()
        d.on("builder", tlr.ok(tlr.GOOD_BUILD))
        d.on("review-spec", tlr.ok(tlr.finding("spec")))
        d.on("review-standards", tlr.ok(tlr.finding("standards")))
        d.on("tester", tlr.ok(tlr.finding("tester")))
        r, _, _ = tlr.make(tmp, drive=d, io=tlr.FakeIO(snap=snap))
        return r.verify(7)

    def test_invalid_block_from_configured_account_fails_gate(self):
        res = self._verify("bld")
        self.assertFalse(res["gates_ok"])
        self.assertIn("handoff_schema", res["feedback"])

    def test_invalid_block_from_untrusted_account_is_ignored(self):
        self.assertTrue(self._verify("mallory")["gates_ok"])


if __name__ == "__main__":
    unittest.main()
