import unittest

import _paths  # noqa: F401
import handoff


class RoleDecisions(unittest.TestCase):
    def test_worker_decisions_require_redirection(self):
        for role, phase in (("builder", "build"), ("tester", "test"), ("reviewer", "review"),
                            ("researcher", "research"), ("supervisor", "report"), ("admin", "report")):
            with self.subTest(role=role):
                block = handoff.parse(handoff.skeleton(phase, role, 7, None, "", "task"))
                self.assertEqual([], handoff.check_comment(handoff.render("測試說明", block)))
                block["decisions"] = ["測試說明"]
                body = handoff.render("交接", block)
                self.assertEqual([], handoff.check_raw(handoff.blocks(body)[0]))
                self.assertEqual(block, handoff.latest([body]))
                errors = handoff.check_comment(body)
                if role in ("supervisor", "admin"):
                    self.assertEqual([], errors)
                else:
                    message = " ".join(errors)
                    self.assertIn("decisions", message)
                    self.assertIn("[]", message)
                    self.assertRegex(message, "摘要|內文")
                    self.assertIn("blockers", message)
