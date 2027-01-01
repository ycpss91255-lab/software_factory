import unittest

import _paths  # noqa: F401
import policy  # noqa: E402

WT = "/w/p_ws/worktree/7/demo"


class TestWriterDiscardCommandTest(unittest.TestCase):
    def setUp(self):
        self.pol = policy.load()
        self.ctx = {"worktree": WT, "box": "/w/p_ws/.box", "ws": "/w/p_ws"}

    def decide(self, cmd, role="test_writer"):
        return policy.decide_command(self.pol, role, cmd, self.ctx, cwd=WT)

    def test_test_writer_may_not_discard_commits_or_changes(self):
        for cmd in ("git reset --hard HEAD~1", "git reset HEAD~1", "git -C " + WT + " reset --hard HEAD~1",
                    "git checkout -- src/a.py", "git checkout HEAD~1 tests/test_a.py", "git restore src/a.py",
                    "git rm tests/test_a.py", "git -C " + WT + " rm -r tests", "git stash", "git clean -fd",
                    "git switch main", "git mv tests/test_a.py tests/test_b.py", "git merge origin/agent",
                    "git pull"):
            v, why = self.decide(cmd)
            self.assertEqual(v, "deny", cmd)
            self.assertIn("#428", why, cmd)

    def test_test_writer_may_still_stage_run_tests_and_commit_red(self):
        for cmd in ("git add tests/test_a.py", "git status", "git log --oneline -3", "git diff",
                    "python3 -I -m unittest discover -s tests -p test_a.py",
                    "python3 -I herdr-tracks/use/commit_tdd.py --worktree " + WT
                    + " --message-file /w/p_ws/.box/i7-commit-msg.txt"):
            self.assertEqual(self.decide(cmd)[0], "allow", cmd)

    def test_builder_keeps_its_git_commands(self):
        for cmd in ("git reset --hard HEAD~1", "git checkout -- src/a.py", "git rm src/a.py"):
            self.assertEqual(self.decide(cmd, role="builder")[0], "allow", cmd)


if __name__ == "__main__":
    unittest.main()
