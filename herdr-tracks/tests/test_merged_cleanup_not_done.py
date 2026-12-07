import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import _paths  # noqa: F401
import handoff  # noqa: E402
import lead  # noqa: E402
from test_team_close import MERGED_STAGE, HookCase, TeamIO  # noqa: E402


def final_blocks(io):
    return [b for b in (handoff.parse(c) for c in io.comments) if b and handoff.is_final(b)]


class MergedCleanupFailureTest(HookCase):
    def test_cleanup_failure_after_merge_is_not_done_and_posts_no_final_handoff(self):
        io = TeamIO(resume=MERGED_STAGE, fail=("cleanup",))
        r = lead.run_issue(7, io)
        self.assertNotEqual(r["status"], "done")
        self.assertEqual(final_blocks(io), [])
        self.assertIn("cleanup", io.comments[-1])

    def test_rerun_after_cleanup_succeeds_is_done(self):
        io = TeamIO(resume=MERGED_STAGE, fail=("cleanup",))
        self.assertNotEqual(lead.run_issue(7, io)["status"], "done")
        io.fail.clear()
        r = lead.run_issue(7, io)
        self.assertEqual(r["status"], "done")
        self.assertEqual(io.log.count("cleanup"), 2)
        self.assertEqual(len(final_blocks(io)), 1)

    def test_agent_close_and_cleanup_both_failing_is_not_done(self):
        io = TeamIO(resume=MERGED_STAGE, fail=("close_agents", "cleanup"))
        r = lead.run_issue(7, io)
        self.assertNotEqual(r["status"], "done")
        self.assertEqual(final_blocks(io), [])

    def test_cleanup_hook_failure_after_merge_is_not_done_but_cleanup_still_runs(self):
        io = TeamIO(resume=MERGED_STAGE)

        def boom(issue, io_):
            raise RuntimeError("docker down")
        lead.register_cleanup_hook("docker", boom)
        r = lead.run_issue(7, io)
        self.assertNotEqual(r["status"], "done")
        self.assertIn("cleanup", io.log)
        self.assertEqual(final_blocks(io), [])


if __name__ == "__main__":
    unittest.main()
