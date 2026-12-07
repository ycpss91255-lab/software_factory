import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import _paths  # noqa: F401
import lead_io  # noqa: E402
from test_lead_resume import OPEN, ResumeIOForRunner  # noqa: E402
from test_lead_run import make  # noqa: E402

HOME_POSIX = "/ho" + "me/someone/.claude.json.tmp"
HOME_WIN = "C:" + "\\Us" + "ers\\someone\\AppData\\x.json"
TOKEN = "gh" + "p_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"


class RecordingIO(ResumeIOForRunner):
    def __init__(self, pr=None):
        super().__init__(pr)
        self.bodies = []

    def comment(self, issue, body):
        self.bodies.append(body)
        return "https://example.test/c/1"


class CleanupCommentRedactTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)

    def run_cleanup(self, text, rc=1):
        io = RecordingIO(dict(OPEN, state="MERGED"))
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
        text = "workflow 完成後的清理結果\n- 已清理 worktree/7/demo"
        self.assertEqual(self.run_cleanup(text, rc=0), [text])


if __name__ == "__main__":
    unittest.main()
