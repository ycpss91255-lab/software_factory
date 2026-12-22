import os
import re
import subprocess
import sys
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


class RolePromptTest(unittest.TestCase):
    verdict = PromptTest.verdict

    def test_every_issue_role_is_held_to_the_rule(self):
        link = "https://github.com/org/repo/issues/707"
        for role in ("lead", "supervisor", "tester", "reviewer", "researcher", "test_writer"):
            for message, expected in ((f"有新討論 {link}", "allow"), ("有新討論", "deny"), (f"有新討論\n{link}", "deny")):
                with self.subTest(role=role, message=message):
                    self.assertEqual(self.verdict(message, role), expected)


class PromptBypassTest(unittest.TestCase):
    verdict = PromptTest.verdict

    def test_link_must_be_inside_the_message(self):
        link = "https://github.com/org/repo/issues/707"
        self.assertEqual(self.verdict(f"有新討論 {link}"), "allow")
        cmd = f"herdr agent prompt i707-claude-lead '有新討論' # {link}"
        ctx = {"ws": "/w", "worktree": "/w/worktree/707/x", "box": "/w/.box", "issue": "707"}
        self.assertNotEqual(policy.decide_command(policy.load(), "builder", cmd, ctx, ctx["worktree"])[0], "allow")


class CommentTest(unittest.TestCase):
    def assert_rejected(self, change):
        for kind, result in (("handoff", "測試已通過。"), ("review", "審查通過。"), ("decision", "決定採用方案一。")):
            with self.subTest(kind=kind):
                good = "結論：" + result + "\n證據：https://github.com/org/repo/issues/707#issuecomment-123"
                self.assertTrue(callable(getattr(body_lint, "check_comment", None)), "缺少留言判定")
                self.assertEqual(body_lint.check_comment(good, kind), [])
                self.assertTrue(body_lint.check_comment(change(good), kind))

    def test_first_nonblank_line_requires_literal_prefix(self):
        for prefix in ("", "結論:", "## 結論："):
            with self.subTest(prefix=prefix):
                self.assert_rejected(lambda body: body.replace("結論：", prefix))
        for kind in ("handoff", "review", "decision"):
            with self.subTest(kind=kind):
                self.assertEqual(body_lint.check_comment("\n \t\n結論：A\nhttps://example.org/707", kind), [])

    def test_only_fixed_evidence_formats(self):
        sha = "4a0dc7132db0f913549fa5687692d5fba61c6c48"
        valid = ("https://example.org/707", "`AGENTS.md:1`", "`herdr-tracks/gates/body_lint.py:271`", sha)
        invalid = ("http://example.org/707", "herdr-tracks/gates/body_lint.py:271",
                   "`missing-707.py:1`", "`Dockerfile:1`", "`AGENTS.md`", "`AGENTS.md:0`",
                   "`/etc/passwd:1`", "4a0dc71", "`4a0dc71`", "commit 4a0dc71", sha[:-1], sha + "a")
        for kind in ("handoff", "review", "decision"):
            for ref in valid + invalid:
                with self.subTest(kind=kind, ref=ref):
                    errors = body_lint.check_comment(f"結論：測試通過。\n{ref}", kind)
                    self.assertEqual(errors == [], ref in valid, errors)

    def test_rejects_greeting(self):
        for greeting in ("大家好！", "大家好!"):
            self.assert_rejected(lambda body: body.replace("結論：", "結論：" + greeting))

    def test_rejects_courtesy(self):
        for phrase in ("謝謝大家！", "謝謝大家!"):
            self.assert_rejected(lambda body: body + "\n" + phrase)
            self.assert_rejected(lambda body: body.replace("\n", f"\n{phrase}\n"))

    def test_rejects_background_first(self):
        self.assert_rejected(lambda body: "背景：本次修改涉及三個模組。\n" + body)

    def test_rejects_missing_evidence(self):
        self.assert_rejected(lambda body: body.splitlines()[0])
        self.assert_rejected(lambda body: body.splitlines()[0] + "\n證據：#707")


HANDOFF_PROSE = "結論：紅燈已提交，下一步由 builder 實作。\n\n證據：https://github.com/org/repo/issues/707#issuecomment-123"
HANDOFF_BLOCK = """```json
{
  "phase": "test",
  "role": "tester",
  "issue": 707,
  "pr": null,
  "head_sha": "abc1234",
  "status": "ok",
  "decisions": [],
  "blockers": [],
  "next": "builder 實作",
  "task_hash": "h1"
}
```"""
DECISION = """結論：進入寫測試階段
coordinator 決定（2026-12-22）

決定：進入寫測試階段
類型：approve
依據：https://github.com/org/repo/issues/707#issuecomment-123

[decision:coordinator-0123456789]
"""


class RealShapeCommentTest(unittest.TestCase):
    def check(self, text, kind):
        self.assertTrue(callable(getattr(body_lint, "check_comment", None)), "缺少留言判定")
        return body_lint.check_comment(text, kind)

    def test_handoff_with_json_block(self):
        self.assertEqual(self.check(f"{HANDOFF_PROSE}\n\n{HANDOFF_BLOCK}\n", "handoff"), [])
        for place, body in (("區塊前", f"{HANDOFF_PROSE}\n\n謝謝大家！\n\n{HANDOFF_BLOCK}\n"),
                            ("區塊後", f"{HANDOFF_PROSE}\n\n{HANDOFF_BLOCK}\n\n謝謝大家！\n")):
            with self.subTest(place=place):
                self.assertTrue(self.check(body, "handoff"))

    def test_decision_with_title_and_marker(self):
        self.assertEqual(self.check(DECISION, "decision"), [])
        self.assertTrue(self.check(DECISION + "\n謝謝大家！\n", "decision"))


class RawFirstLineTest(unittest.TestCase):
    def test_prefix_must_open_the_raw_comment(self):
        good = "結論：測試通過。\nhttps://example.org/707"
        leads = (("JSON 區塊", "```json\n{}\n```\n"), ("決策標記", "[decision:coordinator-0123456789]\n"))
        for kind in ("handoff", "review", "decision"):
            for label, lead in leads:
                with self.subTest(kind=kind, lead=label):
                    self.assertEqual(body_lint.check_comment(good, kind), [])
                    self.assertTrue(body_lint.check_comment(lead + good, kind))


class JsonBlockEvidenceTest(unittest.TestCase):
    def test_sha_in_json_block_is_not_prose_evidence(self):
        block = '```json\n{"head_sha": "4a0dc7132db0f913549fa5687692d5fba61c6c48"}\n```'
        indented = "\n".join("  " + line for line in block.splitlines())
        link = "https://github.com/org/repo/issues/707"
        cases = (("縮排區塊", f"結論：測試通過。\n\n{indented}\n", False),
                 ("頂格區塊", f"結論：測試通過。\n\n{block}\n", False),
                 ("縮排區塊且正文有連結", f"結論：測試通過。\n{link}\n\n{indented}\n", True))
        for kind in ("handoff", "review", "decision"):
            for label, body, accepted in cases:
                with self.subTest(kind=kind, case=label):
                    errors = body_lint.check_comment(body, kind)
                    self.assertEqual(errors == [], accepted, errors)


class CallerRepoEvidenceTest(unittest.TestCase):
    def test_file_evidence_is_resolved_in_the_callers_repo(self):
        repo = _paths.tmpdir()
        subprocess.run(["git", "init", "-q", repo], check=True, capture_output=True, timeout=30)
        os.makedirs(os.path.join(repo, "pkg"))
        with open(os.path.join(repo, "pkg", "only_707.py"), "w", encoding="utf-8") as f:
            f.write("pass\n")
        for kind in ("handoff", "review", "decision"):
            for ref, expected in (("`pkg/only_707.py:1`", 0), ("`AGENTS.md:1`", 1)):
                with self.subTest(kind=kind, ref=ref):
                    note = os.path.join(repo, "note.md")
                    with open(note, "w", encoding="utf-8") as f:
                        f.write(f"結論：測試通過。\n{ref}\n")
                    result = subprocess.run([sys.executable, "-I", body_lint.__file__, kind, note],
                                            cwd=repo, capture_output=True, text=True, timeout=30)
                    self.assertEqual(result.returncode, expected, result.stdout + result.stderr)


class CommonFillerTest(unittest.TestCase):
    def test_rejects_common_closing_phrases(self):
        good = "結論：審查通過。\n證據：https://github.com/org/repo/issues/707#issuecomment-123"
        for phrase in ("希望對你有幫助。", "如有問題請隨時告訴我。"):
            with self.subTest(phrase=phrase):
                self.assertTrue(callable(getattr(body_lint, "check_comment", None)), "缺少留言判定")
                self.assertEqual(body_lint.check_comment(good, "review"), [])
                self.assertTrue(body_lint.check_comment(f"{good}\n{phrase}", "review"))


class TaskTest(unittest.TestCase):
    def tasks(self):
        runner, _, _ = tlr.make(_paths.tmpdir())
        runner.ctx.update(pr=12, round=2)
        tasks = {"builder": runner.build_task(), "test_writer": runner.writer_task({"order": 1, "gh_user": "tw"}, None),
                 "final": runner.final_task(2, [], {})}
        for axis in ("spec", "standards", "tester"):
            tasks[axis] = runner.review_task(axis, 12)
        return tasks.items()

    def test_tasks_explain_fixed_comment_formats(self):
        for role, task in self.tasks():
            rules = "\n".join(line for line in task.splitlines() if "head_sha" not in line)
            for pattern in ("結論：", r"(?i)https(?!://\S+)", r"`[^\n`]*檔案[^\n`]*:行號`",
                            r"(?i)40.{0,12}SHA|SHA.{0,12}40"):
                with self.subTest(role=role, pattern=pattern):
                    self.assertIsNotNone(re.search(pattern, rules))

    def test_tasks_reference_writing_rules(self):
        for role, task in self.tasks():
            with self.subTest(role=role):
                self.assertIsNotNone(re.search(r"references/[^/\s]*(?:writ|adhd)[^/\s]*\.md", task),
                                     f"{role} 缺少寫作規則引用")


class PromptWaitOptionTest(unittest.TestCase):
    def verdict(self, message, flags):
        ctx = {"ws": "/w", "worktree": "/w/worktree/707/x", "box": "/w/.box", "issue": "707"}
        cmd = f"herdr agent prompt i707-claude-lead '{message}' {flags}"
        return policy.decide_command(policy.load(), "builder", cmd, ctx, ctx["worktree"])[0]

    def test_documented_wait_options_keep_the_rule(self):
        link = "https://github.com/org/repo/issues/707"
        for flags in ("--wait --until blocked --until done", "--wait --timeout 5000"):
            for message, expected in ((f"有新討論 {link}", "allow"), ("有新討論", "deny"), (f"有新討論\n{link}", "deny")):
                with self.subTest(flags=flags, message=message):
                    self.assertEqual(self.verdict(message, flags), expected)
