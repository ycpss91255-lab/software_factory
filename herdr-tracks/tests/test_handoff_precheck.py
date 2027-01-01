import os
import unittest

import _paths  # noqa: F401
import handoff
import test_drive_idle_fallback as idle
from test_review_handoff_gate import GOOD


PROSE = "結論：Codex 不支援此操作。https://example.org/issues/7"
VALID = handoff.render(PROSE, GOOD)
INVALID = handoff.render(PROSE, dict(GOOD, blockers=["Codex 不支援此操作"]))
BROKEN = PROSE + "\n\n```json\n{\n```"


class DrivePrecheck(unittest.TestCase):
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

    def test_repeated_invalid_comment_exhausts_retries(self):
        code, output, prompts = self.submit(*([INVALID] * 12))
        self.assertEqual(code, 4, output)
        self.assertGreater(len(prompts), 1)
        self.assertIn("blockers", output["error"])
