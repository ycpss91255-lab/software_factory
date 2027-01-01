import io
import unittest
from contextlib import redirect_stdout

import _paths  # noqa: F401
import cleanup  # noqa: E402


class CleanupWorkspaceTest(unittest.TestCase):
    def test_help_explains_workspace_path_and_relative_base(self):
        output = io.StringIO()
        with redirect_stdout(output), self.assertRaises(SystemExit) as exit_info:
            cleanup.main(["--help"])
        self.assertEqual(exit_info.exception.code, 0)
        help_text = output.getvalue()
        self.assertNotIn("--ws <name>_ws", help_text)
        for term in ("路徑", "絕對", "相對", r"cwd|目前(?:工作)?目錄|當前(?:工作)?目錄"):
            self.assertRegex(help_text, rf"(?i)--ws\s+(?:(?!--)[\s\S])*(?:{term})")
