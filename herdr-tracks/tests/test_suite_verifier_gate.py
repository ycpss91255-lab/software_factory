import json
import unittest

import test_gates as fixtures
import pr_gates


def record(sha=fixtures.G, command="test --all", code=0, author="fin", phase="review", role="reviewer"):
    block = {
        "phase": phase, "role": role, "issue": 7, "pr": 12,
        "head_sha": sha, "status": "ok", "decisions": [], "blockers": [],
        "next": "交給合併閘門", "task_hash": "0123456789abcdef",
    }
    body = f"完整測試通過：{command} (exit {code})\n```json\n{json.dumps(block)}\n```"
    return {"author": author, "body": body}


def verdict(comments, **options):
    config = dict(require_full_suite=True, tester_account="acc", final_reviewer_account="fin",
                  trusted_authors=["acc", "fin", "builder", "rev"], **options)
    snapshot = fixtures.pr(comments=comments)
    snapshot.update(head_sha=fixtures.G, number=12)
    return pr_gates.exit_code(pr_gates.evaluate(snapshot, config))


class SuiteVerifierGateTest(unittest.TestCase):
    def test_merge_requires_current_final_reviewer_success(self):
        self.assertEqual(verdict([record()]), 0)
        for case, comments in {
            "missing": [],
            "old_head": [record(sha=fixtures.R)],
            "failed": [record(code=1)],
            "changed_only": [record(command="test --changed")],
            "one_file": [record(command="python3 -I -m unittest discover -s tests -p test_a.py")],
            "builder": [record(author="builder")],
            "first_review": [record(author="rev")],
            "acceptance": [record(author="acc", phase="test", role="tester")],
        }.items():
            with self.subTest(case=case):
                self.assertEqual(verdict(comments), 1)
