import json
from pathlib import Path
import unittest

import test_shared_review_data as shared


class PacketUpgradeTest(unittest.TestCase):
    def setUp(self):
        self.review = review = shared.SharedReviewTest()
        review.setUp()
        review.status = "pending"
        try:
            review.s.r.verify(7)
        except shared.lead_run.Waiting:
            pass
        self.state = Path(review.s.box, "lead-7.state.json")
        self.assertEqual(self.round_data()["stages"]["code_review"], "pass")
        self.packet = review.packet()
        self.assertNotIn("--config", self.replay()["command"])
        review.restart()
        review.status = "success"
        self.config = Path(review.s.box, "sf.toml")
        self.config.write_text("")
        review.s.r.config = str(self.config)
        review.events.clear()

    def round_data(self):
        return json.loads(self.state.read_text())["rounds"]["1"]

    def replay(self):
        checks = json.loads(self.packet.read_text())["checks"]
        replay, = [check for check in checks if check["kind"] == "replay"]
        return replay

    def test_upgrade_refreshes_replay_and_keeps_completed_reviews(self):
        result = self.review.s.r.verify(7)
        verdict = self.round_data().get("verdict", {})
        self.assertEqual(verdict.get("review"), "pass", result)
        self.assertEqual(self.review.events.count("replay"), 1)
        self.assertFalse(any("review-spec" in e or "review-standards" in e
                             for e in self.review.events), self.review.events)
        self.assertEqual(sum("review-final" in e for e in self.review.events), 1)
        replay = self.replay()
        cmd = replay["command"]
        self.assertEqual(cmd[cmd.index("--config") + 1], str(self.config))
        self.assertEqual(cmd[cmd.index("--head") + 1], shared.G)
        self.assertEqual(replay["exit_code"], 0)

    def test_upgrade_returns_failed_replay_for_correction(self):
        self.review.failed = "replay"
        result = self.review.s.r.verify(7)
        verdict = self.round_data().get("verdict", {})
        self.assertEqual(verdict.get("review"), "return", result)
        self.assertIn("unique_check_error", verdict["feedback"])
        self.assertEqual(self.review.events.count("replay"), 1)
        self.assertFalse(any("review-" in e for e in self.review.events))
        self.assertEqual(self.replay()["exit_code"], 1)
