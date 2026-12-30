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
