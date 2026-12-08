import unittest

import _paths  # noqa: F401
import policy  # noqa: E402

SHA = "29c61bc6cc37cf5a7145d5693e13e3f0d604e054"
BODY = "/ws/.box/i391-codex-review-spec-r2.0123456789abcdef.comment.md"
CTX = {"worktree": "/ws/.worktree/fix-391-x", "box": "/ws/.box", "ws": "/ws"}
ARGS = f"--pr 533 --head {SHA} --body-file {BODY}"
FORMS = (f"python3 -I /ws/src/herdr-tracks/use/post_review.py {ARGS}",
         f"python3 -I herdr-tracks/use/post_review.py {ARGS}",
         f"GH_TOKEN=$(gh auth token --user reviewer-acct-01) python3 -I herdr-tracks/use/post_review.py {ARGS}",
         f"python3 -I herdr-tracks/use/post_review.py --pr=533 --head={SHA} --body-file={BODY}")


class PostReviewPolicyTest(unittest.TestCase):
    def setUp(self):
        self.pol = policy.load()

    def decide(self, role, cmd):
        return policy.decide_command(self.pol, role, cmd, CTX, CTX["worktree"])

    def test_reviewer_allowed_with_the_fixed_arguments(self):
        for cmd in FORMS:
            with self.subTest(cmd=cmd):
                self.assertEqual(self.decide("reviewer", cmd), ("allow", ""))

    def test_other_roles_denied(self):
        for role in ("builder", "test_writer", "tester", "lead", "supervisor", "researcher", "coordinator"):
            with self.subTest(role=role):
                v, why = self.decide(role, FORMS[1])
                self.assertEqual(v, "deny", why)
                self.assertIn("post_review.py", why)

    def test_extra_arguments_denied_for_reviewer(self):
        base = "python3 -I herdr-tracks/use/post_review.py"
        for extra in ("--approve", "--request-changes", "-R other/repo", "--repo=other/repo", "--body x", "-b x",
                      "--p 533", "--force"):
            with self.subTest(extra=extra):
                v, why = self.decide("reviewer", f"{base} {ARGS} {extra}")
                self.assertEqual(v, "deny", why)
                self.assertIn("--pr", why)
                self.assertIn("--body-file", why)


if __name__ == "__main__":
    unittest.main()
