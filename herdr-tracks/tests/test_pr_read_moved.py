import unittest

import test_pr_read_drift as drift
import test_pr_read_merge as merge


class HeadMovedAfterLists(unittest.TestCase):
    def test_original_version_is_reported(self):
        for path in ("verify", "merge"):
            with self.subTest(path=path):
                pr = drift.small()
                first = pr.head
                read = pr.gh

                def gh(*args):
                    if args[:2] == ("pr", "diff"):
                        pr.head = "c" * 40
                    return read(*args)

                pr.gh = gh
                report = drift.stopped(self, pr) if path == "verify" else merge.MergeRecheck.guard(self, pr) or ""
                self.assertIn(first[:7], report)
