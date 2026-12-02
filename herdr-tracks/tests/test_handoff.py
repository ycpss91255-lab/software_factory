import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import handoff  # noqa: E402


def blk(**kw):
    b = {"phase": "build", "role": "builder", "issue": 7, "pr": 12, "head_sha": "abc1234",
         "status": "ok", "decisions": [], "blockers": [], "next": "review", "task_hash": "h1"}
    b.update(kw)
    return b


PROSE = "完成實作：新增 X。決定：沿用 Y，因為 Z。證據見 PR 描述。"


class RenderParseTest(unittest.TestCase):
    def test_roundtrip(self):
        body = handoff.render(PROSE, blk())
        self.assertTrue(body.startswith(PROSE))
        self.assertEqual(handoff.parse(body), blk())

    def test_parse_takes_last_block(self):
        body = handoff.render("a", blk(status="failed")) + "\n" + handoff.render("b", blk(status="ok"))
        self.assertEqual(handoff.parse(body)["status"], "ok")

    def test_parse_none_when_missing_or_bad_json(self):
        self.assertIsNone(handoff.parse("只有文字"))
        self.assertIsNone(handoff.parse("x\n```json\n{壞掉\n```"))


class ValidateTest(unittest.TestCase):
    def test_ok(self):
        self.assertEqual(handoff.validate(blk()), [])

    def test_missing_key(self):
        b = blk()
        del b["task_hash"]
        self.assertTrue(any("task_hash" in e for e in handoff.validate(b)))

    def test_unknown_key_rejected(self):
        self.assertTrue(handoff.validate(blk(extra=1)))

    def test_bad_status_phase_role(self):
        self.assertTrue(handoff.validate(blk(status="done")))
        self.assertTrue(handoff.validate(blk(phase="deploy")))
        self.assertTrue(handoff.validate(blk(role="agent")))

    def test_issue_must_be_int_and_sha_hex(self):
        self.assertTrue(handoff.validate(blk(issue="7")))
        self.assertTrue(handoff.validate(blk(head_sha="zzz")))

    def test_agent_names_and_versions_rejected(self):
        for bad in ("由 codex 完成", "claude 4.1 審核", "agy 0.3.2"):
            self.assertTrue(handoff.validate(blk(next=bad)), bad)
        self.assertTrue(handoff.validate(blk(blockers=["codex 卡住"])))

    def test_lead_role_accepted_and_supervisor_kept(self):
        self.assertEqual(handoff.validate(blk(role="lead")), [])
        self.assertEqual(handoff.validate(blk(role="supervisor")), [])
        self.assertTrue(handoff.validate(blk(role="coordinator-x")))

    def test_roles_are_fine(self):
        self.assertEqual(handoff.validate(blk(next="supervisor 驗收")), [])


class CommentTest(unittest.TestCase):
    def test_check_comment_ok(self):
        self.assertEqual(handoff.check_comment(handoff.render(PROSE, blk())), [])

    def test_check_comment_needs_prose_and_block(self):
        self.assertTrue(handoff.check_comment("沒有區塊"))
        self.assertTrue(handoff.check_comment(handoff.render("  ", blk())))


class ResumeTest(unittest.TestCase):
    def bodies(self, *blocks):
        return [handoff.render(PROSE, b) for b in blocks]

    def test_start_when_no_handoff(self):
        r = handoff.resume(["隨便留言", "另一則"])
        self.assertEqual(r["action"], "start")
        self.assertIsNone(r["block"])

    def test_continue_after_ok(self):
        r = handoff.resume(self.bodies(blk(phase="build", status="ok")))
        self.assertEqual((r["action"], r["block"]["phase"]), ("continue", "build"))

    def test_stop_on_blocked_or_failed(self):
        for st in ("blocked", "failed"):
            self.assertEqual(handoff.resume(self.bodies(blk(status=st)))["action"], "stop")

    def test_last_valid_wins_and_invalid_ignored(self):
        bodies = self.bodies(blk(phase="build", status="blocked"), blk(phase="build", status="ok"))
        bodies.append(handoff.render(PROSE, blk(status="oops")))   # 不合法，忽略
        r = handoff.resume(bodies)
        self.assertEqual((r["action"], r["block"]["status"]), ("continue", "ok"))

    def test_duplicate_detection(self):
        bodies = self.bodies(blk(phase="review", task_hash="h9", status="ok"))
        self.assertTrue(handoff.is_duplicate(bodies, blk(phase="review", task_hash="h9")))
        self.assertFalse(handoff.is_duplicate(bodies, blk(phase="review", task_hash="h10")))
        self.assertFalse(handoff.is_duplicate(bodies, blk(phase="fix", task_hash="h9")))


if __name__ == "__main__":
    unittest.main()
