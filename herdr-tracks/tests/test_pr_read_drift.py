import unittest

import _paths  # noqa: F401
import test_pr_read_all as base


def small():
    pr = base.Pull(3)
    pr.rows["files"] = pr.rows["files"][:2]
    pr.totals["files"] = 2
    return pr


def stopped(case, pr):
    return base.IncompletePull.stopped(case, pr)


class SmallPull(unittest.TestCase):
    def test_small_missing_rows(self):
        for key in ("commits", "files", "comments", "reviews"):
            with self.subTest(collection=key):
                pr = small()
                pr.totals[key] += 8
                self.assertRegex(stopped(self, pr), r"(?<!\d)8(?!\d)")

    def test_small_head_mismatch(self):
        pr = small()
        pr.head = "b" * 40
        self.assertRegex(stopped(self, pr), r"(?i)head|末筆|最後|版本")
