import unittest

import _paths  # noqa: F401
import approvals  # noqa: E402
import policy  # noqa: E402

SHA = "29c61bc6cc37cf5a7145d5693e13e3f0d604e054"
REPO = "owner-lab-01/software_factory_x"
TOK = "GH_TOKEN=$(gh auth token --user reviewer-acct-01) "
BODY = "/ws/.box/i391-codex-review-spec-r2.0123456789abcdef.comment.md"
CTX = {"worktree": "/ws/.worktree/fix-391-x", "box": "/ws/.box", "ws": "/ws", "result_hash": "0123456789abcdef",
       "agent": "i391-codex-review-spec-r2"}
REVIEW = f"{TOK}gh pr review 533 -R {REPO} --comment --body-file {BODY}"

PILOT_B = f"{TOK}gh pr view 533 -R {REPO} --json headRefOid --jq .headRefOid | rg -x '{SHA}' && {REVIEW}"
PILOT_D_SPEC = (f"export GH_TOKEN=$(gh auth token --user reviewer-acct-01)\n"
                f"review_head=$(gh pr view 479 --repo {REPO} --json headRefOid --jq .headRefOid) && "
                f"test \"$review_head\" = {SHA} && gh pr review 479 --repo {REPO} --comment --body-file {BODY}")
PILOT_D_STANDARDS = (f"test \"$({TOK}gh pr view 479 -R {REPO} --json headRefOid --jq .headRefOid)\" = {SHA} && "
                     f"{TOK}gh pr review 479 -R {REPO} --comment --body-file {BODY}")

BYPASSES = {
    "pilot_b": PILOT_B,
    "pilot_d_spec": PILOT_D_SPEC,
    "pilot_d_standards": PILOT_D_STANDARDS,
    "and": f"true && {REVIEW}",
    "or": f"false || {REVIEW}",
    "semicolon": f"true; {REVIEW}",
    "newline": f"true\n{REVIEW}",
    "pipe": f"cat {BODY} | {REVIEW}",
    "review_first": f"{REVIEW} && true",
    "sh_c": f"sh -c 'true && {TOK}gh pr review 533 --comment --body-file {BODY}'",
    "bash_lc": f"bash -lc 'true; {TOK}gh pr review 533 --comment --body-file {BODY}'",
    "abs_gh": f"true && {TOK}/usr/bin/gh pr review 533 --comment --body-file {BODY}",
    "gh_repo_flag": f"true && {TOK}gh -R {REPO} pr review 533 --comment --body-file {BODY}",
    "gh_repo_eq": f"true && {TOK}gh --repo={REPO} pr review 533 --comment --body-file {BODY}",
    "subshell": f"true && ({REVIEW})",
    "export_first": f"export GH_TOKEN=$(gh auth token --user reviewer-acct-01); gh pr review 533 --comment --body-file {BODY}",
}


class ReviewerCompoundReviewDeniedTest(unittest.TestCase):
    def setUp(self):
        self.pol = policy.load()

    def test_compound_commands_with_gh_pr_review_denied_pointing_to_post_review(self):
        for name, cmd in BYPASSES.items():
            with self.subTest(case=name):
                v, why = policy.decide_command(self.pol, "reviewer", cmd, CTX, CTX["worktree"])
                self.assertEqual(v, "deny", why)
                self.assertIn("post_review.py", why)

    def test_approvals_rejects_the_full_pilot_commands(self):
        for name in ("pilot_b", "pilot_d_spec", "pilot_d_standards"):
            with self.subTest(case=name):
                verdict, why, _, rule = approvals.classify_prompt(
                    self.pol, "reviewer", {"type": "command", "command": BYPASSES[name]}, CTX, CTX["worktree"])
                self.assertEqual((verdict, rule), ("reject", "policy"), why)
                self.assertIn("post_review.py", why)

    def test_simple_review_with_body_file_denied_pointing_to_post_review(self):
        v, why = policy.decide_command(self.pol, "reviewer", REVIEW, CTX, CTX["worktree"])
        self.assertEqual(v, "deny", why)
        self.assertIn("post_review.py", why)

    def test_compound_without_gh_pr_review_not_hit(self):
        cmd = f"{TOK}gh pr view 533 -R {REPO} --json headRefOid --jq .headRefOid | rg -x '{SHA}'"
        v, why = policy.decide_command(self.pol, "reviewer", cmd, CTX, CTX["worktree"])
        self.assertNotIn("post_review.py", why)
        self.assertEqual(v, "allow", why)

    def test_mentioning_the_words_in_a_search_is_not_hit(self):
        cmd = "rg -n 'gh pr review' herdr-tracks | head -n 5"
        v, why = policy.decide_command(self.pol, "reviewer", cmd, CTX, CTX["worktree"])
        self.assertNotIn("post_review.py", why)

    def test_other_roles_not_hit_by_compound_rule_but_denied_direct_review(self):
        for role in ("builder", "lead"):
            with self.subTest(role=role):
                v, why = policy.decide_command(self.pol, role, f"true && {REVIEW}", CTX, CTX["worktree"])
                self.assertNotIn("核准提示會收合又硬切", why)
                self.assertEqual(v, "deny", why)
                self.assertIn("post_review.py", why)


if __name__ == "__main__":
    unittest.main()
