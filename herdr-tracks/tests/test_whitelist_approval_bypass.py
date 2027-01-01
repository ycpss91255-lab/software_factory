import difflib
import unittest

import test_whitelist_approval as base
from test_whitelist_approval import APPROVAL, BASE, FIRST, POLICY, RELAXED, SECOND, snapshot

LINK = "https://github.com/o/r/issues/7#issuecomment-123"


class WhitelistBypassTest(unittest.TestCase):
    check = base.WhitelistGateTest.check

    def test_approval_requires_comment_link(self):
        for record, blocked in [(LINK, False), ("同意", True), ("", True), (LINK.split("#")[0], True)]:
            with self.subTest(record=record):
                data = snapshot((POLICY, BASE, RELAXED))
                data["comments"] = [dict(author="lead", body=APPROVAL.replace(LINK, record))]
                self.check(data, blocked)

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


if __name__ == "__main__":
    unittest.main()
