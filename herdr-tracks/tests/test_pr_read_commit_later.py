import unittest

import test_pr_read_all as base


class LaterCommitFiles(unittest.TestCase):
    def test_violation_after_third_page(self):
        for count in (400, 450, 600):
            with self.subTest(count=count):
                pr = base.Pull(1)
                pr.messages[pr.head] = "refactor(x): 整理（REFACTOR）（#7）"
                pr.commit_files[pr.head] = [dict(filename=f"src/{i}.py") for i in range(count)]
                pr.commit_files[pr.head].append(dict(filename="tests/test_late.py"))
                result = pr.gate("refactor_no_test_change")
                self.assertEqual(result["status"], "fail", result)
                self.assertIn("tests/test_late.py", result["detail"])
