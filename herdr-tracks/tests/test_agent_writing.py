import unittest

import _paths  # noqa: F401
import policy
import test_lead_run as tlr
from test_body_lint import body_lint


class PromptTest(unittest.TestCase):
    def verdict(self, message, role="builder"):
        ctx = {"ws": "/w", "worktree": "/w/worktree/707/x", "box": "/w/.box", "issue": "707"}
        cmd = f"herdr agent prompt i707-claude-lead '{message}'"
        return policy.decide_command(policy.load(), role, cmd, ctx, ctx["worktree"])[0]

    def test_requires_forge_link(self):
        for link in ("https://github.com/org/repo/issues/707#issuecomment-123",
                     "https://gitlab.com/org/repo/-/issues/707"):
            self.assertEqual(self.verdict(f"驗收有新討論 {link}"), "allow")
        for ref in ("", "#707", "https://example.org/707"):
            with self.subTest(ref=ref):
                self.assertEqual(self.verdict(f"驗收有新討論 {ref}"), "deny")

    def test_requires_single_line(self):
        link = "https://github.com/org/repo/issues/707"
        self.assertEqual(self.verdict(f"有新討論 {link}"), "allow")
        self.assertEqual(self.verdict(f"有新討論\n{link}"), "deny")


class CommentTest(unittest.TestCase):
    def assert_rejected(self, change):
        for kind, result in (("handoff", "測試已通過。"), ("review", "審查通過。"), ("decision", "決定採用方案一。")):
            with self.subTest(kind=kind):
                good = result + "\n證據：https://github.com/org/repo/issues/707#issuecomment-123"
                self.assertTrue(callable(getattr(body_lint, "check_comment", None)), "缺少留言判定")
                self.assertEqual(body_lint.check_comment(good, kind), [])
                self.assertTrue(body_lint.check_comment(change(good), kind))

    def test_rejects_greeting(self):
        for greeting in ("大家好！", "大家好!"):
            self.assert_rejected(lambda body: greeting + body)

    def test_rejects_courtesy(self):
        for phrase in ("謝謝大家！", "謝謝大家!"):
            self.assert_rejected(lambda body: body + "\n" + phrase)
            self.assert_rejected(lambda body: body.replace("\n", f"\n{phrase}\n"))

    def test_rejects_background_first(self):
        self.assert_rejected(lambda body: "背景：本次修改涉及三個模組。\n" + body)

    def test_rejects_missing_evidence(self):
        self.assert_rejected(lambda body: body.splitlines()[0])
        self.assert_rejected(lambda body: body.splitlines()[0] + "\n證據：#707")

