import contextlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import _paths  # noqa: F401

USE = os.path.join(os.path.dirname(__file__), "..", "use")


def run(script, *args):
    return subprocess.run([sys.executable, "-I", os.path.join(USE, script), *args],
                          capture_output=True, text=True, timeout=60)


class HelpTest(unittest.TestCase):
    def test_help_prints_usage_and_exits_zero(self):
        for script in ("preflight.py", "roles.py"):
            for flag in ("--help", "-h"):
                with self.subTest(script=script, flag=flag):
                    p = run(script, flag)
                    self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
                    self.assertIn("用法", p.stdout)
                    self.assertNotIn("Traceback", p.stderr)
                    self.assertNotIn("error", p.stdout)


class MissingConfigTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_preflight_missing_config_is_a_clear_error(self):
        missing = os.path.join(self.tmp, "nope.toml")
        p = run("preflight.py", missing)
        self.assertNotEqual(p.returncode, 0)
        self.assertNotIn("Traceback", p.stderr)
        self.assertIn(missing, p.stdout + p.stderr)


if __name__ == "__main__":
    unittest.main()
