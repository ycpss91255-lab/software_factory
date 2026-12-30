import re
import unittest

import _paths
import herdr_drive as hd


def dispatch(role):
    base = f"/ws/.box/sf-i1031-{role}"
    return hd.submit_message(f"{base}.task.md", f"{base}.schema.json",
                             f"{base}.448def3792afeefa.result.json")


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
