import hashlib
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

    def test_upgrade_sends_no_new_task_to_completed_reviewers(self):
        tasks = self.review.s.drive.tasks
        completed = {name: list(sent) for name, sent in tasks.items()
                     if any(role in name for role in ("review-spec", "review-standards", "tester"))}
        self.assertEqual(len(completed), 3, completed.keys())
        result = self.review.s.r.verify(7)
        self.assertEqual(self.round_data().get("verdict", {}).get("review"), "pass", result)
        for name, sent in completed.items():
            self.assertEqual(set(tasks[name]), set(sent), f"{name} 收到不同的任務，會重新審查")

    def hold_final(self):
        drive = self.review.s.r.drive

        def hold(argv):
            if "review-final" in argv[argv.index("--name") + 1]:
                raise shared.lead_run.Waiting("blocked", "等待最後把關")
            return drive(argv)

        self.review.s.r.drive = hold
        try:
            outcome = self.review.s.r.verify(7)
        except shared.lead_run.Waiting as wait:
            outcome = wait.detail
        self.assertEqual(outcome, "等待最後把關")
        self.review.restart()
        self.review.s.r.config = str(self.config)

    def test_upgrade_at_final_stage_survives_another_restart(self):
        self.review.s.r.config = None
        self.hold_final()
        self.assertEqual(self.round_data()["stages"]["full_suite"], "success")
        self.assertNotIn("--config", self.replay()["command"])
        self.review.events.clear()
        self.hold_final()
        try:
            outcome = self.review.s.r.verify(7)
        except shared.lead_run.Waiting as wait:
            outcome = wait.detail
        self.assertEqual(self.round_data().get("verdict", {}).get("review"), "pass", outcome)
        self.assertEqual(self.review.events.count("replay"), 1)
        started = [e for e in self.review.events if "review-" in e or "tester" in e]
        self.assertEqual(started, ["i7-claude-review-final"])

    def test_upgrade_reruns_changed_related_command(self):
        calls = self.review.related_files(["tests/test_a.py"])
        result = self.review.s.r.verify(7)
        self.assertEqual(self.round_data().get("verdict", {}).get("review"), "pass", result)
        command = ["remote-test", "--single", "tests/test_a.py"]
        self.assertEqual(calls, [command])
        checks = json.loads(self.packet.read_text())["checks"]
        related, = [check for check in checks if check["kind"] == "related"]
        self.assertEqual((related["command"], related["exit_code"], related["output"]),
                         (command, 0, "remote OK tests=1"))

    def test_upgrade_returns_failed_replay_for_correction(self):
        self.review.failed = "replay"
        result = self.review.s.r.verify(7)
        verdict = self.round_data().get("verdict", {})
        self.assertEqual(verdict.get("review"), "return", result)
        self.assertIn("unique_check_error", verdict["feedback"])
        self.assertEqual(self.review.events.count("replay"), 1)
        self.assertFalse(any("review-" in e for e in self.review.events))
        self.assertEqual(self.replay()["exit_code"], 1)

    def assert_stopped(self):
        try:
            result = self.review.s.r.verify(7)
        except shared.lead_run.Waiting as wait:
            self.assertEqual(wait.reason, "blocked")
            self.assertTrue(wait.detail)
        else:
            self.assertTrue(result.get("blocker"), result)
        self.assertNotIn("verdict", self.round_data())
        self.assertEqual(self.review.events, [])

    def test_truncated_packet_still_stops(self):
        self.packet.write_bytes(self.packet.read_bytes()[:12])
        self.assert_stopped()

    def assert_invalid_packet(self, head=shared.G, **changes):
        packet = json.loads(self.packet.read_text())
        packet["head"] = head
        replay, = [c for c in packet["checks"] if c["kind"] == "replay"]
        replay.update(changes)
        self.packet.write_text(json.dumps(packet))
        state = json.loads(self.state.read_text())
        stages = state["rounds"]["1"]["stages"]
        key = "suite_digest" if "suite_digest" in stages else "review_digest"
        stages[key] = hashlib.sha256(self.packet.read_bytes()).hexdigest()
        self.state.write_text(json.dumps(state))
        self.assert_stopped()

    def test_other_packet_head_still_stops(self):
        self.assert_invalid_packet(head="d" * 40)

    def test_other_check_kind_still_stops(self):
        self.assert_invalid_packet(kind="related")

    def test_invalid_exit_code_still_stops(self):
        self.assert_invalid_packet(exit_code="0")

    def test_invalid_output_still_stops(self):
        self.assert_invalid_packet(output=None)
