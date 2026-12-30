import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import _paths  # noqa: F401
import cleanup  # noqa: E402
import lead_io  # noqa: E402
from test_lead_resume import OPEN, ResumeIOForRunner, _block, _comment  # noqa: E402
from test_lead_run import make  # noqa: E402

HOME_POSIX = "/ho" + "me/someone/.claude.json.tmp"
HOME_WIN = "C:" + "\\Us" + "ers\\someone\\AppData\\x.json"
TOKEN = "gh" + "p_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"


class RecordingIO(ResumeIOForRunner):
    def __init__(self, pr=None, comments=()):
        super().__init__(pr, comments)
        self.bodies = []

    def comment(self, issue, body):
        self.bodies.append(body)
        return "https://example.test/c/1"


class CleanupCommentRedactTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)

    def run_cleanup(self, text, rc=1):
        io = RecordingIO(dict(OPEN, state="MERGED"), [_comment(_block("builder", "build"))])
        r, _, _ = make(self.d.name, io=io)

        def sh(argv, timeout=None):
            if "--comment-out" in argv:
                with open(argv[argv.index("--comment-out") + 1], "w", encoding="utf-8") as f:
                    f.write(text)
            return rc, "{}"
        r.sh = sh
        r.resume_state(7)
        try:
            r.cleanup(7)
        except lead_io.GhError:
            pass
        return io.bodies

    def test_failed_output_home_paths_and_tokens_are_not_posted(self):
        text = ("workflow 完成後的清理結果\n- 資料夾信任記錄 worktree/7/demo：失敗（PermissionError: "
                f"{HOME_POSIX}；{HOME_WIN}；token={TOKEN}）")
        bodies = self.run_cleanup(text)
        self.assertEqual(len(bodies), 1)
        body = bodies[0]
        self.assertNotIn("someone", body)
        self.assertNotIn(TOKEN, body)
        self.assertIn("資料夾信任記錄 worktree/7/demo：失敗", body)

    def test_clean_comment_is_posted_unchanged(self):
        result = {"results": [{"kind": "worktree", "status": "done", "output": "已刪除：worktree/7/demo"}],
                  "skipped": []}
        body = cleanup.render_comment(7, 12, "a" * 40, result, self.d.name)
        text = body.replace("```json", "依據：https://github.com/o/r/issues/7\n\n```json", 1)
        self.assertEqual(self.run_cleanup(text, rc=0), [text])


class RenderCommentRedactTest(unittest.TestCase):
    def test_comment_file_has_no_home_paths_or_tokens(self):
        res = {"results": [{"kind": "trust", "id": "x", "name": "/ws_x/worktree/7/demo", "status": "failed",
                            "output": f"PermissionError: {HOME_POSIX}；{HOME_WIN}；{TOKEN}"}],
               "skipped": [], "residual": []}
        body = cleanup.render_comment(7, 12, "abc", res, "/ws_x")
        self.assertNotIn("someone", body)
        self.assertNotIn(TOKEN, body)
        self.assertIn("資料夾信任記錄 worktree/7/demo：失敗", body)


if __name__ == "__main__":
    unittest.main()
