from pathlib import Path

from test_lead_run_wrong_stash_resume import (
    GOOD_BUILD, OLD_TEST, WRONG, StashFixture, chain_drive, ok,
)


class WriterBackupTest(StashFixture):
    def verify_round(self):
        return self.runner(chain_drive(builder=[WRONG, ok(GOOD_BUILD)])).verify(7)

    def test_completed_red_replaces_uncommitted_draft_without_hold(self):
        def draft():
            (self.root / "test_x.py").write_text(OLD_TEST.replace("[1]", "[1, 3]"))

        self.change = draft
        result = self.verify_round()
        self.assertFalse(result.get("blocker"), result.get("blocker"))
        self.assertEqual(len(self.seen), 1)
        self.assertEqual(self.seen[0]["test_x.py"], OLD_TEST.replace("[1]", "[1, 2]"))
        self.assertEqual(self.git("status", "--porcelain"), "")
