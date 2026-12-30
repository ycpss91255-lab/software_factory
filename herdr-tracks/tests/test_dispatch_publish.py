import re
import unittest

import _paths
import herdr_drive as hd


def dispatch(role):
    base = f"/ws/.box/sf-i1031-{role}"
    return hd.submit_message(f"{base}.task.md", f"{base}.schema.json",
                             f"{base}.448def3792afeefa.result.json")


def dispatch_agent(name):
    base = f"/ws/.box/{name}"
    return hd.submit_message(f"{base}.task.md", f"{base}.schema.json",
                             f"{base}.448def3792afeefa.result.json")


def push_clauses(msg):
    return [c for c in re.split(r"[。！？；，\n]", msg) if re.search(r"推送|push\b|push_branch\.py", c)]


class DispatchPublishTest(unittest.TestCase):
    def test_publication_ban_names_comments_and_reviews(self):
        for role in ("codex-builder", "test-writer", "codex-review-spec"):
            with self.subTest(role=role):
                msg = dispatch(role)
                ban = r"(?:不要|不得|禁止|不可|請勿)自行(?:發[布佈]|送出|提交)"
                self.assertNotRegex(msg, rf"(?:^|[。！？\n])\s*{ban}(?:[。！？\n]|$)")
                self.assertRegex(msg, rf"(?=[^。]*留言)(?=[^。]*review)[^。]*{ban}")

    def test_each_publication_ban_clause_names_its_object(self):
        ban = r"(?:不要|不得|禁止|不可|請勿)(?:自行)?(?:發[布佈]|送出|提交)"
        for role in ("builder", "test-writer", "tester", "review-spec", "review-standards", "review-final"):
            with self.subTest(role=role):
                clauses = [c for c in re.split(r"[。！？；，\n]", dispatch(role)) if re.search(ban, c)]
                self.assertTrue(clauses)
                for clause in clauses:
                    self.assertIn("留言", clause)
                    self.assertRegex(clause, r"(?<![-\w])review(?![-\w])")

    def test_push_permission_covers_every_agent_name_form(self):
        denied = r"不|未|沒有|無|禁止|請勿"
        granted = r"授權|允許|可以|必須"
        for name in ("i1031-codex-builder", "i1031-claude-builder"):
            with self.subTest(agent=name):
                msg = dispatch_agent(name)
                self.assertRegex(msg, r"已授權|授權你|授權 builder")
                self.assertIn("push_branch.py", msg)
                self.assertIn("origin", msg)
                self.assertRegex(msg, r"功能分支|feature|工作分支")
        for name in ("sf-i1031-test-writer-r2", "i1031-codex-test-writer", "i1031-claude-test-writer-r2"):
            with self.subTest(agent=name):
                clauses = push_clauses(dispatch_agent(name))
                self.assertTrue([c for c in clauses if re.search(denied, c)])
                self.assertEqual([c for c in clauses if re.search(granted, c) and not re.search(denied, c)], [])
        for name in ("sf-i1031-tester", "i1031-codex-tester-r2", "i1031-codex-review-spec",
                     "sf-i1031-review-standards-r2", "sf-i1031-review-final-r2"):
            with self.subTest(agent=name):
                msg = dispatch_agent(name)
                self.assertNotIn("push_branch.py", msg)
                self.assertEqual([c for c in push_clauses(msg)
                                  if re.search(granted, c) and not re.search(denied, c)], [])

    def test_only_builder_is_authorized_to_open_one_pr_to_integration_branch(self):
        target = r"向整合分支開一個\s*PR\b"
        for role in ("builder", "codex-builder-r2", "claude-builder"):
            with self.subTest(role=role):
                self.assertRegex(dispatch(role), rf"已授權[^。！？；不未禁勿]*open_pr\.py[^。！？；不未禁勿]*{target}")
        for role in ("test-writer", "tester", "review-spec", "review-standards", "review-final"):
            with self.subTest(role=role):
                msg = dispatch(role)
                self.assertNotIn("open_pr.py", msg)
                self.assertNotRegex(msg, target)

    def test_builder_push_permission_is_complete_and_not_contradicted(self):
        denied = r"不|未|沒有|無|禁止|勿"
        other_target = r"force|整合分支|預設分支|其他|別人|\bagent\b|\bmain\b"
        for name in ("sf-i1031-builder", "i1031-codex-builder", "i1031-claude-builder"):
            with self.subTest(agent=name):
                msg = dispatch_agent(name)
                self.assertRegex(msg, rf"已授權(?:(?!{denied})[^。！？；\n])*push_branch\.py"
                                      rf"(?:(?!{denied})[^。！？；\n])*自己的功能分支(?:(?!{denied})[^。！？；\n])*origin")
                self.assertEqual([c for c in push_clauses(msg)
                                  if re.search(denied, c) and not re.search(other_target, c)], [])

    def test_pr_permission_covers_every_agent_name_form(self):
        for name in ("sf-i1031-builder", "i1031-codex-builder", "i1031-claude-builder"):
            with self.subTest(agent=name):
                self.assertRegex(dispatch_agent(name),
                                 r"已授權[^。！？；不未禁勿]*open_pr\.py[^。！？；不未禁勿]*向整合分支開一個\s*PR\b")
        for name in ("sf-i1031-test-writer-r2", "i1031-codex-test-writer", "sf-i1031-tester", "i1031-codex-tester-r2",
                     "i1031-codex-review-spec", "sf-i1031-review-standards-r2", "sf-i1031-review-final-r2"):
            with self.subTest(agent=name):
                clauses = [c for c in re.split(r"[。！？；，\n]", dispatch_agent(name))
                           if re.search(r"(?<![A-Za-z])PR(?![A-Za-z])|open_pr|pull request", c)]
                self.assertEqual([c for c in clauses if re.search(r"授權|允許|可|必須|請|須", c)
                                  and not re.search(r"不|未|沒有|無|禁止|勿", c)], [])

    def test_push_permission_depends_on_role(self):
        grant = r"(?<![不未])(?:授權|允許|可(?:以)?|必須|須依|應依)[^。，]*(?:推送|push\b)"
        with self.subTest(role="builder"):
            msg = dispatch("builder")
            self.assertRegex(msg, r"已授權|授權你|授權 builder")
            self.assertRegex(msg, r"推送|push\b")
            self.assertIn("push_branch.py", msg)
            self.assertIn("origin", msg)
            self.assertRegex(msg, r"(?:自己|本次|目前|當前|本任務|此工作樹|你的)[^。]*(?:分支|branch)")
            self.assertRegex(msg, r"功能分支|feature|工作分支")
        with self.subTest(role="test-writer"):
            msg = dispatch("test-writer")
            self.assertRegex(msg, r"(?:不(?:得|可|要)?|禁止|請勿)[^。]{0,8}(?:推送|push\b)")
            self.assertNotRegex(msg, grant)
        for role in ("review-spec", "review-standards", "review-final"):
            with self.subTest(role=role):
                msg = dispatch(role)
                self.assertNotIn("push_branch.py", msg)
                self.assertNotRegex(msg, grant)
