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

    def test_task_routes_explanations_and_blockers(self):
        import test_lead_run as fixture
        import test_team_fills_sections as sections

        runner, _, _ = fixture.make(_paths.tmpdir())
        runner.ctx.update(round=1, pr=12, head="a" * 40)
        _, drive, _ = sections.verify(fixture.GOOD_ISSUE + sections.EXAMPLE, sections.ROOT)
        research = next(tasks[0] for name, tasks in drive.tasks.items() if "research" in name)
        for role, task in (("researcher", research), ("builder", runner.build_task()),
                           ("reviewer", runner.review_task("spec", 12)), ("tester", runner.review_task("tester", 12))):
            with self.subTest(role=role):
                guidance = "\n".join(line for line in task.splitlines() if "decisions" in line and not line.strip().startswith('"'))
                self.assertFalse("並列入交接留言的 decisions" in guidance)
                self.assertRegex(guidance, r"decisions[^\n]{0,40}\[\]")
                self.assertRegex(guidance, "摘要|內文")
                self.assertIn("blockers", guidance)
