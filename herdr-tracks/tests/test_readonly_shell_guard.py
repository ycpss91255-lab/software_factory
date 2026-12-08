import json
import os
import subprocess
import sys
import unittest

import _paths  # noqa: F401

HASH = "0123456789abcdef"
HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "hooks", "edit_scope_guard.py")
SKILL = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
READONLY = (("tester", "i7-claude-tester-r1"), ("reviewer", "i7-claude-spec-r1"), ("reviewer", "i7-claude-final-r1"))


class ReadonlyRoleShellHookTest(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(_paths.tmpdir())
        self.ws = os.path.join(self.tmp, "p_ws")
        self.box = os.path.join(self.ws, ".box")
        self.wt = os.path.join(self.ws, "worktree", "7", "demo")
        os.makedirs(os.path.join(self.box, "replay"))
        os.makedirs(os.path.join(self.wt, "tests"))
        for rel in ("calc.py", "tests/test_calc.py"):
            open(os.path.join(self.wt, rel), "w").close()
        for _, agent in READONLY:
            with open(os.path.join(self.box, f"{agent}.state.json"), "w") as f:
                json.dump({"hash": HASH}, f)

    def bash(self, role, agent, cmd, repo=None, cwd=None):
        argv = [sys.executable, "-I", HOOK, "--role", role, "--worktree", self.wt, "--box", self.box,
                "--ws", self.ws, "--agent", agent] + (["--repo", repo] if repo else [])
        data = {"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": cwd or self.wt}
        p = subprocess.run(argv, input=json.dumps(data), capture_output=True, text=True, timeout=60)
        return p.returncode, p.stderr

    def blocked(self, role, agent, cmds):
        for cmd in cmds:
            with self.subTest(role=role, agent=agent, cmd=cmd):
                rc, err = self.bash(role, agent, cmd)
                self.assertEqual(rc, 2, f"{cmd}: {err}")
                self.assertTrue(err.startswith("已擋下"), err)

    def allowed(self, role, agent, cmds):
        for cmd in cmds:
            with self.subTest(role=role, agent=agent, cmd=cmd):
                rc, err = self.bash(role, agent, cmd)
                self.assertEqual(rc, 0, f"{cmd}: {err}")

    def writes(self):
        return ("git add calc.py", "git commit -m wip", "git checkout -- calc.py", "git restore calc.py",
                "git stash", "git reset --hard HEAD~1", "git clean -fd", "git push origin HEAD",
                "touch calc.py", "echo x > calc.py", "echo x >> tests/test_calc.py", f"tee {self.box}/notes.md",
                f"mkdir {self.box}/replay/mine", "rm calc.py", "mv calc.py x.py", "sed -i s/a/b/ calc.py",
                f"python3 -I {SKILL}/use/commit_tdd.py --worktree {self.wt} --message-file {self.box}/m.txt")

    def bypasses(self):
        return ("GIT_DIR=x git commit -m wip", "env GIT_DIR=x git commit -m wip", "env -i git add calc.py",
                "/usr/bin/git commit -m wip", "/usr/bin/touch calc.py", f"/usr/bin/git -C {self.wt} add calc.py",
                "git status && git commit -m wip", "ls; touch calc.py", "git diff | tee calc.py",
                "git log -1 || git reset --hard", "git status\ngit add calc.py", "bash -lc 'git commit -m wip'",
                "sh -c 'touch calc.py'")

    def test_readonly_roles_shell_writes_are_blocked(self):
        for role, agent in READONLY:
            self.blocked(role, agent, self.writes())

    def test_readonly_roles_env_prefix_absolute_path_and_compound_bypasses_are_blocked(self):
        for role, agent in READONLY:
            self.blocked(role, agent, self.bypasses())

    def test_readonly_roles_replay_and_read_only_commands_pass(self):
        replay = (f"python3 -I {SKILL}/tools/accept.py --replay --worktree {self.wt} --branch fix/7-demo "
                  f"--base origin/agent --box {self.box}")
        for role, agent in READONLY:
            self.allowed(role, agent, (replay, "git status", "git log --oneline -3", "git diff origin/agent...HEAD",
                                       f"git -C {self.wt} show HEAD", "ls -la", "cat calc.py",
                                       "python3 -I -m unittest discover -s tests",
                                       "GH_TOKEN=$(gh auth token --user rev) gh pr view 5 --json files",
                                       "GH_TOKEN=$(gh auth token --user rev) gh pr diff 5"))

    def test_readonly_roles_commands_from_their_own_cwd(self):
        src = os.path.join(self.ws, "src")
        os.makedirs(src)
        replay = (f"python3 -I {SKILL}/tools/accept.py --replay --worktree {self.wt} --branch fix/7-demo "
                  f"--base origin/agent --box {self.box} --head {'b' * 40}")
        for role, agent in READONLY:
            with self.subTest(role=role, agent=agent):
                self.assertEqual(self.bash(role, agent, replay, cwd=src)[0], 0)
                self.assertEqual(self.bash(role, agent, "git status", cwd=src)[0], 0)
                self.assertEqual(self.bash(role, agent, f"touch {self.wt}/calc.py", cwd=src)[0], 2)

    def test_readonly_roles_post_their_comment_with_body_file(self):
        for role, agent in READONLY:
            body = os.path.join(self.box, f"{agent}.{HASH}.comment.md")
            self.allowed(role, agent, (f"GH_TOKEN=$(gh auth token --user rev) gh pr comment 5 --body-file {body}",))

    def test_reviewers_post_review_through_post_review_not_a_compound(self):
        for role, agent in READONLY[1:]:
            body = os.path.join(self.box, f"{agent}.{HASH}.comment.md")
            self.allowed(role, agent, (f"GH_TOKEN=$(gh auth token --user rev) python3 -I {SKILL}/use/post_review.py "
                                       f"--pr 5 --head {'a' * 40} --body-file {body}",))
            self.blocked(role, agent, (f"GH_TOKEN=$(gh auth token --user rev) gh pr view 5 && "
                                       f"GH_TOKEN=$(gh auth token --user rev) gh pr review 5 --comment --body-file {body}",))

    def test_readonly_roles_comment_on_another_repo_is_blocked(self):
        for role, agent in READONLY:
            body = os.path.join(self.box, f"{agent}.{HASH}.comment.md")
            own = f"GH_TOKEN=$(gh auth token --user rev) gh pr comment 5 -R o/sf --body-file {body}"
            other = f"GH_TOKEN=$(gh auth token --user rev) gh pr comment 5 -R x/other --body-file {body}"
            with self.subTest(role=role, agent=agent):
                self.assertEqual(self.bash(role, agent, own, repo="o/sf")[0], 0)
                self.assertEqual(self.bash(role, agent, other, repo="o/sf")[0], 2)

    def test_readonly_roles_bash_without_a_command_is_blocked(self):
        for role, agent in READONLY:
            argv = [sys.executable, "-I", HOOK, "--role", role, "--worktree", self.wt, "--box", self.box,
                    "--ws", self.ws, "--agent", agent]
            data = {"tool_name": "Bash", "tool_input": {}, "cwd": self.wt}
            p = subprocess.run(argv, input=json.dumps(data), capture_output=True, text=True, timeout=60)
            self.assertEqual(p.returncode, 2, p.stderr)


if __name__ == "__main__":
    unittest.main()
