import unittest

import test_policy_commit_bypass as fixtures


class CommitWorktreeFormsTest(unittest.TestCase):
    setUp = fixtures.CommitBypassTest.setUp
    guard = fixtures.CommitBypassTest.guard

    def test_other_worktree_is_denied_in_every_argument_and_environment_form(self):
        script = (f"python3 -I {self.ws}/.herdr-tracks/app/use/commit_tdd.py"
                  f" --message-file {self.box}/i7-commit-msg.txt")
        add = "git add tests/test_demo.py"
        cases = {
            f"{script} --worktree={self.wt}": 0,
            f"{script} --worktree={self.other}": 2,
            f"{script} --worktree {self.wt} --worktree {self.other}": 2,
            f"{script} --worktree {self.wt}/../../8/other": 2,
            f"GIT_WORK_TREE={self.other} {add}": 2,
            f"GIT_COMMON_DIR={self.other} {add}": 2,
            f"GIT_OBJECT_DIRECTORY={self.other} {add}": 2,
        }
        for role in ("builder", "test_writer"):
            for command, code in cases.items():
                with self.subTest(role=role, command=command.replace(str(self.ws), "<ws>")):
                    result = self.guard(role, command)
                    self.assertEqual(result.returncode, code, result.stdout + result.stderr)
                    if code:
                        self.assertTrue(result.stderr.strip())
