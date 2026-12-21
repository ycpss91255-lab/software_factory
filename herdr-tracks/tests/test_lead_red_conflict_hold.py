import unittest

import _paths
from test_lead_run import GOOD_BUILD, make, ok
from test_red_by_tester_chain import CHAIN, WROTE, chain_drive, names


class LeadRedConflictHoldTest(unittest.TestCase):
    def test_blocked_conflict_writer_does_not_return_to_builder(self):
        conflict = dict(GOOD_BUILD, status="red_conflict", blockers=["tests/test_shared.py"])
        drive = chain_drive(builder=[ok(conflict), ok(GOOD_BUILD)])
        drive.on("test-writer", ok(dict(WROTE, status="blocked_real", blockers=["無法保留雙方斷言"], red_commits=[])))
        runner, drive, _ = make(_paths.tmpdir(), drive=drive, resolved=CHAIN)
        runner.fix(7, "以固定入口合併 origin/agent：merge_base.py --worktree <worktree>")
        order = names(drive)
        self.assertEqual(len(order), 2, order)
        self.assertEqual(order[0], "i7-codex-builder")
        self.assertIn("test-writer", order[1])
        self.assertIn("無法保留雙方斷言", runner.verify(7)["blocker"])
