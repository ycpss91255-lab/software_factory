from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


def isolated_help(script):
    with tempfile.TemporaryDirectory() as cwd:
        return subprocess.run(
            [sys.executable, "-I", ROOT / script, "--help"],
            cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60,
        )


class IsolatedImportsTest(unittest.TestCase):
    def test_comment_lint_help_exits_successfully(self):
        result = isolated_help("gates/comment_lint.py")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_entry_points_import_in_isolation(self):
        scripts = {
            path.relative_to(ROOT).as_posix()
            for path in ROOT.rglob("*.py")
            if "tests" not in path.relative_to(ROOT).parts
            and "__main__" in path.read_text(encoding="utf-8")
        }
        self.assertIn("shared/trust.py", scripts)
        scripts.add("init/init_items.py")
        for script in sorted(scripts):
            with self.subTest(script=script):
                result = isolated_help(script)
                output = result.stdout + result.stderr
                self.assertNotRegex(output, r"ModuleNotFoundError:|ImportError:")
                if script in {"shared/trust.py", "init/init_items.py"}:
                    self.assertEqual(result.returncode, 0, output)
                if script == "shared/trust.py":
                    self.assertIn("usage:", result.stdout)
