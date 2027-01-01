import difflib
import unittest

import test_whitelist_approval as base
from test_whitelist_approval import APPROVAL, BASE, FIRST, POLICY, RELAXED, SECOND, TEST, snapshot

LINK = "https://github.com/o/r/issues/7#issuecomment-123"
INDIRECT_PATH = "herdr-tracks/tests/test_lead_local_premise.py"
INDIRECT = """import unittest

import lead_run
from test_lead_whitelist_flow import CHECKS


class PremiseTest(unittest.TestCase):
    def start(self, weaken):
        return lead_run.decide(CHECKS, weaken)

    def test_weakened_assertion_stops(self):
        self.assertEqual(self.start(True), 2)
"""


class WhitelistBypassTest(unittest.TestCase):
    check = base.WhitelistGateTest.check

    def test_approval_requires_comment_link(self):
        for record, blocked in [(LINK, False), ("同意", True), ("", True), (LINK.split("#")[0], True)]:
            with self.subTest(record=record):
                data = snapshot((POLICY, BASE, RELAXED))
                data["comments"] = [dict(author="lead", body=APPROVAL.replace(LINK, record))]
                self.check(data, blocked)

    def test_policy_edit_without_snapshot_evidence_requires_approval(self):
        data = snapshot((POLICY, BASE, RELAXED))
        for key in ("head_sha", "diff", "sources"):
            del data[key]
        self.check(data, True)

    def test_incomplete_diff_requires_approval(self):
        with self.subTest(name="沒有 diff"):
            data = snapshot((POLICY, BASE, RELAXED))
            del data["diff"]
            self.check(data, True)
        with self.subTest(name="差異片段不含類別名稱"):
            names = ["scope", "gates", "reversible", "external_writes", "worktree", "restore", "no_push"]
            old = '[lead_whitelist.stash_builder]\nscript = "lead_decision.py"\nchecks = [\n'
            old += "".join(f'  "{name}",\n' for name in names) + "]\n"
            new = old.replace('  "no_push",\n', "")
            data = snapshot((POLICY, old, new))
            lines = difflib.unified_diff(old.splitlines(True), new.splitlines(True), "a/" + POLICY, "b/" + POLICY)
            data["diff"] = f"diff --git a/{POLICY} b/{POLICY}\n" + "".join(lines)
            self.assertNotIn("lead_whitelist", data["diff"])
            self.check(data, True)

    def test_moved_category_requires_approval(self):
        other = "herdr-tracks/other.toml"
        with self.subTest(name="只搬一類"):
            self.check(snapshot((POLICY, BASE, SECOND), (other, "", FIRST)), True)
        with self.subTest(name="檔案改名"):
            data = snapshot((other, "", BASE))
            data["files"][0].update(previous_filename=POLICY, additions=0, deletions=0)
            data["diff"] = (f"diff --git a/{POLICY} b/{other}\nsimilarity index 100%\n"
                            f"rename from {POLICY}\nrename to {other}\n")
            self.check(data, True)

    def test_whitelist_test_removed_without_snapshot_evidence_requires_approval(self):
        data = snapshot((TEST, "def test_policy():\n    assert allowed('stash_builder') is False\n", ""))
        for key in ("head_sha", "diff", "sources"):
            del data[key]
        self.check(data, True)

    def test_whitelist_test_without_category_name_is_protected(self):
        path = "herdr-tracks/tests/test_lead_local_premise.py"
        kept = ("import unittest\n\nimport lead_run\nfrom test_lead_whitelist_flow import CHECKS\n\n\n"
                "class PremiseTest(unittest.TestCase):\n"
                "    def start(self, weaken):\n        return lead_run.decide(CHECKS, weaken)\n")
        guard = "\n    def test_weakened_assertion_stops(self):\n        self.assertEqual(self.start(True), 2)\n"
        extra = "\n    def test_plain_change_continues(self):\n        self.assertEqual(self.start(False), 0)\n"
        for name, new, blocked in [("新增", kept + guard + extra, False), ("刪除", kept, True),
                                   ("弱化", kept + guard.replace("assertEqual(self.start(True), 2)",
                                                               "assertIsNotNone(self.start(True))"), True)]:
            with self.subTest(name=name):
                self.check(snapshot((path, kept + guard, new)), blocked)

    def test_whole_class_skip_of_indirect_whitelist_test_requires_approval(self):
        declaration = "class PremiseTest(unittest.TestCase):\n"
        other = "\n\nclass OtherTest(unittest.TestCase):\n    def test_other(self):\n        self.assertTrue(True)\n"
        old = INDIRECT + other
        skip = '@unittest.skip("暫停")\n'
        for name, new, blocked in [
            ("跳過無關類別", old.replace("class OtherTest", skip + "class OtherTest"), False),
            ("跳過整類", old.replace(declaration, skip + declaration), True),
            ("setUp 跳過", old.replace(declaration, declaration + '    def setUp(self):\n        self.skipTest("暫停")\n\n'), True),
            ("setUpModule 跳過", old.replace(
                declaration, 'def setUpModule():\n    raise unittest.SkipTest("暫停")\n\n\n' + declaration), True),
        ]:
            with self.subTest(name=name):
                self.check(snapshot((INDIRECT_PATH, old, new)), blocked)

    def test_indirect_whitelist_test_change_without_source_requires_approval(self):
        guard = INDIRECT[INDIRECT.index("\n    def test_weakened_assertion_stops"):]
        weakened = INDIRECT.replace("assertEqual(self.start(True), 2)", "assertIsNotNone(self.start(True))")
        for name, new in [("弱化", weakened), ("刪除", INDIRECT.replace(guard, ""))]:
            with self.subTest(name=name):
                data = snapshot((INDIRECT_PATH, INDIRECT, new))
                lines = difflib.unified_diff(INDIRECT.splitlines(True), new.splitlines(True),
                                             "a/" + INDIRECT_PATH, "b/" + INDIRECT_PATH)
                data["diff"] = f"diff --git a/{INDIRECT_PATH} b/{INDIRECT_PATH}\n" + "".join(lines)
                data["sources"] = {}
                self.assertNotIn("lead_whitelist", data["diff"])
                self.check(data, True)

    def test_category_moved_to_python_file_requires_approval(self):
        table = ('RULES = {"lead_whitelist": {"stash_builder": '
                 '{"script": "lead_decision.py", "checks": ["scope"]}}}\n')
        self.check(snapshot((POLICY, BASE, SECOND), ("herdr-tracks/shared/rules.py", "", table)), True)

    def test_new_whitelist_test_does_not_hide_removed_one(self):
        script = ("herdr-tracks/use/lead_decision.py", "limit = 0\n", "limit = 1\n")
        old = "def test_policy():\n    assert allowed('stash_builder') is False\n"
        added = ("herdr-tracks/tests/test_lead_whitelist_limit.py", "", old.replace("policy", "limit"))
        for name, changes, blocked in [("只新增測試", (script, added), False),
                                       ("新增並刪除既有測試", (script, added, (TEST, old, "")), True)]:
            with self.subTest(name=name):
                self.check(snapshot(*changes), blocked)


if __name__ == "__main__":
    unittest.main()
