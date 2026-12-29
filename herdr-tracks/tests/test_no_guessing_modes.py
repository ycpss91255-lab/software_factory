import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class CommentModesTest(unittest.TestCase):
    def test_both_comment_rules(self):
        lint = Path(__file__).resolve().parents[1] / "gates" / "body_lint.py"
        cases = (
            ("結論：退回", "demo.py:7", 0),
            ("退回", "demo.py:7", 1),
            ("結論：退回", "見上面", 1),
            ("退回", "見上面", 1),
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "comment.md"
            for mode in ("handoff", "review", "decision"):
                for opening, basis, expected in cases:
                    with self.subTest(mode=mode, opening=opening, basis=basis):
                        path.write_text(
                            f"{opening} https://github.com/o/r/issues/708\n決定：退回 {basis}\n",
                            encoding="utf-8",
                        )
                        result = subprocess.run(
                            [sys.executable, "-I", lint, mode, path],
                            capture_output=True, text=True,
                        )
                        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
