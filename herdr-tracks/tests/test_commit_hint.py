import contextlib
import io
import json
import shlex
import subprocess
import unittest

import _paths  # noqa: F401
import test_commit_roles as roles
import test_commit_tdd as tdd


class CommitHintTest(unittest.TestCase):
    git = tdd.RealGitTest.git
    commit = tdd.RealGitTest.commit

    def setUp(self):
        roles.ExistingTestPermissions.setUp(self)
        self.source = """import unittest

class Prices(unittest.TestCase):
    def test_old(self):
        self.assertEqual(1, 1)

    def test_total(self):
        self.assertEqual(2, 2)
"""
        self.case.write_text(self.source, encoding="utf-8")
        self.git(self.wt, "commit", "-qam", "prices")
        self.git(self.wt, "update-ref", "refs/remotes/origin/agent", "HEAD")
        roles.RoleBase.role_record(self, "test_writer", roles.TW, roles.TW_EMAIL)
        for key in tdd.IDENT.keys() - {"PATH"}:
            self.env[key] = roles.TW_EMAIL if key.endswith("EMAIL") else roles.TW

    def submit(self, expected, option):
        self.case.write_text(self.source.replace("2, 2", f"2, {expected}"), encoding="utf-8")
        self.git(self.wt, "add", "tests/test_old.py")
        message = f"""test(prices): red — 計算總價（#303）

指令：
  python3 -I -m unittest discover -s tests -p test_old.py{option}

失敗輸出摘要：
  FAIL: test_total (test_old.Prices.test_total)
  AssertionError: 2 != {expected}

為何因預期原因失敗：
  總價仍為 2，預期為 {expected}。

對應 seam：Prices
"""
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc, out = self.commit(message, "red.txt")
        self.assertEqual(rc, 0, out + err.getvalue())
        self.assertIn(f"2, {expected}", self.git(self.wt, "show", "HEAD:tests/test_old.py"))
        return out + err.getvalue()

    def test_suggest_only_changed_method_for_broad_filter(self):
        for expected, option in [(3, ""), (4, " -k Prices.test_total")]:
            output = self.submit(expected, option)
            self.assertNotIn("unittest", output)
            self.assertNotIn("-k", output)
        output = self.submit(5, " -k Prices")
        self.assertIn("python3 ", output)
        command = output[output.index("python3 "):].splitlines()[0].rstrip("`")
        argv = shlex.split(command)
        self.assertIn(argv[:argv.index("unittest") + 1],
                      [["python3", "-I", "-m", "unittest"], ["python3", "-m", "unittest"]])
        result = subprocess.run(argv, cwd=self.wt, env=self.env,
                                capture_output=True, text=True)
        report = result.stdout + result.stderr
        self.assertIn("Ran 1 test", report)
        self.assertIn("FAIL: test_total (test_old.Prices.test_total)", report)


class CommitHintScopeTest(unittest.TestCase):
    git = tdd.RealGitTest.git
    commit = tdd.RealGitTest.commit
    setUp = CommitHintTest.setUp

    def execute(self, command):
        argv = shlex.split(command)
        self.assertEqual((argv[0], "unittest" in argv), ("python3", True), command)
        result = subprocess.run(argv, cwd=self.wt, env=self.env, capture_output=True, text=True)
        return result.stdout + result.stderr

    def submit(self, source, command):
        self.case.write_text(source, encoding="utf-8")
        self.git(self.wt, "add", "tests/test_old.py")
        message = f"""test(prices): red — 計算總價（#303）

指令：
  {command}

失敗輸出摘要：
  FAIL: test_total (test_old.Prices.test_total)

為何因預期原因失敗：
  總價與預期不同。

對應 seam：Prices
"""
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc, out = self.commit(message, "red.txt")
        self.assertEqual(rc, 0, out + err.getvalue())
        self.assertEqual(json.loads(out.splitlines()[0])["status"], "committed")
        self.assertEqual(self.git(self.wt, "show", "HEAD:tests/test_old.py"), source)
        return out + err.getvalue()

    def suggested(self, output):
        self.assertIn("python3 ", output)
        return output[output.index("python3 "):].splitlines()[0].rstrip("`")

    def test_only_decorator_added(self):
        source = self.source.replace("2, 2", "2, 3")
        self.case.write_text(source, encoding="utf-8")
        self.git(self.wt, "commit", "-qam", "baseline")
        self.git(self.wt, "update-ref", "refs/remotes/origin/agent", "HEAD")
        decorated = source.replace("    def test_total", "    @unittest.skipIf(False, 'disabled')\n    def test_total")
        command = "python3 -I -m unittest discover -s tests -p test_old.py -k Prices"
        output = self.submit(decorated, command)
        self.assertIn("Ran 2 tests", self.execute(command))
        report = self.execute(self.suggested(output))
        self.assertIn("Ran 1 test", report)
        self.assertIn("FAIL: test_total (test_old.Prices.test_total)", report)

    def test_every_broad_filter_form_suggests_only_the_changed_method(self):
        discover = "python3 -I -m unittest discover -s tests -p test_old.py"
        exact = self.submit(self.source.replace("2, 2", "2, 3"), f"{discover} -kPrices.test_total")
        self.assertNotIn("unittest", exact)
        for expected, option in enumerate(("-kPrices", "-k '*Prices.test_*'",
                                           "-k Prices.test_total -k Prices.test_old"), 4):
            with self.subTest(option=option):
                output = self.submit(self.source.replace("2, 2", f"2, {expected}"), f"{discover} {option}")
                self.assertIn("Ran 2 tests", self.execute(f"{discover} {option}"))
                report = self.execute(self.suggested(output))
                self.assertIn("Ran 1 test", report)
                self.assertIn("FAIL: test_total (test_old.Prices.test_total)", report)

    def test_filter_only_matching_unchanged_method(self):
        command = "python3 -I -m unittest discover -s tests -p test_old.py -k Prices.test_old"
        output = self.submit(self.source.replace("2, 2", "2, 3"), command)
        original = self.execute(command)
        self.assertIn("Ran 1 test", original)
        self.assertIn("OK", original)
        report = self.execute(self.suggested(output))
        self.assertIn("Ran 1 test", report)
        self.assertIn("FAIL: test_total (test_old.Prices.test_total)", report)

    def test_suggestion_keeps_every_changed_method_and_drops_the_rest(self):
        command = "python3 -I -m unittest discover -s tests -p test_old.py -k Prices"
        both = self.source.replace("1, 1", "1, 5").replace("2, 2", "2, 5")
        self.assertNotIn("unittest", self.submit(both, command))
        self.assertIn("Ran 2 tests", self.execute(command))
        extra = "\n    def test_zero(self):\n        self.assertEqual(0, 0)\n"
        self.case.write_text(both + extra, encoding="utf-8")
        self.git(self.wt, "commit", "-qam", "zero")
        output = self.submit(both.replace("1, 5", "1, 6").replace("2, 5", "2, 6") + extra, command)
        self.assertIn("Ran 3 tests", self.execute(command))
        report = self.execute(self.suggested(output))
        self.assertIn("Ran 2 tests", report)
        self.assertIn("FAIL: test_old (test_old.Prices.test_old)", report)
        self.assertIn("FAIL: test_total (test_old.Prices.test_total)", report)

    def test_hint_excludes_same_module_name_in_subpackage(self):
        nested = self.case.parent / "sub"
        nested.mkdir()
        (nested / "__init__.py").write_text("", encoding="utf-8")
        (nested / self.case.name).write_text(self.source, encoding="utf-8")
        self.git(self.wt, "add", "tests/sub")
        self.git(self.wt, "commit", "-qm", "package")
        command = "python3 -I -m unittest discover -s tests -k Prices.test_total"
        output = self.submit(self.source.replace("2, 2", "2, 3"), command)
        self.assertIn("Ran 2 tests", self.execute(command))
        report = self.execute(self.suggested(output))
        self.assertIn("FAIL: test_total (test_old.Prices.test_total)", report)
        self.assertIn("Ran 1 test", report)

    def test_only_subpackage_copy_changed_suggests_that_copy(self):
        nested = self.case.parent / "sub"
        nested.mkdir()
        (nested / "__init__.py").write_text("", encoding="utf-8")
        copy = nested / self.case.name
        copy.write_text(self.source, encoding="utf-8")
        self.git(self.wt, "add", "tests/sub")
        self.git(self.wt, "commit", "-qm", "package")
        copy.write_text(self.source.replace("2, 2", "2, 3"), encoding="utf-8")
        self.git(self.wt, "add", "tests/sub/test_old.py")
        command = "python3 -I -m unittest discover -s tests -k Prices.test_total"
        message = f"""test(prices): red — 計算總價（#303）

指令：
  {command}

失敗輸出摘要：
  FAIL: test_total (sub.test_old.Prices.test_total)

為何因預期原因失敗：
  總價與預期不同。

對應 seam：Prices
"""
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc, out = self.commit(message, "red.txt")
        self.assertEqual(rc, 0, out + err.getvalue())
        self.assertIn("Ran 2 tests", self.execute(command))
        report = self.execute(self.suggested(out + err.getvalue()))
        self.assertIn("FAIL: test_total (sub.test_old.Prices.test_total)", report)
        self.assertIn("Ran 1 test", report)

    def test_class_filter_running_inherited_methods_suggests_the_changed_one(self):
        source = self.source + """
class Taxes(Prices):
    def test_tax(self):
        self.assertEqual(3, 3)
"""
        self.case.write_text(source, encoding="utf-8")
        self.git(self.wt, "commit", "-qam", "taxes")
        command = "python3 -I -m unittest discover -s tests -p test_old.py -k Taxes"
        output = self.submit(source.replace("3, 3", "3, 4"), command)
        self.assertIn("Ran 3 tests", self.execute(command))
        report = self.execute(self.suggested(output))
        self.assertIn("Ran 1 test", report)
        self.assertIn("FAIL: test_tax (test_old.Taxes.test_tax)", report)

    def test_filter_joined_to_another_short_flag_suggests_the_changed_method(self):
        command = "python3 -I -m unittest discover -s tests -p test_old.py -vk Prices"
        output = self.submit(self.source.replace("2, 2", "2, 3"), command)
        self.assertIn("Ran 2 tests", self.execute(command))
        report = self.execute(self.suggested(output))
        self.assertIn("Ran 1 test", report)
        self.assertIn("FAIL: test_total (test_old.Prices.test_total)", report)

    def test_attached_start_directory_suggests_only_the_changed_method(self):
        command = "python3 -I -m unittest discover -stests -k Prices"
        output = self.submit(self.source.replace("2, 2", "2, 3"), command)
        self.assertIn("Ran 2 tests", self.execute(command))
        report = self.execute(self.suggested(output))
        self.assertIn("Ran 1 test", report)
        self.assertIn("FAIL: test_total (test_old.Prices.test_total)", report)

    def test_same_name_in_undiscovered_directory_gives_no_hint(self):
        nested = self.case.parent / "sub"
        nested.mkdir()
        (nested / "__init__.py").write_text("", encoding="utf-8")
        (nested / "test_other.py").write_text(self.source, encoding="utf-8")
        self.git(self.wt, "add", "tests/sub")
        self.git(self.wt, "commit", "-qm", "package")
        command = "python3 -I -m unittest discover -s tests -k Prices.test_total"
        output = self.submit(self.source.replace("2, 2", "2, 3"), command)
        self.assertIn("Ran 2 tests", self.execute(command))
        self.assertIn("Ran 1 test", self.execute(self.suggested(output)))
        self.git(self.wt, "rm", "-q", "tests/sub/__init__.py")
        self.git(self.wt, "commit", "-qm", "directory")
        output = self.submit(self.source.replace("2, 2", "2, 4"), command)
        report = self.execute(command)
        self.assertIn("Ran 1 test", report)
        self.assertIn("FAIL: test_total (test_old.Prices.test_total)", report)
        self.assertNotIn("unittest", output)

    def test_filter_matching_an_unchanged_file_suggests_only_the_changed_test(self):
        self.case.with_name("test_other.py").write_text(self.source, encoding="utf-8")
        self.git(self.wt, "add", "tests/test_other.py")
        self.git(self.wt, "commit", "-qm", "other")
        command = "python3 -I -m unittest discover -s tests -k Prices.test_total"
        output = self.submit(self.source.replace("2, 2", "2, 3"), command)
        self.assertIn("Ran 2 tests", self.execute(command))
        report = self.execute(self.suggested(output))
        self.assertIn("Ran 1 test", report)
        self.assertIn("FAIL: test_total (test_old.Prices.test_total)", report)

    def check_forms(self, forms, module="test_old", exact="test_old.Prices.test_total"):
        failure = f"FAIL: test_total ({module}.Prices.test_total)"
        for index, form in enumerate(forms):
            discover = f"python3 -I -m unittest discover {form}"
            with self.subTest(form=form, scope="broad"):
                command = f"{discover} -k Prices"
                output = self.submit(self.source.replace("2, 2", f"2, {3 + 2 * index}"), command)
                self.assertIn("Ran 2 tests", self.execute(command))
                report = self.execute(self.suggested(output))
                self.assertIn("Ran 1 test", report)
                self.assertIn(failure, report)
            with self.subTest(form=form, scope="exact"):
                command = f"{discover} -k {exact}"
                output = self.submit(self.source.replace("2, 2", f"2, {4 + 2 * index}"), command)
                report = self.execute(command)
                self.assertIn("Ran 1 test", report)
                self.assertIn(failure, report)
                self.assertNotIn("unittest", output)

    def test_start_option_spellings_follow_unittest(self):
        self.check_forms(("-s=tests", "--start-directory=tests", "--start=tests", "-vstests"))

    def test_positional_pattern_and_top_follow_unittest(self):
        self.check_forms(("tests test_old.py", "tests test_old.py tests"))

    def test_pattern_option_spellings_exclude_other_files(self):
        self.case.with_name("test_other.py").write_text(self.source, encoding="utf-8")
        self.git(self.wt, "add", "tests/test_other.py")
        self.git(self.wt, "commit", "-qm", "other")
        self.check_forms(("-s tests -ptest_old.py", "-s tests -p=test_old.py", "-s tests --pattern=test_old.py",
                          "-s tests --pat test_old.py", "-s tests -vp test_old.py"), exact="Prices.test_total")

    def test_top_option_spellings_suggest_a_runnable_method(self):
        self.case.with_name("__init__.py").write_text("", encoding="utf-8")
        self.git(self.wt, "add", "tests/__init__.py")
        self.git(self.wt, "commit", "-qm", "package")
        self.check_forms(("-s tests -t.", "-s tests -t=.", "-s tests --top-level-directory=.",
                          "-s tests --top .", "-s tests -vt ."),
                         module="tests.test_old", exact="tests.test_old.Prices.test_total")

    def test_changed_mixin_method_is_named_by_the_class_that_runs_it(self):
        self.source = """import unittest

class Checks:
    def test_total(self):
        self.assertEqual(2, 2)

class Prices(Checks, unittest.TestCase):
    def test_old(self):
        self.assertEqual(1, 1)
"""
        self.case.write_text(self.source, encoding="utf-8")
        self.git(self.wt, "commit", "-qam", "mixin")
        self.check_forms(("-s tests -p test_old.py",))
