import unittest

import test_pr_read_all as base


class LateFeedback(unittest.TestCase):
    def test_late_privacy_violation(self):
        for key in ("comments", "reviews"):
            with self.subTest(collection=key):
                pr = base.Pull(1)
                pr.rows[key] = [dict(body="紀錄", author=dict(login="rev")) for _ in range(102)]
                pr.rows[key][-1]["body"] = "sample" + "@example.org"
                pr.totals[key] = 102
                result = pr.gate("privacy_clean")
                self.assertEqual(result["status"], "fail", result)
                self.assertIn("comment[101]", result["detail"])
