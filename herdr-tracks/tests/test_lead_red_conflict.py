import unittest

import _paths
from test_lead_run import GOOD_BUILD, make, ok
from test_red_by_tester_chain import CHAIN, WROTE, chain_drive, names, val


class LeadRedConflictTest(unittest.TestCase):
    def test_red_conflict_returns_to_builder_after_writer(self):
        conflict = dict(GOOD_BUILD, status="red_conflict", blockers=["tests/test_shared.py"])
        drive = chain_drive(builder=[ok(conflict), ok(GOOD_BUILD)])
        drive.on("test-writer", ok(dict(WROTE, red_commits=[], summary="已解開測試衝突")))
        runner, drive, _ = make(_paths.tmpdir(), drive=drive, resolved=CHAIN)
        runner.fix(7, "以固定入口合併 origin/agent：merge_base.py --worktree <worktree>")
        order = names(drive)
        self.assertEqual(len(order), 3, order)
        self.assertEqual(order[0], "i7-codex-builder")
        self.assertIn("test-writer", order[1])
        self.assertEqual(val(drive.calls[1], "--gh-user"), "tw-acct")
        self.assertEqual(order[2], order[0])
