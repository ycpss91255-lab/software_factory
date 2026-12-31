import unittest

import _paths
import approvals
import policy
from test_policy_test_commands import CTX, WT

DISCOVER = "python3 -I -m unittest discover -s herdr-tracks/tests"


class LocalSuiteBypassTest(unittest.TestCase):
    def setUp(self):
        self.pol = policy.load()

    def decide(self, role, command):
        return approvals.decide(self.pol, role, dict(type="command", command=command), CTX, WT)

    def check_rejected(self, *commands):
        for role in ("builder", "test_writer"):
            for command in commands:
                with self.subTest(role=role, command=command):
                    verdict, why = self.decide(role, command)
                    self.assertEqual(verdict, "reject")
                    self.assertRegex(why, r"單一測試檔|逐檔|單檔|-p\s+")
                    self.assertIn("相關", why)

    def check_approved(self, *commands):
        for role in ("builder", "test_writer"):
            for command in commands:
                with self.subTest(role=role, command=command):
                    self.assertEqual(self.decide(role, command)[0], "approve")

    def test_runner_main_modules_require_a_test_target(self):
        runner = "python3 -I -m unittest.__main__"
        discover = f"{runner} discover -s herdr-tracks/tests"
        pytest = "python3 -I -m pytest.__main__ herdr-tracks/tests"
        self.check_rejected(runner, discover, pytest, f"bash -c '{discover}'")
        self.check_approved(
            f"{discover} -p test_a.py",
            f"{pytest}/test_a.py",
            f"bash -c '{discover} -p test_a.py'",
        )

    def test_runner_main_modules_reject_listed_bypasses(self):
        runner = "python3 -I -m unittest.__main__"
        discover = f"{runner} discover -s herdr-tracks/tests"
        self.check_rejected(
            f"{discover} -p 'test*.py'",
            f"X=1 {discover}",
            "python3 -I -m pytest.__main__",
            "python3 -I -m unit\\\ntest.__main__ discover -s herdr-tracks/tests",
        )
        self.check_approved(f"{runner} test_a", f"X=1 {discover} -p test_a.py")

    def test_any_runner_submodule_requires_a_test_target(self):
        self.check_rejected(
            "python3 -I -m unittest.other",
            "python3 -I -m unittest.other.nested discover -s herdr-tracks/tests",
            "python3 -I -m pytest.other",
            "python3 -I -m pytest.other.nested herdr-tracks/tests",
        )

    def test_split_unittest_name_still_requires_comment_removal(self):
        runner = "python3 -I -m unit\\\ntest"
        discover = f"{runner} discover -s herdr-tracks/tests"
        for role in ("builder", "test_writer"):
            for command in (f"{discover} # -p test_a.py", f"{runner} # test_a"):
                with self.subTest(role=role, command=command):
                    verdict, why = self.decide(role, command)
                    self.assertEqual(verdict, "reject")
                    self.assertRegex(why, r"(移除|拿掉|去掉|刪除).*註解")
        self.check_approved(f"{discover} -p test_a.py", f"{runner} test_a")

    def test_split_unittest_name_with_comment_is_rejected_through_wrappers(self):
        runner = "python3 -I -m unit\\\ntest"
        discover = f"{runner} discover -s herdr-tracks/tests"
        for wrapper in ("bash -c '{}'", "X=1 {}"):
            self.check_rejected(
                wrapper.format(f"{discover} # -p test_a.py"),
                wrapper.format(f"{runner} # test_a"),
            )
            self.check_approved(
                wrapper.format(f"{discover} -p test_a.py"),
                wrapper.format(f"{runner} test_a"),
            )

    def test_split_pytest_name_does_not_take_target_from_comment(self):
        for runner in ("py\\\ntest", "python3 -I -m py\\\ntest"):
            self.check_rejected(f"{runner} #test_a.py", f"bash -c '{runner} #test_a.py'")
            self.check_approved(f"{runner} test_a.py", f"bash -c '{runner} test_a.py'")

    def test_line_continuations_do_not_supply_unittest_targets(self):
        self.check_rejected(
            "python3 -I -m unittest discover \\\n-s herdr-tracks/tests",
            f"{DISCOVER} \\\n  -q",
            f"{DISCOVER} \\\n# full",
            "python3 -I -m unittest \\\n  -q",
            "python3 -I -m unittest \\\n# test_a",
        )
        self.check_approved(
            f"{DISCOVER} \\\n  -p test_a.py",
            "python3 -I -m pytest \\\n  herdr-tracks/tests/test_a.py",
        )

    def test_line_continuations_in_shell_wrapper_and_comments(self):
        self.check_rejected(
            "bash -c 'python3 -I -m unittest \\\n# test_a'",
            f"bash -c '{DISCOVER} \\\n# full'",
            f"true # note \\\n{DISCOVER}",
        )
        self.check_approved(
            f"bash -c '{DISCOVER} \\\n  -p test_a.py'",
            "bash -c 'python3 -I -m pytest \\\n  herdr-tracks/tests/test_a.py'",
        )

    def test_input_redirection_does_not_supply_test_targets(self):
        for redirect in ("< /dev/null", "</dev/null"):
            self.check_rejected(
                f"python3 -I -m unittest {redirect}",
                f"{DISCOVER} {redirect}",
            )
            self.check_approved(
                f"{DISCOVER} -p test_a.py {redirect}",
                f"python3 -I -m pytest herdr-tracks/tests/test_a.py {redirect}",
            )

    def test_redirection_forms_and_positions_do_not_supply_test_targets(self):
        unittest_run = "python3 -I -m unittest"
        pytest_run = "python3 -I -m pytest"
        target = "herdr-tracks/tests/test_a.py"
        self.check_rejected(
            f"{unittest_run} 0< /dev/null",
            f"{unittest_run} 0</dev/null",
            f"{unittest_run} 2> /dev/null",
            f"{unittest_run} < /dev/null -q",
            f"{unittest_run} discover < /dev/null -s herdr-tracks/tests",
            f"{unittest_run} <<< test_a",
            f"{DISCOVER} <<< test_a.py",
            f"{unittest_run} <> /dev/null",
            f"{unittest_run} <&-",
            f"{unittest_run} <<'EOF'\ntest_a\nEOF",
            f"bash -c '{DISCOVER} < /dev/null'",
        )
        self.check_approved(
            f"{pytest_run} 0</dev/null {target}",
            f"{pytest_run} {target} 0< /dev/null",
            f"{pytest_run} {target} 2> /dev/null",
            f"{pytest_run} < /dev/null {target}",
            f"bash -c '{pytest_run} {target} < /dev/null'",
            f"{DISCOVER} < /dev/null -p test_a.py",
            f"{DISCOVER} -p test_a.py 2> /dev/null",
        )

    def test_hash_in_parameter_expansion_preserves_following_suite(self):
        for prefix in ("echo ${X:- #}", "echo ${X:-${Y:-default} #}"):
            for separator in ("; ", " && ", "\n"):
                self.check_rejected(f"{prefix}{separator}./test-all", f"{prefix}{separator}{DISCOVER}")

    def test_hash_in_parameter_expansion_preserves_warning_rule(self):
        for role in ("builder", "test_writer"):
            with self.subTest(role=role):
                command = "pytest -W ignore tests/test_a.py"
                self.assertEqual(self.decide(role, command)[0], "reject")
                self.assertEqual(self.decide(role, "echo ${X:- #}; " + command)[0], "reject")

    def test_quoted_or_expanded_hash_preserves_rules_for_other_commands(self):
        denied = "git push --force"
        for role in ("builder", "test_writer"):
            for prefix in ("", "echo ${X:- #}; ", "echo ${X:- #} && ", r"echo $'\' #'; "):
                with self.subTest(role=role, command=prefix + denied):
                    self.assertEqual(self.decide(role, prefix + denied)[0], "reject")

    def test_hash_in_ansi_c_quotes_preserves_following_suite(self):
        prefix = r"echo $'\' #'"
        for separator in ("; ", " && ", "\n"):
            self.check_rejected(f"{prefix}{separator}./test-all", f"{prefix}{separator}{DISCOVER}")

    def test_quoting_decides_where_expansion_and_comment_start_and_end(self):
        self.check_rejected(
            'echo "${X:-"a #"}"; ./test-all',
            "echo ${X:-'}' #}; ./test-all",
            'echo ${X:-"}" #}; ./test-all',
            r"echo ${X:-\} #}; ./test-all",
            "bash -c 'echo ${X:- #}; ./test-all'",
            r"echo $'a\\'; ./test-all #'",
            r"echo $$'\'; ./test-all #'",
            r"echo \$'\'; ./test-all #'",
            "echo \"$'\"; ./test-all #'",
            "echo ok # ${X:-\n./test-all",
            "echo ok # $'\n./test-all",
        )

    def test_shell_comments_do_not_supply_unittest_targets(self):
        self.check_rejected(
            f"{DISCOVER} # full",
            f"{DISCOVER} # 跑 全部",
            f"{DISCOVER} -q # -p test_a.py",
            "python3 -I -m unittest # test_a",
            f"bash -c '{DISCOVER} # full'",
            f"{DISCOVER} -p test_a.py # full",
        )
        self.check_approved(
            f"{DISCOVER} -p '#test_a.py'",
            f'{DISCOVER} -p "#test_a.py"',
            f"{DISCOVER} -p test#a.py",
        )

    def test_shell_comment_ends_at_line_end_in_every_suite_form(self):
        self.check_rejected(
            f"{DISCOVER}\t# full",
            f"{DISCOVER} 2>&1 # -p test_a.py",
            f"X=1 {DISCOVER} # full",
            f"{DISCOVER} # note\ntrue",
            f"true # note\n{DISCOVER}",
        )

    def test_shell_comment_blocks_single_file_regardless_of_content(self):
        target = "herdr-tracks/tests/test_a.py"
        self.check_rejected(
            f"{DISCOVER} -p test_a.py # test*.py",
            f"{DISCOVER} -p test_a.py # a -p 'test*.py'",
            f"python3 -I -m pytest {target} # full",
            f"bash -c 'python3 -I -m pytest {target} # full'",
        )
        self.check_rejected(
            f"python3 -I -m pytest # {target}",
            f"python3 -I -m pytest herdr-tracks/tests # {target}",
        )

    def test_comment_rejection_requests_removal_before_retry(self):
        single = f"{DISCOVER} -p test_a.py"
        for role in ("builder", "test_writer"):
            for command in (f"# note\n{single}", f"{single} # note", f'{single} -k "a # b"'):
                with self.subTest(role=role, command=command):
                    verdict, why = self.decide(role, command)
                    self.assertEqual(verdict, "reject")
                    self.assertIn("註解", why)
                    self.assertRegex(why, "拿掉|移除|去掉|刪除|去除|不帶|不要加")

    def test_discover_case(self):
        self.check_rejected("python3 -I -m unittest DISCOVER", "python3 -I -m unittest DiScOvEr")

    def test_discover_case_with_single_file_is_approved(self):
        self.check_approved("python3 -I -m unittest DISCOVER -s herdr-tracks/tests -p test_a.py")

    def test_pytest_showlocals(self):
        self.check_approved(
            "python3 -I -m pytest -l herdr-tracks/tests/test_a.py",
            "python3 -I -m pytest --showlocals herdr-tracks/tests/test_a.py",
        )

    def test_pytest_showlocals_in_combined_flags(self):
        self.check_approved("python3 -I -m pytest -ql herdr-tracks/tests/test_a.py")

    def test_pytest_short_options_with_attached_values(self):
        for option in ("-ra", "-rA", "-kfoo", "-mfast", "-cpytest.ini", "-pno:cacheprovider", "-n2"):
            command = f"python3 -I -m pytest {option}"
            self.check_rejected(command, f"{command} herdr-tracks/tests")
            self.check_approved(f"{command} herdr-tracks/tests/test_a.py")

    def test_pytest_flags_combined_with_value_option(self):
        for option in ("-qra", "-xrA", "-qkfoo", "-qk foo", "-qr a", "-xqp no:cacheprovider"):
            command = f"python3 -I -m pytest {option}"
            self.check_rejected(command, f"{command} herdr-tracks/tests")
            self.check_approved(f"{command} herdr-tracks/tests/test_a.py")
        self.check_rejected(
            "python3 -I -m pytest -qk herdr-tracks/tests/test_a.py",
            "python3 -I -m pytest -qo addopts=herdr-tracks/tests herdr-tracks/tests/test_a.py",
        )

    def test_pytest_long_options_with_single_file(self):
        for option in ("--no-header", "--no-summary", "--cache-clear", "--color no", "--import-mode importlib"):
            command = f"python3 -I -m pytest {option}"
            self.check_rejected(command, f"{command} herdr-tracks/tests")
            self.check_approved(f"{command} herdr-tracks/tests/test_a.py")

    def test_pytest_strict_config_preserves_targets(self):
        command = "python3 -I -m pytest --strict-config"
        self.check_rejected(command, f"{command} herdr-tracks/tests")
        self.check_approved(f"{command} herdr-tracks/tests/test_a.py")

    def test_pytest_long_options_with_inline_values_preserve_targets(self):
        for option in ("--log-level=INFO", "--durations-min=1", "--verbosity=2", "--cov=src"):
            command = f"python3 -I -m pytest {option}"
            self.check_rejected(command, f"{command} herdr-tracks/tests")
            self.check_approved(f"{command} herdr-tracks/tests/test_a.py")
        self.check_rejected("python3 -I -m pytest --override-ini=addopts= herdr-tracks/tests/test_a.py")

    def test_pytest_flags_without_values_preserve_targets(self):
        target = "herdr-tracks/tests/test_a.py"
        for option in (
            "--strict", "--nf", "--new-first", "--sw", "--stepwise", "--sw-skip", "--stepwise-skip",
            "--sw-reset", "--stepwise-reset", "--full-trace", "--pdb", "--trace", "--setup-show",
            "--setup-only", "--setup-plan", "--noconftest", "--keep-duplicates", "--runxfail",
            "--collect-in-virtualenv", "--continue-on-collection-errors", "--doctest-modules",
            "--doctest-ignore-import-errors", "--doctest-continue-on-failure", "--trace-config",
            "--no-showlocals", "--xfail-tb", "--no-fold-skipped", "--force-short-summary",
            "--disable-plugin-autoload",
        ):
            command = f"python3 -I -m pytest {option}"
            self.check_rejected(command, f"{command} herdr-tracks/tests")
            self.check_approved(f"{command} {target}", f"python3 -I -m pytest {target} {option}")
        for option in ("--junit-prefix", "--log-date-format", "--log-disable", "--doctest-glob", "--report-chars"):
            self.check_rejected(f"python3 -I -m pytest {option} {target}")

    def test_pytest_long_options_with_separate_values_preserve_targets(self):
        for option in (
            "--log-level INFO", "--log-cli-level INFO", "--log-file-level INFO", "--log-file-mode w",
            "--log-date-format x", "--log-cli-date-format x", "--log-file-date-format x",
            "--log-auto-indent on", "--log-disable x", "--durations-min 1", "--verbosity 2",
            "--show-capture no", "--code-highlight no", "--max-warnings 5", "--report-chars a",
            "--lfnf all", "--last-failed-no-failures all", "--junit-prefix x", "--junitprefix x",
            "--pdbcls a:b", "--doctest-report none", "--doctest-glob x", "--assert plain",
            "--config-file pytest.ini",
        ):
            command = f"python3 -I -m pytest {option}"
            self.check_rejected(command, f"{command} herdr-tracks/tests")
            self.check_approved(f"{command} herdr-tracks/tests/test_a.py")
        self.check_rejected("python3 -I -m pytest --cov=herdr-tracks/tests/test_a.py")

    def test_pytest_arguments_file_is_rejected(self):
        self.check_rejected("python3 -I -m pytest @herdr-tracks/tests/args.py")

    def test_shell_expansion(self):
        for runner in ("unittest", "pytest"):
            for pattern in ("test_*.py", "test_?.py", "test_[ab].py", "test_{a,b}.py"):
                command = f"python3 -m {runner} {pattern}"
                self.check_rejected(f"cd herdr-tracks/tests && {command}", f"bash -c '{command}'")
        self.check_approved("python3 -m unittest test_a.py")

    def test_pytest_addopts(self):
        self.check_rejected(
            "PYTEST_ADDOPTS=herdr-tracks/tests python3 -I -m pytest herdr-tracks/tests/test_a.py",
        )

    def test_pytest_addopts_through_shell_wrapper(self):
        single = "python3 -I -m pytest herdr-tracks/tests/test_a.py"
        self.check_rejected(
            f"PYTEST_ADDOPTS=herdr-tracks/tests bash -c '{single}'",
            f"bash -c 'PYTEST_ADDOPTS=herdr-tracks/tests {single}'",
        )
        self.check_approved(f"X=1 bash -c '{single}'")

    def test_variable_expanded_inside_shell_wrapper(self):
        self.check_rejected(
            f"P='test*.py' bash -c '{DISCOVER} -p \"$P\"'",
            "T='discover -s herdr-tracks/tests' bash -c 'python3 -I -m unittest $T'",
            "T='herdr-tracks/tests herdr-tracks/tests' bash -c 'python3 -I -m pytest $T/test_a.py'",
        )
        self.check_approved(
            f"X=1 bash -c '{DISCOVER} -p test_a.py'",
            "python3 -I -m pytest 'herdr-tracks/tests/test_a.py::T::test_x[a]'",
        )

    def test_pytest_addopts_through_ini_override(self):
        self.check_rejected(
            "python3 -I -m pytest -o addopts=herdr-tracks/tests herdr-tracks/tests/test_a.py",
            "python3 -I -m pytest --override-ini=addopts=herdr-tracks/tests herdr-tracks/tests/test_a.py",
        )

    def test_unittest_option_value_is_not_a_target(self):
        self.check_rejected(
            "python3 -I -m unittest -qk test",
            "python3 -I -m unittest --durations 5",
        )
        self.check_approved("cd herdr-tracks/tests && python3 -I -m unittest test_a -k foo")

    def test_unittest_filter_without_target_is_rejected(self):
        self.check_rejected(
            "python3 -I -m unittest -k test",
            "cd herdr-tracks/tests && python3 -I -m unittest -k test",
        )

    def test_discover_pattern_override_is_rejected(self):
        self.check_rejected(
            f"{DISCOVER} -p test_a.py -qp 'test*.py'",
            f"{DISCOVER} -p test_a.py --pat 'test*.py'",
        )

    def test_discover_last_pattern_decides_in_every_form(self):
        self.check_rejected(
            "python3 -I -m unittest discover -p test_a.py herdr-tracks/tests 'test*.py'",
            f"{DISCOVER} -p test_a.py --patt='test*.py'",
            f"{DISCOVER} -p test_a.py -fqp'test*.py'",
        )
        self.check_approved(f"{DISCOVER} -p 'test*.py' -p test_a.py")

    def test_pytest_directory_with_file_argument_is_rejected(self):
        self.check_rejected(
            "python3 -I -m pytest --ignore=herdr-tracks/tests/test_a.py herdr-tracks/tests",
            "python3 -I -m pytest herdr-tracks/tests/test_a.py herdr-tracks/tests",
        )

    def test_pytest_option_value_is_not_a_target(self):
        self.check_rejected(
            "python3 -I -m pytest --ignore herdr-tracks/tests/test_a.py",
            "python3 -I -m pytest --ignore=herdr-tracks/tests/test_a.py",
            "python3 -I -m pytest --deselect herdr-tracks/tests/test_a.py herdr-tracks/tests",
        )
        self.check_approved(
            "python3 -I -m pytest herdr-tracks/tests/test_a.py -k foo",
            "python3 -I -m pytest -q --maxfail 1 herdr-tracks/tests/test_a.py",
        )

    def test_wrapped_suite_is_rejected(self):
        self.check_rejected(
            f"set -o pipefail; {DISCOVER} -q 2>&1 | tail -n 5",
            f"bash -lc '{DISCOVER}'", f"sh -c '{DISCOVER}'",
            f"X=1 bash -c '{DISCOVER}'",
            "bash ./test-all", f"bash {WT}/test-all", "bash test-all --jobs 4",
            "X=1 bash test-all", "set -o pipefail; bash test-all 2>&1 | tail -n 5",
        )

    def test_suite_in_uncovered_wrapper_gets_single_file_advice(self):
        self.check_rejected("bash -o pipefail test-all", f"timeout 600 {DISCOVER}")

    def test_wildcard_pattern_forms_are_rejected(self):
        self.check_rejected(
            f"{DISCOVER} -p test*.py", f"{DISCOVER} -ptest*.py",
            f"{DISCOVER} --pattern 'test*.py'", f"{DISCOVER} -p 'test_?*.py'",
            f"{DISCOVER} -p 'test_[a-z]*.py'",
            f"{DISCOVER} -p test_a.py -p 'test*.py'",
            "python3 -I -m unittest discover herdr-tracks/tests 'test*.py'",
        )

    def test_suite_without_filename_is_rejected(self):
        self.check_rejected(
            "python3 -I -m unittest", "python3 -I -m unittest -q",
            "python3 -I -m unittest discover",
            "python3 -I -m pytest herdr-tracks/tests", "pytest", "pytest -q",
        )

    def test_single_file_in_other_discover_forms_is_approved(self):
        self.check_approved(
            "python3 -I -m unittest discover herdr-tracks/tests test_a.py",
            f"{DISCOVER} -qp test_a.py",
            f"{DISCOVER} --pat test_a.py",
        )

    def test_single_file_and_reading_the_script_stay_approved(self):
        for role in ("builder", "test_writer"):
            for command in (
                f"{DISCOVER} -p 'test_a.py'", f"{DISCOVER} --pattern=test_a.py",
                f"{DISCOVER} --pattern test_a.py -q", f"X=1 {DISCOVER} -p test_a.py",
                f"bash -c '{DISCOVER} -p test_a.py'",
                f"set -o pipefail; {DISCOVER} -p test_a.py -q 2>&1 | tail -n 5",
                "python3 -I -m pytest herdr-tracks/tests/test_a.py",
                "cat test-all", "grep -n FAIL test-all", "git diff -- test-all",
            ):
                with self.subTest(role=role, command=command):
                    self.assertEqual(self.decide(role, command)[0], "approve")
