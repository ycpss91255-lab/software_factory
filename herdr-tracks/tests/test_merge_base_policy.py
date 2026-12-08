import unittest

import _paths  # noqa: F401
import policy  # noqa: E402

WT = "/ws/worktree/582/merge-base"
CTX = {"worktree": WT, "box": "/ws/.box", "ws": "/ws", "result_hash": "0123456789abcdef", "agent": "i582-codex-builder"}
FORMS = (f"python3 -I /ws/src/herdr-tracks/use/merge_base.py --worktree {WT}",
         f"python3 -I herdr-tracks/use/merge_base.py --worktree {WT}",
         f"python3 -I herdr-tracks/use/merge_base.py --worktree={WT}")


class MergeBasePolicyTest(unittest.TestCase):
    def setUp(self):
        self.pol = policy.load()

    def decide(self, role, cmd):
        return policy.decide_command(self.pol, role, cmd, CTX, CTX["worktree"])

    def test_builder_allowed_with_the_fixed_argument(self):
        for cmd in FORMS:
            with self.subTest(cmd=cmd):
                self.assertEqual(self.decide("builder", cmd), ("allow", ""))

    def test_other_roles_denied(self):
        for role in ("lead", "tester", "test_writer", "reviewer", "supervisor", "researcher", "coordinator"):
            with self.subTest(role=role):
                v, why = self.decide(role, FORMS[1])
                self.assertEqual(v, "deny", why)
                self.assertIn("merge_base.py", why)

    def test_extra_arguments_or_env_prefix_denied_for_builder(self):
        base = f"python3 -I herdr-tracks/use/merge_base.py --worktree {WT}"
        for cmd in (f"{base} --base origin/main", f"{base} --no-verify", f"{base} -m x", f"{base} --work x",
                    f"GIT_AUTHOR_NAME=x {base}", f"env GIT_COMMITTER_EMAIL=x {base}"):
            with self.subTest(cmd=cmd):
                v, why = self.decide("builder", cmd)
                self.assertEqual(v, "deny", why)
                self.assertIn("--worktree", why)

    def test_builder_plain_git_commit_is_still_denied(self):
        for cmd in ("git commit --no-edit", f"git -C {WT} commit -m 'Merge x'"):
            with self.subTest(cmd=cmd):
                v, why = self.decide("builder", cmd)
                self.assertEqual(v, "deny", why)
                self.assertIn("commit_tdd", why)


if __name__ == "__main__":
    unittest.main()
