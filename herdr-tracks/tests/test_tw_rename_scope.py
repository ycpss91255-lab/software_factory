import os
import shutil
import subprocess
import tempfile
import unittest

import _paths  # noqa: F401
import commit_tdd  # noqa: E402
from test_commit_tdd import RED  # noqa: E402


class TestWriterRenameScopeTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        home = os.path.join(d, "home")
        os.makedirs(home)
        self.env = {"PATH": os.environ.get("PATH", "/usr/bin"), "HOME": home, "GIT_CONFIG_NOSYSTEM": "1",
                    "XDG_CONFIG_HOME": os.path.join(home, ".config"),
                    "GIT_AUTHOR_NAME": "a", "GIT_AUTHOR_EMAIL": "1+a@users.noreply.github.com",
                    "GIT_COMMITTER_NAME": "a", "GIT_COMMITTER_EMAIL": "1+a@users.noreply.github.com"}
        self.wt = os.path.join(d, "repo")
        os.makedirs(os.path.join(self.wt, "src"))
        with open(os.path.join(self.wt, "src", "a.py"), "w", encoding="utf-8") as f:
            f.write("".join(f"value_{i} = {i}\n" for i in range(20)))
        self.git("init", "-q", "-b", "agent")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "init")

    def git(self, *args):
        return subprocess.run(["git", "-C", self.wt, *args], env=self.env, capture_output=True, text=True,
                              check=True).stdout

    def scope(self):
        return commit_tdd.test_writer_scope(self.wt, RED, commit_tdd._subprocess_run, self.env)

    def test_staged_rename_of_implementation_into_tests_is_refused_naming_the_source(self):
        os.makedirs(os.path.join(self.wt, "tests"))
        self.git("mv", "src/a.py", "tests/a.py")
        self.assertIn("R  src/a.py -> tests/a.py", self.git("status", "--short"))
        with self.assertRaises(commit_tdd.Refused) as cm:
            self.scope()
        self.assertIn("src/a.py", str(cm.exception))

    def test_staged_new_test_file_is_allowed(self):
        os.makedirs(os.path.join(self.wt, "tests"))
        with open(os.path.join(self.wt, "tests", "test_a.py"), "w", encoding="utf-8") as f:
            f.write("x = 1\n")
        self.git("add", "tests/test_a.py")
        self.assertIsNone(self.scope())


if __name__ == "__main__":
    unittest.main()
