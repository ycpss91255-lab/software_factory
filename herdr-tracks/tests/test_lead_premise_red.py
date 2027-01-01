import os
import unittest

import _paths
import lead_run
import round_restart
import test_lead_local_premise as premise
from test_accept_replay import DISCOVER, red_message
from test_red_by_tester_chain import names, val


class PremiseRed(unittest.TestCase):
    def import_round(self, replacement, resume):
        flow = premise.LocalPremiseTest()
        self.addCleanup(flow.doCleanups)
        push = flow.push
        dispatch = flow.dispatch
        original = "from os.path import join as combine, basename"

        def prepare():
            if len(flow.drive.tasks[premise.BUILDER]) == 1:
                path = flow.root / "tests/test_calc.py"
                path.write_text(original + "\n" + path.read_text(encoding="utf-8"), encoding="utf-8")
                flow.git("add", "tests/test_calc.py")
            push()

        def respond(argv):
            if "test-writer" in val(argv, "--name") and flow.due() and not flow.adjusted:
                flow.adjusted = True
                path = flow.root / "tests/test_calc.py"
                source = path.read_text(encoding="utf-8")
                self.assertEqual(source.count(original), 1)
                red = ("\n    def test_limit(self):\n"
                       "        self.assertEqual(calc.add(100, 1), 100)\n")
                path.write_text(source.replace(original, replacement) + red, encoding="utf-8")
                flow.git("commit", "-qam", red_message(DISCOVER, "FAIL: test_limit"))
            return dispatch(argv)

        flow.push = prepare
        flow.dispatch = respond
        result, _ = flow.by_reviewer()
        self.assertTrue(flow.adjusted)
        self.assertEqual(names(flow.drive).count(premise.BUILDER), 3 if resume else 2, result)
        self.assertEqual(lead_run.exit_code(result["status"]), 0 if resume else 2, result)
        if resume:
            self.assertNotIn("needs-coordinator", flow.io.held)
        else:
            self.assertEqual(flow.io.merge_guard(7), "測試前提尚未完成驗證")
            before = list(names(flow.drive))
            runner, _, _ = premise.make(flow.tmp, drive=flow.dispatch, io=flow.io,
                                        resolved=premise.CHAIN, patch_id_fn=lambda: flow.io.head)
            runner.sh = flow.shell
            runner.bind(flow.io)
            retry = runner.verify(7)
            self.assertEqual(retry.get("reason"), "coordinator_decision", retry)
            self.assertEqual(names(flow.drive), before)

    def test_red_extending_existing_import_resumes_builder(self):
        self.import_round("from os.path import join as combine, basename, split", True)

    def test_red_inserting_name_before_existing_imports_resumes_builder(self):
        for replacement in (
            "from os.path import split, join as combine, basename",
            "from os.path import join as combine, split, basename",
        ):
            with self.subTest(replacement=replacement):
                self.import_round(replacement, True)

    def test_red_changing_or_shadowing_existing_imports_stops(self):
        for replacement in (
            "from os.path import join as combine",
            "from os.path import split as combine, basename",
            "from os.path import join as pair, basename",
            "from posixpath import join as combine, basename",
            "from os.path import join as combine, basename, split as combine",
        ):
            with self.subTest(replacement=replacement):
                self.import_round(replacement, False)

    def test_red_import_shadowing_name_from_other_statement_stops(self):
        for name in ("calc", "unittest"):
            with self.subTest(name=name):
                self.import_round(f"from os.path import join as combine, basename, split as {name}", False)

    def mixed_round(self, adjust, resume, new_file=False, red_source=None):
        flow = premise.LocalPremiseTest()
        self.addCleanup(flow.doCleanups)
        dispatch = flow.dispatch

        def respond(argv):
            if "test-writer" in val(argv, "--name") and flow.due() and not flow.adjusted:
                flow.adjusted = True
                path = flow.root / "tests/test_calc.py"
                original = path.read_text(encoding="utf-8")
                if new_file:
                    path = path.with_name("test_limit.py")
                    original = original.split("    def test_add")[0]
                red = red_source or ("\n    def test_limit(self):\n"
                       "        self.assertEqual(calc.add(99, 1), 100)\n"
                       "        self.assertEqual(calc.add(100, 1), 100)\n")
                path.write_text(original + red, encoding="utf-8")
                flow.git("add", str(path))
                command = DISCOVER.replace("test_calc.py", path.name)
                flow.git("commit", "-qam", red_message(command, "FAIL: test_limit"))
                updated = adjust(original + red)
                self.assertNotEqual(updated, original + red)
                path.write_text(updated, encoding="utf-8")
                flow.git("commit", "-qam", premise.PREMISE)
            return dispatch(argv)

        flow.dispatch = respond
        result, _ = flow.by_reviewer()
        self.assertTrue(flow.adjusted)
        self.assertEqual(names(flow.drive).count(premise.BUILDER), 3 if resume else 2, result)
        self.assertEqual(lead_run.exit_code(result["status"]), 0 if resume else 2, result)
        return flow.io.issue_comments(7)

    def test_passing_guard_after_red_resumes_builder(self):
        guard = ("\n    def test_zero(self):\n"
                 "        self.assertEqual(calc.add(0, 3), 3)\n")
        self.mixed_round(lambda source: source + guard, True)

    def test_passing_guard_after_red_reporting_commit_sha_resumes_builder(self):
        red = ("\n    def test_limit(self):\n"
               "        import subprocess\n"
               "        sha = subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip()\n"
               "        self.assertEqual(calc.add(100, 1), 100, msg=f'commit {sha}')\n")
        guard = ("\n    def test_zero(self):\n"
                 "        self.assertEqual(calc.add(0, 3), 3)\n")
        self.mixed_round(lambda source: source + guard, True, red_source=red)

    def test_passing_guard_after_red_reporting_temp_directory_resumes_builder(self):
        red = ("\n    def test_limit(self):\n"
               "        import tempfile\n"
               "        with tempfile.TemporaryDirectory(prefix='calc-') as path:\n"
               "            self.assertEqual(calc.add(100, 1), 100, msg=f'workdir {path}')\n")
        guard = ("\n    def test_zero(self):\n"
                 "        self.assertEqual(calc.add(0, 3), 3)\n")
        self.mixed_round(lambda source: source + guard, True, red_source=red)

    def test_passing_guard_before_red_resumes_builder(self):
        flow = premise.LocalPremiseTest()
        self.addCleanup(flow.doCleanups)
        dispatch = flow.dispatch

        def respond(argv):
            if "test-writer" in val(argv, "--name") and flow.due() and not flow.adjusted:
                flow.adjusted = True
                path = flow.root / "tests/test_calc.py"
                source = path.read_text(encoding="utf-8")
                for name, args, want, message in (
                    ("test_zero", "0, 3", 3, premise.PREMISE),
                    ("test_limit", "100, 1", 100, red_message(DISCOVER, "FAIL: test_limit")),
                ):
                    source += (f"\n    def {name}(self):\n"
                               f"        self.assertEqual(calc.add({args}), {want})\n")
                    path.write_text(source, encoding="utf-8")
                    flow.git("commit", "-qam", message)
            return dispatch(argv)

        flow.dispatch = respond
        result, _ = flow.by_reviewer()
        self.assertTrue(flow.adjusted)
        self.assertEqual(names(flow.drive).count(premise.BUILDER), 3, result)
        self.assertEqual(lead_run.exit_code(result["status"]), 0, result)

    def test_passing_assertion_inserted_before_same_failure_resumes_builder(self):
        failure = "        self.assertEqual(calc.add(100, 1), 100)\n"
        passing = "        self.assertEqual(calc.add(98, 1), 99)\n"
        self.mixed_round(lambda source: source.replace(failure, passing + failure), True)

    def test_short_circuited_assertion_after_failure_stops_builder(self):
        later = "self.assertEqual(calc.add(98, 1), 99)"
        red = ("\n    def test_limit(self):\n"
               "        self.assertEqual(calc.add(100, 1), 100)\n"
               f"        {later}\n")
        self.mixed_round(lambda source: source.replace(later, "False and " + later), False,
                         red_source=red)

    def test_changed_short_circuit_operand_after_failure_stops_builder(self):
        later = "self.assertEqual(calc.add(98, 1), 99)"
        for case, original, before, after in (
            ("or", later, later, "True or " + later),
            ("constant", "True and " + later, "True and", "False and"),
            ("name", "ready = True\n        ready and " + later, "ready = True", "ready = False"),
        ):
            with self.subTest(case=case):
                red = ("\n    def test_limit(self):\n"
                       "        self.assertEqual(calc.add(100, 1), 100)\n"
                       f"        {original}\n")
                self.mixed_round(lambda source: source.replace(before, after), False, red_source=red)

    def test_suppressed_assertion_after_failure_stops_builder(self):
        later = "        self.assertEqual(calc.add(98, 1), 99)\n"
        red = ("\n    def test_limit(self):\n"
               "        import contextlib\n"
               "        self.assertEqual(calc.add(100, 1), 100)\n" + later)
        suppressed = "        with contextlib.suppress(AssertionError):\n    " + later
        self.mixed_round(lambda source: source.replace(later, suppressed), False, red_source=red)

    def test_same_failure_wrapping_later_assertion_in_subtest_resumes_builder(self):
        later = "        self.assertEqual(calc.add(98, 1), 99)\n"
        red = ("\n    def test_limit(self):\n"
               "        self.assertEqual(calc.add(100, 1), 100)\n" + later)
        wrapped = "        with self.subTest(case='low'):\n    " + later
        self.mixed_round(lambda source: source.replace(later, wrapped), True, red_source=red)

    def test_same_native_assert_failure_after_red_edit_resumes_builder(self):
        red = ("\n    def test_limit(self):\n"
               "        assert calc.add(100, 1) == 100, 'limit'\n"
               "        assert calc.add(1, 100) == 100, 'limit'\n")
        self.mixed_round(lambda source: source.replace("calc.add(100, 1)", "calc.add(50, 51)"), True,
                         red_source=red)

    def test_same_failure_keeping_short_circuit_operand_resumes_builder(self):
        red = ("\n    def test_limit(self):\n"
               "        ready = True\n"
               "        self.assertEqual(calc.add(100, 1), 100)\n"
               "        ready and self.assertEqual(calc.add(98, 1), 99)\n")
        self.mixed_round(lambda source: source.replace("calc.add(100, 1)", "calc.add(1, 100)"), True,
                         red_source=red)

    def test_same_failure_after_red_edit_resumes_builder(self):
        self.mixed_round(lambda source: source.replace("calc.add(100, 1)", "calc.add(1, 100)"), True)

    def test_different_assertion_failing_after_red_edit_stops_before_builder(self):
        reporting_sha = (
            "\n    def test_limit(self):\n"
            "        import subprocess\n"
            "        sha = subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip()\n"
            "        self.assertEqual(calc.add(99, 1), 100, msg=f'commit {sha}')\n"
            "        self.assertEqual(calc.add(100, 1), 100, msg=f'commit {sha}')\n")
        for name, red in (("plain", None), ("reporting_sha", reporting_sha)):
            with self.subTest(name=name):
                self.mixed_round(lambda source: source.replace("calc.add(99, 1)", "calc.add(98, 1)"), False,
                                 red_source=red)

    def test_other_assertion_failing_with_same_message_stops_before_builder(self):
        red = ("\n    def test_limit(self):\n"
               "        self.assertEqual(calc.add(100, 1), 100)\n"
               "        self.assertEqual(calc.add(1, 100), 100)\n")
        self.mixed_round(lambda source: source.replace("calc.add(100, 1)", "calc.add(99, 1)"), False,
                         red_source=red)

    def test_other_native_assert_failing_with_same_message_stops_before_builder(self):
        red = ("\n    def test_limit(self):\n"
               "        assert calc.add(100, 1) == 100, 'limit'\n"
               "        assert calc.add(1, 100) == 100, 'limit'\n")
        self.mixed_round(lambda source: source.replace("calc.add(100, 1)", "calc.add(99, 1)"), False,
                         red_source=red)

    def test_other_assertion_failing_after_adding_passing_assertion_stops_builder(self):
        first = "        self.assertEqual(calc.add(100, 1), 100)\n"
        second = "        self.assertEqual(calc.add(1, 100), 100)\n"
        fixed = "        self.assertEqual(calc.add(99, 1), 100)\n"
        added = "        self.assertEqual(calc.add(98, 1), 99)\n"
        for case, updated in (("before", added + fixed + second), ("after", fixed + second + added)):
            with self.subTest(case=case):
                self.mixed_round(lambda source: source.replace(first + second, updated), False,
                                 red_source="\n    def test_limit(self):\n" + first + second)

    def test_premise_in_new_file_resumes_builder(self):
        guard = ("\n    def test_zero(self):\n"
                 "        self.assertEqual(calc.add(0, 3), 3)\n")
        for name, adjust in (
            ("guard", lambda source: source + guard),
            ("edit", lambda source: source.replace("calc.add(100, 1)", "calc.add(1, 100)")),
        ):
            with self.subTest(name=name):
                self.mixed_round(adjust, True, new_file=True)

    def test_reports_reduced_assertions_in_new_red(self):
        line = "        self.assertEqual(calc.add(99, 1), 100)\n"
        comments = self.mixed_round(lambda source: source.replace(line, ""), False, new_file=True)
        body = list(comments)[-1]
        self.assertNotIn("超出測試檔範圍", body)
        self.assertRegex(body, r"斷言.{0,12}(減|少|不足)|刪除.{0,8}斷言")

    def test_reduced_helper_or_row_assertions_in_new_red_stop_before_builder(self):
        helper = ("\n    def check(self, a):\n"
                  "        self.assertEqual(calc.add(a, 1), 100)\n"
                  "\n    def test_limit(self):\n"
                  "        self.check(99)\n"
                  "        self.check(100)\n")
        rows = ("\n    def test_limit(self):\n"
                "        for a, want in ((99, 100), (100, 100)):\n"
                "            self.assertEqual(calc.add(a, 1), want)\n")
        for name, red, before, after in (
            ("helper", helper, "        self.check(99)\n", ""),
            ("rows", rows, "((99, 100), (100, 100))", "((100, 100),)"),
        ):
            with self.subTest(name=name):
                self.mixed_round(lambda source: source.replace(before, after), False, red_source=red)

    def test_fewer_loop_assertions_after_first_failure_stop_builder(self):
        rows = "(100, 101, 102):"
        for case, iterable, replacement in (
            ("range", "range(100, 103):", "range(100, 101):"),
            ("dict", "{100: 1, 101: 1, 102: 1}:", "{100: 1}:"),
            ("continue", rows, rows + "\n            if a > 100:\n                continue"),
            ("break", rows, rows + "\n            if a > 100:\n                break"),
        ):
            with self.subTest(case=case):
                red = ("\n    def test_limit(self):\n"
                       f"        for a in {iterable}\n"
                       "            self.assertEqual(calc.add(a, 1), 100)\n")
                comments = self.mixed_round(
                    lambda source: source.replace(iterable, replacement), False, red_source=red)
                body = list(comments)[-1]
                self.assertNotIn("超出測試檔範圍", body)
                self.assertRegex(body, r"迴圈|迭代|斷言.{0,12}(減|少|不足|無法)")

    def test_narrowed_iteration_source_after_first_failure_stops_builder(self):
        for case, header, before, after in (
            ("while", "a = 99\n        while (a := a + 1) < 103:", "< 103", "< 101"),
            ("named", "rows = range(100, 103)\n        for a in rows:", "range(100, 103)", "range(100, 101)"),
            ("slice", "for a in (100, 101, 102):", "102):", "102)[:1]:"),
            ("filter", "for a in [n for n in (100, 101, 102)]:", "102)]", "102) if n < 101]"),
        ):
            with self.subTest(case=case):
                red = ("\n    def test_limit(self):\n"
                       f"        {header}\n"
                       "            self.assertEqual(calc.add(a, 1), 100)\n")
                comments = self.mixed_round(
                    lambda source: source.replace(before, after), False, red_source=red)
                body = list(comments)[-1]
                self.assertNotIn("超出測試檔範圍", body)
                self.assertRegex(body, r"迴圈|迭代|斷言.{0,12}(減|少|不足|無法)")

    def test_narrowed_rows_in_another_new_test_file_stop_builder(self):
        flow = premise.LocalPremiseTest()
        self.addCleanup(flow.doCleanups)
        dispatch = flow.dispatch

        def respond(argv):
            if "test-writer" in val(argv, "--name") and flow.due() and not flow.adjusted:
                flow.adjusted = True
                path = flow.root / "tests/test_calc.py"
                rows = path.with_name("test_rows.py")
                source = ("import unittest\n\nROWS = (100, 101, 102)\n\n\n"
                          "class Rows(unittest.TestCase):\n"
                          "    def test_first(self):\n"
                          "        self.assertEqual(ROWS[0], 100)\n")
                rows.write_text(source, encoding="utf-8")
                flow.git("add", str(rows))
                flow.git("commit", "-qm", premise.PREMISE)
                red = ("\n    def test_limit(self):\n"
                       "        from test_rows import ROWS\n"
                       "        for a in ROWS:\n"
                       "            self.assertEqual(calc.add(a, 1), 100)\n")
                path.write_text(path.read_text(encoding="utf-8") + red, encoding="utf-8")
                flow.git("commit", "-qam", red_message(DISCOVER, "FAIL: test_limit"))
                rows.write_text(source.replace("(100, 101, 102)", "(100,)"), encoding="utf-8")
                flow.git("commit", "-qam", premise.PREMISE)
            return dispatch(argv)

        flow.dispatch = respond
        result, _ = flow.by_reviewer()
        self.assertTrue(flow.adjusted)
        self.assertEqual(names(flow.drive).count(premise.BUILDER), 2, result)
        self.assertEqual(lead_run.exit_code(result["status"]), 2, result)
        body = list(flow.io.issue_comments(7))[-1]
        self.assertNotIn("超出測試檔範圍", body)
        self.assertRegex(body, r"迴圈|迭代|斷言.{0,12}(減|少|不足|無法)")

    def test_edit_keeping_rows_in_another_new_test_file_resumes_builder(self):
        flow = premise.LocalPremiseTest()
        self.addCleanup(flow.doCleanups)
        dispatch = flow.dispatch

        def respond(argv):
            if "test-writer" in val(argv, "--name") and flow.due() and not flow.adjusted:
                flow.adjusted = True
                path = flow.root / "tests/test_calc.py"
                rows = path.with_name("test_rows.py")
                source = ("import unittest\n\nROWS = (100, 101, 102)\n\n\n"
                          "class Rows(unittest.TestCase):\n"
                          "    def test_first(self):\n"
                          "        self.assertEqual(ROWS[0], 100)\n")
                rows.write_text(source, encoding="utf-8")
                flow.git("add", str(rows))
                flow.git("commit", "-qm", premise.PREMISE)
                red = ("\n    def test_limit(self):\n"
                       "        from test_rows import ROWS\n"
                       "        for a in ROWS:\n"
                       "            self.assertEqual(calc.add(a, 1), 100)\n")
                path.write_text(path.read_text(encoding="utf-8") + red, encoding="utf-8")
                flow.git("commit", "-qam", red_message(DISCOVER, "FAIL: test_limit"))
                rows.write_text(source.replace("(ROWS[0], 100)", "(100, ROWS[0])"), encoding="utf-8")
                flow.git("commit", "-qam", premise.PREMISE)
            return dispatch(argv)

        flow.dispatch = respond
        result, _ = flow.by_reviewer()
        self.assertTrue(flow.adjusted)
        self.assertEqual(names(flow.drive).count(premise.BUILDER), 3, result)
        self.assertEqual(lead_run.exit_code(result["status"]), 0, result)

    def test_same_failure_after_edit_keeping_loop_assertions_resumes_builder(self):
        body = ("calc.add(a, 1)", "calc.add(1, a)")
        for case, header, (before, after) in (
            ("range", "for a in range(100, 103):", body),
            ("dict", "for a in {100: 1, 101: 1, 102: 1}:", body),
            ("while", "a = 99\n        while (a := a + 1) < 103:", body),
            ("added_row", "for a in (100, 101):", ("(100, 101)", "(100, 101, 102)")),
        ):
            with self.subTest(case=case):
                red = ("\n    def test_limit(self):\n"
                       f"        {header}\n"
                       "            self.assertEqual(calc.add(a, 1), 100)\n")
                self.mixed_round(lambda source: source.replace(before, after), True, red_source=red)

    def test_stop_message_states_actual_reason(self):
        line = "        self.assertEqual(calc.add(99, 1), 100)\n"
        green = r"(?<!未)通過|轉綠|(未|不再|沒有)失敗"
        for before, after, new_file, reason in (
            (line, "", False, r"斷言.{0,12}(減|少|不足)|刪除.{0,8}斷言"),
            ("calc.add(100, 1)", "calc.add(100, 0)", False, green),
            ("calc.add(100, 1)", "calc.add(100, 0)", True, green),
        ):
            with self.subTest(after=after, new_file=new_file, reason=reason):
                comments = self.mixed_round(lambda source: source.replace(before, after), False, new_file)
                body = list(comments)[-1].replace("未通過斷言、範圍與重播檢查", "")
                self.assertNotIn("超出測試檔範圍", body)
                self.assertNotIn("紅燈缺少配對綠燈", body)
                self.assertRegex(body, reason)

    def test_unsafe_premises_after_red_stop_before_builder(self):
        old = "        self.assertEqual(value, 3)\n"
        for before, after in (
            ("calc.add(100, 1)", "calc.add(100, 0)"),
            ("calc.add(100, 1)", "calc.missing(100, 1)"),
            (old, "        self.assertTrue(value)\n"),
            (old, ""),
        ):
            with self.subTest(before=before, after=after):
                self.mixed_round(lambda source: source.replace(before, after), False)

    def test_deleted_existing_test_after_red_stops_before_builder(self):
        def delete_existing(source):
            prefix, methods = source.split("    def test_add")
            return prefix + "    def test_limit" + methods.split("    def test_limit")[1]

        self.mixed_round(delete_existing, False)

    def test_failing_guard_after_red_stops_before_builder(self):
        guard = ("\n    def test_zero(self):\n"
                 "        self.assertEqual(calc.add(0, 3), 4)\n")
        self.mixed_round(lambda source: source + guard, False)

    def test_only_new_reds_resume_builder_but_existing_test_edits_stop(self):
        for edit in (False, True):
            with self.subTest(edit=edit):
                flow = premise.LocalPremiseTest()
                self.addCleanup(flow.doCleanups)
                dispatch = flow.dispatch

                def respond(argv):
                    if "test-writer" in val(argv, "--name") and flow.due() and not flow.adjusted:
                        flow.adjusted = True
                        path = flow.root / "tests/test_calc.py"
                        source = path.read_text(encoding="utf-8")
                        if edit:
                            source = source.replace("calc.add(1, 2)", "calc.add(2, 1)")
                        for n in (1, 2):
                            name = f"test_saturate_{n}"
                            source += (f"\n    def {name}(self):\n"
                                       f"        self.assertEqual(calc.add(100, {n}), 100)\n")
                            path.write_text(source, encoding="utf-8")
                            flow.git("commit", "-qam", red_message(DISCOVER, f"FAIL: {name}"))
                    return dispatch(argv)

                flow.dispatch = respond
                result, _ = flow.by_reviewer()
                self.assertTrue(flow.adjusted)
                self.assertEqual(names(flow.drive).count(premise.BUILDER), 2 if edit else 3, result)
                self.assertEqual(lead_run.exit_code(result["status"]), 2 if edit else 0, result)
                state = round_restart.read_state(os.path.join(flow.tmp, "box"), 7)
                self.assertEqual(bool(state.get("premise_pending")), edit)
