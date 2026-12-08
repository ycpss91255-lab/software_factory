import os
import unittest

import _paths
import lead  # noqa: E402
import lead_run  # noqa: E402
import policy  # noqa: E402
import test_lead_run as tlr  # noqa: E402
from test_merge_conflict_queue import PILOT_A, status, team  # noqa: E402
from test_merge_binding import view  # noqa: E402
from test_red_by_tester_chain import CHAIN  # noqa: E402

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(lead_run.__file__)), "merge_base.py")


class BuilderMergeBaseTextTest(unittest.TestCase):
    def runner(self, **kw):
        r, _, _ = tlr.make(_paths.tmpdir(), config="/c/config.toml", **kw)
        return r

    def expected(self, r):
        return f"python3 -I {SCRIPT} --worktree {r.wt_path}"

    def test_builder_task_names_the_fixed_merge_base_entry(self):
        classic, chain = self.runner(), self.runner(resolved=CHAIN)
        for name, (r, t) in {"classic": (classic, classic.build_task()),
                             "fix": (classic, classic.build_task(feedback="修正 X")),
                             "chain": (chain, chain.build_task())}.items():
            with self.subTest(task=name):
                self.assertIn(self.expected(r), t)

    def test_runner_merge_base_command_is_allowed_by_policy_for_the_builder(self):
        r = self.runner()
        cmd = getattr(r, "merge_base_command", lambda n: None)(r.n)
        self.assertEqual(cmd, self.expected(r))
        ctx = {"worktree": r.wt_path, "box": r.box, "ws": r.ws}
        self.assertEqual(policy.decide_command(policy.load(), "builder", cmd, ctx, r.wt_path), ("allow", ""))


class ConflictFixRoundTextTest(unittest.TestCase):
    def fix_text(self, hook=None):
        io, _, fixes, _ = team([view(), view(), view(state="MERGED")], [PILOT_A, status(), status(state="MERGED")])
        if hook:
            io.merge_base_command = hook
        lead.run_issue(7, io)
        return fixes[0]

    def test_conflict_fix_round_points_to_the_runner_merge_base_command(self):
        fb = self.fix_text(lambda issue: "python3 -I /s/herdr-tracks/use/merge_base.py --worktree /w/7")
        self.assertIn("python3 -I /s/herdr-tracks/use/merge_base.py --worktree /w/7", fb)
        self.assertIn("git add", fb)
        self.assertNotIn("無法以允許的方式完成", fb)

    def test_without_a_runner_hook_the_fix_round_still_names_merge_base(self):
        fb = self.fix_text()
        self.assertIn("herdr-tracks/use/merge_base.py --worktree <worktree>", fb)
        self.assertNotIn("無法以允許的方式完成", fb)


if __name__ == "__main__":
    unittest.main()
