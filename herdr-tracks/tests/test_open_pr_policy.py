import unittest

import _paths  # noqa: F401
import policy  # noqa: E402

WT = "/ws/.worktree/feat-395-session-message-verify"
BODY = "/ws/.box/i395-codex-builder.0123456789abcdef.comment.md"
TITLE = "/ws/.box/i395-codex-builder.0123456789abcdef.title.txt"
CTX = {"worktree": WT, "box": "/ws/.box", "ws": "/ws", "result_hash": "0123456789abcdef", "agent": "i395-codex-builder"}
ARGS = f"--config /c/config.toml --worktree {WT} --title-file {TITLE} --body-file {BODY}"
FORMS = (f"python3 -I /ws/src/herdr-tracks/use/open_pr.py {ARGS}",
         f"python3 -I herdr-tracks/use/open_pr.py {ARGS}",
         f"python3 -I herdr-tracks/use/open_pr.py --config=/c/config.toml --worktree={WT} --title-file={TITLE} --body-file={BODY}")


class Base(unittest.TestCase):
    def setUp(self):
        self.pol = policy.load()

    def decide(self, role, cmd):
        return policy.decide_command(self.pol, role, cmd, CTX, CTX["worktree"])


class OpenPrPolicyTest(Base):
    def test_builder_allowed_with_the_fixed_arguments(self):
        for cmd in FORMS:
            with self.subTest(cmd=cmd):
                self.assertEqual(self.decide("builder", cmd), ("allow", ""))

    def test_other_roles_denied(self):
        for role in ("lead", "tester", "test_writer", "reviewer", "supervisor", "researcher", "coordinator"):
            with self.subTest(role=role):
                v, why = self.decide(role, FORMS[1])
                self.assertEqual(v, "deny", why)
                self.assertIn("open_pr.py", why)

    def test_extra_arguments_denied_for_builder(self):
        base = f"python3 -I herdr-tracks/use/open_pr.py {ARGS}"
        for extra in ("--repo other/repo", "-R other/repo", "--base main", "--head x", "--title t", "--draft",
                      "--body x", "--title-f t.txt", "--force"):
            with self.subTest(extra=extra):
                v, why = self.decide("builder", f"{base} {extra}")
                self.assertEqual(v, "deny", why)
                self.assertIn("--title-file", why)
                self.assertIn("--body-file", why)



if __name__ == "__main__":
    unittest.main()
