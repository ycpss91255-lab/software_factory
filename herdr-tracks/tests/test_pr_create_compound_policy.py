import unittest

import _paths  # noqa: F401
import approvals  # noqa: E402
import policy  # noqa: E402

REPO = "owner-lab-01/software_factory_x"
TOK = "GH_TOKEN=$(gh auth token --user builder-acct-01) "
WT = "/ws/.worktree/feat-395-session-message-verify"
BODY = "/ws/.box/i395-codex-builder.0123456789abcdef.comment.md"
CTX = {"worktree": WT, "box": "/ws/.box", "ws": "/ws", "result_hash": "0123456789abcdef", "agent": "i395-codex-builder"}
CREATE = (f"{TOK}gh pr create --repo {REPO} --base agent --head feat/395-session-message-verify "
          f"--title t --body-file {BODY}")

BYPASSES = {
    "lint_then_create": f"python3 -I herdr-tracks/gates/body_lint.py pr {BODY} && {CREATE}",
    "and": f"true && {CREATE}",
    "or": f"false || {CREATE}",
    "semicolon": f"true; {CREATE}",
    "newline": f"true\n{CREATE}",
    "pipe": f"cat {BODY} | {CREATE}",
    "create_first": f"{CREATE} && true",
    "sh_c": f"sh -c 'true && {TOK}gh pr create --title t --body-file {BODY}'",
    "bash_lc": f"bash -lc 'true; {TOK}gh pr create --title t --body-file {BODY}'",
    "abs_gh": f"true && {TOK}/usr/bin/gh pr create --title t --body-file {BODY}",
    "gh_repo_flag": f"true && {TOK}gh -R {REPO} pr create --title t --body-file {BODY}",
    "subshell": f"true && ({CREATE})",
    "export_first": f"export GH_TOKEN=$(gh auth token --user builder-acct-01); gh pr create --title t --body-file {BODY}",
}


class Base(unittest.TestCase):
    def setUp(self):
        self.pol = policy.load()

    def decide(self, role, cmd):
        return policy.decide_command(self.pol, role, cmd, CTX, CTX["worktree"])


class BuilderCompoundCreateDeniedTest(Base):
    def test_compound_commands_with_gh_pr_create_denied_pointing_to_open_pr(self):
        for name, cmd in BYPASSES.items():
            with self.subTest(case=name):
                v, why = self.decide("builder", cmd)
                self.assertEqual(v, "deny", why)
                self.assertIn("open_pr.py", why)

    def test_approvals_rejects_the_compound_create(self):
        verdict, why, _, rule = approvals.classify_prompt(
            self.pol, "builder", {"type": "command", "command": BYPASSES["lint_then_create"]}, CTX, CTX["worktree"])
        self.assertEqual((verdict, rule), ("reject", "policy"), why)
        self.assertIn("open_pr.py", why)

    def test_single_segment_create_with_body_file_still_allowed(self):
        self.assertEqual(self.decide("builder", CREATE)[0], "allow")

    def test_mentioning_the_words_in_a_search_is_not_hit(self):
        v, why = self.decide("builder", "rg -n 'gh pr create' herdr-tracks | head -n 5")
        self.assertNotIn("open_pr.py", why)

    def test_other_roles_not_hit_by_the_builder_rule(self):
        _, why = self.decide("lead", f"true && {CREATE}")
        self.assertNotIn("open_pr.py", why)


if __name__ == "__main__":
    unittest.main()
