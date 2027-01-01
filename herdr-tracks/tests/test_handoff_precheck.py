import os
import unittest

import _paths  # noqa: F401
import handoff
import test_drive_idle_fallback as idle
from test_review_handoff_gate import BAD, GOOD


PROSE = "結論：Codex 不支援此操作。https://example.org/issues/7"
VALID = handoff.render(PROSE, GOOD)
INVALID = handoff.render(PROSE, dict(GOOD, blockers=["Codex 不支援此操作"]))
BROKEN = PROSE + "\n\n```json\n{\n```"
GATE_ONLY = {"task_hash": BAD, "blockers": dict(GOOD, blockers=["缺少權限"]), "next": dict(GOOD, next="可能是設定錯誤")}


class DrivePrecheck(unittest.TestCase):
    def test_fallback_idle_returns_invalid_comment_before_timeout(self):
        worker = idle.IdleFallbackTest()

        def submit_invalid():
            worker.write_result()
            path = next(worker.box.glob("worker.*.result.json"))
            path.with_name(path.name.replace(".result.json", ".comment.md")).write_text(INVALID)

        code, output, prompts, _ = worker.drive(idle.FALLBACK, [(0, submit_invalid)] * 5, status="idle")
        self.assertGreater(len(prompts), 1, output)
        self.assertIn("blockers", prompts[1])
        self.assertEqual(code, 4, output)
        self.assertIn("blockers", output["error"])

    def test_result_and_comment_share_three_retries(self):
        worker = idle.IdleFallbackTest()

        def invalid_comment():
            worker.write_result()
            path = next(worker.box.glob("worker.*.result.json"))
            path.with_name(path.name.replace(".result.json", ".comment.md")).write_text(INVALID)

        events = [(0, lambda: worker.write_result("{}"))] + [(0, invalid_comment)] * 5
        code, output, prompts, _ = worker.drive(idle.MATCHED, events)
        self.assertEqual(code, 4, output)
        self.assertEqual(len(prompts), 4)
        self.assertIn("結果不合格", prompts[1])
        for prompt in prompts[2:]:
            self.assertIn("blockers", prompt)
        self.assertIn("blockers", output["error"])

    def submit(self, *bodies):
        worker = idle.IdleFallbackTest()

        def write(body):
            worker.write_result()
            path = next(worker.box.glob("worker.*.result.json"))
            path.with_name(path.name.replace(".result.json", ".comment.md")).write_text(body)

        events = [(0, lambda body=body: write(body)) for body in bodies]
        return worker.drive(idle.MATCHED, events)[:3]

    def test_return_invalid_comment_to_worker_before_accepting_result(self):
        for body in (INVALID, PROSE, BROKEN):
            with self.subTest(body=body):
                code, output, prompts = self.submit(body, VALID)
                self.assertEqual(code, 0, output)
                self.assertEqual(len(prompts), 2, output)
                returned = prompts[1][len(os.path.commonprefix(prompts)):]
                self.assertRegex(returned, "交接|留言")
                self.assertRegex(returned, "blockers" if body == INVALID else "JSON|區塊")

    def test_every_gate_rule_is_checked_before_accepting_result(self):
        for field, block in GATE_ONLY.items():
            with self.subTest(field=field):
                code, output, prompts = self.submit(handoff.render(PROSE, block), VALID)
                self.assertEqual(code, 0, output)
                self.assertEqual(len(prompts), 2, output)
                self.assertIn(field, prompts[1][len(os.path.commonprefix(prompts)):])

    def test_repeated_invalid_comment_exhausts_retries(self):
        code, output, prompts = self.submit(*([INVALID] * 12))
        self.assertEqual(code, 4, output)
        self.assertGreater(len(prompts), 1)
        self.assertIn("blockers", output["error"])

    def test_repeated_missing_or_broken_block_exhausts_retries(self):
        for body in (PROSE, BROKEN):
            with self.subTest(body=body):
                code, output, prompts = self.submit(*([body] * 12))
                self.assertEqual(code, 4, output)
                self.assertGreater(len(prompts), 1)
                self.assertRegex(output["error"], "JSON|區塊")
