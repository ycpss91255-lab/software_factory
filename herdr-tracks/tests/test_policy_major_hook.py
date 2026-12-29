import json
import unittest

import test_policy_commit_bypass as fixtures


class MajorHookTest(unittest.TestCase):
    setUp = fixtures.CommitBypassTest.setUp
    guard = fixtures.CommitBypassTest.guard

    def test_blocked_major_command_records_one_actionable_escalation(self):
        command = "sudo ls"
        result = self.guard("builder", command)
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertTrue(result.stderr.strip())
        audit = self.box / "approvals-7.jsonl"
        self.assertTrue(audit.is_file(), "missing approvals-7.jsonl after blocked command")
        entries = [json.loads(line) for line in audit.read_text().splitlines()]
        self.assertEqual(len(entries), 1)
        entry = entries[0]
        self.assertEqual(entry["action"], "escalate")
        self.assertEqual(entry["target"], command)
        self.assertRegex(entry["basis"], "系統權限|提權|提升權限|管理員")
        choices = json.dumps({k: v for k, v in entry.items() if k != "basis"}, ensure_ascii=False)
        self.assertRegex(choices, "拒絕|擋下|退回|改用|改寫")
        self.assertRegex(choices, "上報|核准|批准")
