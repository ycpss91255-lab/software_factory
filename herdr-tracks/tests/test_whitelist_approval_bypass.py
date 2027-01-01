import unittest

import test_whitelist_approval as base
from test_whitelist_approval import APPROVAL, BASE, POLICY, RELAXED, snapshot

LINK = "https://github.com/o/r/issues/7#issuecomment-123"


class WhitelistBypassTest(unittest.TestCase):
    check = base.WhitelistGateTest.check

    def test_approval_requires_comment_link(self):
        for record, blocked in [(LINK, False), ("同意", True), ("", True), (LINK.split("#")[0], True)]:
            with self.subTest(record=record):
                data = snapshot((POLICY, BASE, RELAXED))
                data["comments"] = [dict(author="lead", body=APPROVAL.replace(LINK, record))]
                self.check(data, blocked)


if __name__ == "__main__":
    unittest.main()
