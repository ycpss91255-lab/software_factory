import subprocess
import sys
import unittest
from pathlib import Path

import _paths
from test_lead_run import GOOD_BUILD, make, ok
from test_red_by_tester_chain import CHAIN, chain_drive, val


class WrongStashTest(unittest.TestCase):
    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.root, text=True)

    def setUp(self):
        wrong = dict(GOOD_BUILD, status="tests_wrong", pr="", needs_decision="none", blockers=["題目清單已變更"])
        self.drive = chain_drive([ok(wrong), ok(GOOD_BUILD)])
        self.runner, _, _ = make(_paths.tmpdir(), drive=self.dispatch, resolved=CHAIN)
        self.root = Path(self.runner.wt_path)
        self.root.mkdir(parents=True)
        self.git("init", "-q")
        self.git("config", "user.name", "Fixture")
        self.git("config", "user.email", "fixture@example.test")
        self.impl = self.root / "impl.py"
        self.test = self.root / "test_x.py"
        self.old = self.root / "old.py"
        self.new = self.root / "new.py"
        self.impl.write_text("questions = [1]\n")
        self.old.write_text("old = True\n")
        self.test.write_text("import unittest\nfrom impl import questions\n"
                             "class Questions(unittest.TestCase):\n"
                             "    def test_list(self): self.assertEqual(questions, [1])\n")
        self.git("add", ".")
        self.git("commit", "-qm", "base")
        self.builders = 0
        self.states = []

    def dispatch(self, argv):
        name = val(argv, "--name")
        if "builder" in name:
            self.builders += 1
            if self.builders == 1:
                self.change()
            else:
                self.restored()
        elif "test-writer" in name and self.builders:
            self.states.append(self.git("status", "--porcelain"))
            if len(self.states) == 1:
                self.rewrite()
        return self.drive(argv)

    def change(self):
        self.impl.write_text("questions = [1, 2]\n")
        self.git("add", "impl.py")
        self.new.write_text("extra = True\n")
        self.old.unlink()

    def check_list(self):
        return subprocess.run([sys.executable, "-B", "-m", "unittest", "test_x"],
                              cwd=self.root, capture_output=True, text=True)

    def rewrite(self):
        base = self.git("show", "HEAD:test_x.py")
        self.test.write_text(base.replace("[1]", "[1, 2]"))
        self.red = self.check_list()
        self.git("commit", "-qm", "red", "--", "test_x.py")

    def restored(self):
        self.assertEqual(self.git("show", ":impl.py"), "questions = [1, 2]\n")
        self.assertEqual(self.git("diff", "--cached", "--name-only"), "impl.py\n")
        self.assertEqual(self.impl.read_text(), "questions = [1, 2]\n")
        self.assertEqual(self.new.read_text(), "extra = True\n")
        self.assertFalse(self.old.exists())
        self.assertIn("[1, 2]", self.test.read_text())
        self.assertEqual(self.check_list().returncode, 0)

    def test_writers_see_head_then_builder_recovers_all_changes(self):
        self.assertEqual(self.check_list().returncode, 0)
        result = self.runner.verify(7)
        self.assertEqual(self.states, ["", ""], result)
        self.assertEqual(self.red.returncode, 1)
        self.assertIn("AssertionError", self.red.stderr)
        self.assertEqual(self.builders, 2, result)

    def test_conflicting_product_edit_stops_restore_and_reports(self):
        def rewrite():
            WrongStashTest.rewrite(self)
            self.impl.write_text("questions = [1, 3]\n")
            self.git("commit", "-qam", "concurrent change")

        self.rewrite = rewrite
        self.restored = lambda: None
        result = self.runner.verify(7)
        self.assertEqual(self.builders, 1, result)
        self.assertTrue(result.get("blocker"), result)
        self.assertTrue(self.states)
        self.assertIn("[1, 2]", self.git("show", "HEAD:test_x.py"))

    def test_unreadable_change_blocks_before_writers_without_loss(self):
        def unreadable():
            self.impl.write_text("questions = [1, 2]\n")
            self.new.write_text("extra = True\n")
            self.new.chmod(0)

        self.change = unreadable
        self.restored = lambda: None
        try:
            result = self.runner.verify(7)
        finally:
            if self.new.exists():
                self.new.chmod(0o600)
        self.assertEqual(self.states, [], result)
        self.assertEqual(self.builders, 1)
        self.assertTrue(result.get("blocker"), result)
        self.assertEqual(self.impl.read_text(), "questions = [1, 2]\n")
        self.assertEqual(self.new.read_text(), "extra = True\n")
