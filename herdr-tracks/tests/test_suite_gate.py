import json
import unittest

import test_gates as fixtures
import pr_gates


class SuiteGateTest(unittest.TestCase):
    def test_merge_requires_passing_full_suite_on_current_head(self):
        head = fixtures.G
        config = {"require_full_suite": True, "tester_account": "acceptance",
                  "trusted_authors": ["acceptance", "builder"]}

        def record(sha=head, command="test --all", code=0, author="acceptance"):
            block = {
                "phase": "test", "role": "tester", "issue": 7, "pr": 12,
                "head_sha": sha, "status": "ok", "decisions": [], "blockers": [],
                "next": "交給審查", "task_hash": "0123456789abcdef",
            }
            body = f"完整測試通過：{command} (exit {code})\n```json\n{json.dumps(block)}\n```"
            return {"author": author, "body": body}

        def verdict(comments):
            snapshot = fixtures.pr(comments=comments)
            snapshot.update(head_sha=head, number=12)
            return pr_gates.exit_code(pr_gates.evaluate(snapshot, config))

        self.assertEqual(verdict([record()]), 0)
        for case, comments in {
            "missing": [],
            "old_head": [record(sha=fixtures.R)],
            "changed_only": [record(command="test --changed")],
            "one_file": [record(command="python3 -I -m unittest discover -s tests -p test_a.py")],
            "failed": [record(code=1)],
            "builder": [record(author="builder")],
        }.items():
            with self.subTest(case=case):
                self.assertEqual(verdict(comments), 1)
