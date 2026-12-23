import json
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


class MovingPull(unittest.TestCase):
    def test_page_drift(self):
        for change in ("head", "total"):
            with self.subTest(change=change):
                pr = base.Pull()
                read = pr.gh

                def gh(*args):
                    data = read(*args)
                    if "after=cursor100" in args and "commits(" in str(args):
                        reply = json.loads(data)
                        node = reply["data"]["repository"]["pullRequest"]
                        if change == "head":
                            node["headRefOid"] = "c" * 40
                        else:
                            node["commits"]["totalCount"] = 109
                        return json.dumps(reply)
                    return data

                pr.gh = gh
                report = stopped(self, pr)
                self.assertRegex(report, "(?i)head|版本" if change == "head" else "109")
                base.check_report(self, report, "commits", 100, 106, pr.head)

    def test_head_moves_before_diff(self):
        pr = small()
        read = pr.gh

        def gh(*args):
            if args[:2] == ("pr", "diff") and pr.head == pr.ids[-1]:
                pr.head = "c" * 40
                pr.messages[pr.head] = pr.messages[pr.ids[-1]]
                pr.rows["commits"][-1] = {"oid": pr.head}
            return read(*args)

        pr.gh = gh
        self.assertRegex(stopped(self, pr), r"(?i)head|末筆|最後|版本")


class SmallPull(unittest.TestCase):
    def test_commit_file_limit(self):
        pr = small()
        pr.commit_files[pr.head] = [dict(filename=f"src/{i}.py") for i in range(3000)]
        report = stopped(self, pr)
        self.assertIn("3000", report)
        self.assertIn(pr.head[:7], report)

    def test_small_missing_rows(self):
        for key in ("commits", "files", "comments", "reviews"):
            with self.subTest(collection=key):
                pr = small()
                pr.totals[key] += 8
                self.assertRegex(stopped(self, pr), r"(?<!\d)8(?!\d)")

    def test_small_head_mismatch(self):
        pr = small()
        pr.head = "b" * 40
        report = stopped(self, pr)
        self.assertRegex(report, r"(?i)head|末筆|最後|版本")
        base.check_report(self, report, "commits", 3, 3, pr.head)
