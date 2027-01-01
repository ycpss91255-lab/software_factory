import json
import unittest
from pathlib import Path

import test_lead_merge_proof as proof
from test_lead_run import GOOD_BUILD, ok
from test_red_by_tester_chain import val


class MergeCase:
    def setUp(self):
        super().setUp()
        self.case = proof.LeadMergeProofTest()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        root = Path(self.case.tmp, "p_ws", ".herdr-tracks")
        (root / "settings").mkdir(parents=True, exist_ok=True)
        policy = dict(priority=dict(test_writers=["codex", "agy", "claude"]),
                      reserve=dict(codex=10, agy=15, claude=5))
        (root / "settings/role_switch.json").write_text(json.dumps(dict(key="role_switch", value=policy)))
        self.snapshot = root / "weekly-quota.json"
        self.attempts = []
        self.case.dispatch = self.dispatch

    def quota(self, remaining):
        stats = {name: dict(remaining=value, logged_in=True, approval=True)
                 for name, value in dict(codex=remaining, agy=70, claude=80).items()}
        self.snapshot.write_text(json.dumps(stats))

    def dispatch(self, argv):
        if "test-writer" in val(argv, "--name"):
            self.attempts.append(val(argv, "--kind"))
            raise KeyboardInterrupt
        return self.case.drive(argv)

    def conflict(self):
        self.case.h.start_merge()
        conflict = dict(GOOD_BUILD, status="red_conflict", blockers=self.case.paths)
        self.case.drive.on("builder", ok(conflict))
        self.case.runner().sync_base(7, "合併 origin/agent")

    def confirmation(self):
        self.case.merged = self.case.h.merge("a = 5\n")
        self.case.resumed().verify(7)


class MergeSelectionTest(MergeCase, unittest.TestCase):
    def check_selection(self, stage):
        self.quota(9)
        with self.assertRaises(KeyboardInterrupt):
            stage()
        self.assertEqual(self.attempts, ["agy"])

    def test_conflict_selects_eligible_writer(self):
        self.check_selection(self.conflict)

    def test_confirmation_selects_eligible_writer(self):
        self.check_selection(self.confirmation)
