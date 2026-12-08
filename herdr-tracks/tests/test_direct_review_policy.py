import unittest

import _paths  # noqa: F401
import approvals  # noqa: E402
import policy  # noqa: E402

REPO = "owner-lab-01/software_factory_x"
SHA = "29c61bc6cc37cf5a7145d5693e13e3f0d604e054"
TOK = "GH_TOKEN=$(gh auth token --user reviewer-acct-01) "
BODY = "/ws/.box/i615-codex-review-spec-r1.0123456789abcdef.comment.md"
CTX = {"worktree": "/ws/worktree/615/x", "box": "/ws/.box", "ws": "/ws", "skill": "/ws/src/.agents/skills/tdd-workflow"}
NON_ADMIN = ("coordinator", "lead", "supervisor", "builder", "tester", "test_writer", "reviewer", "researcher")

DIRECT = {
    "approve": f"{TOK}gh pr review 5 --approve",
    "approve_short": f"{TOK}gh pr review 5 -a",
    "request_changes": f"{TOK}gh pr review 5 --request-changes --body-file {BODY}",
    "request_changes_short": f"{TOK}gh pr review 5 -r -F {BODY}",
    "comment_body_file": f"{TOK}gh pr review 5 --comment --body-file {BODY}",
    "comment_body_file_eq": f"{TOK}gh pr review 5 --comment --body-file={BODY}",
    "comment_F": f"{TOK}gh pr review 5 -c -F {BODY}",
    "approve_b": f"{TOK}gh pr review 5 --approve -b ok",
    "approve_body": f"{TOK}gh pr review 5 --approve --body ok",
    "no_flag": f"{TOK}gh pr review 5",
    "abs_gh": f"{TOK}/usr/bin/gh pr review 5 --approve",
    "repo_short": f"{TOK}gh pr review 5 -R {REPO} --approve",
    "repo_global_short": f"{TOK}gh -R {REPO} pr review 5 --approve",
    "repo_global_eq": f"{TOK}gh --repo={REPO} pr review 5 --approve",
    "env_prefix": f"env {TOK}gh pr review 5 --approve",
    "env_flag_prefix": f"env -u GH_HOST {TOK}gh pr review 5 --approve",
    "two_assignments": f"GH_HOST=github.com {TOK}gh pr review 5 --approve",
    "command_prefix": f"command {TOK}gh pr review 5 --approve",
    "quoted_gh": f"{TOK}\"gh\" pr review 5 --approve",
    "url_target": f"{TOK}gh pr review https://github.com/{REPO}/pull/5 --approve",
    "compound": f"{TOK}gh pr view 5 -R {REPO} --json headRefOid && {TOK}gh pr review 5 --approve",
    "sh_c": f"sh -c '{TOK}gh pr review 5 --approve'",
}


class DirectReviewDeniedTest(unittest.TestCase):
    def setUp(self):
        self.pol = policy.load()

    def test_single_segment_approve_denied_for_reviewer_pointing_to_post_review(self):
        v, why = policy.decide_command(self.pol, "reviewer", f"{TOK}gh pr review 5 --approve", CTX, CTX["worktree"])
        self.assertEqual(v, "deny", why)
        self.assertIn("post_review.py", why)

    def test_every_direct_form_denied_for_every_non_admin_role(self):
        for role in NON_ADMIN:
            for name, cmd in DIRECT.items():
                with self.subTest(role=role, case=name):
                    v, why = policy.decide_command(self.pol, role, cmd, CTX, CTX["worktree"])
                    self.assertEqual(v, "deny", why)
                    self.assertIn("post_review.py", why)

    def test_approvals_rejects_single_segment_approve_by_policy(self):
        for role in NON_ADMIN:
            with self.subTest(role=role):
                verdict, why, _, rule = approvals.classify_prompt(
                    self.pol, role, {"type": "command", "command": f"{TOK}gh pr review 5 --approve"}, CTX,
                    CTX["worktree"])
                self.assertEqual((verdict, rule), ("reject", "policy"), why)
                self.assertIn("post_review.py", why)

    def test_admin_still_allowed(self):
        for cmd in (f"{TOK}gh pr review 5 --approve", f"{TOK}gh pr review 5 --comment --body-file {BODY}"):
            with self.subTest(cmd=cmd):
                self.assertEqual(policy.decide_command(self.pol, "admin", cmd, CTX, CTX["worktree"])[0], "allow")

    def test_post_review_entry_still_allowed_for_reviewer(self):
        cmd = (f"{TOK}python3 -I /ws/src/.agents/skills/tdd-workflow/herdr-tracks/use/post_review.py "
               f"--pr 5 --head {SHA} --body-file {BODY}")
        v, why = policy.decide_command(self.pol, "reviewer", cmd, CTX, CTX["worktree"])
        self.assertEqual(v, "allow", why)

    def test_searching_for_the_words_is_not_hit(self):
        for cmd in ("rg -n 'gh pr review' herdr-tracks", "grep -rn \"gh pr review --approve\" herdr-tracks"):
            with self.subTest(cmd=cmd):
                _, why = policy.decide_command(self.pol, "reviewer", cmd, CTX, CTX["worktree"])
                self.assertNotIn("post_review.py", why)


if __name__ == "__main__":
    unittest.main()
