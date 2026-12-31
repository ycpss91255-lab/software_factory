import json
import os
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

import _paths
import lead
import lead_run
from test_lead import FakeIO as LeadIO
from test_lead_run import GOOD_BODY, finding, make, ok
from test_red_by_tester_chain import CHAIN
from test_red_by_tester_gates import G, R, green, red, snap
from test_suite_integration import GH
from test_two_stage_review import TWO, two_stage


class SharedReviewTest(unittest.TestCase):
    def setUp(self, resolved=TWO):
        s = self.s = two_stage(resolved=resolved)
        self.head = G
        s.io.pr_binding = lambda pr: dict(repo="o/r", pr=pr, base="agent", head_sha=self.head,
                                         head_ref=s.r.branch)
        s.io.snap = dict(snap([red(), green("bld")]), head_sha=G,
                         body=GOOD_BODY.replace("無行為變更", f"| {R} | {G} |"))
        self.events = []
        self.failed = None
        self.status = "success"
        self.suites = set()
        s.io.gh = self.forge
        self.shell = s.r.sh
        s.r.sh = self.command
        s.drive.after_start = self.start

    def forge(self, *args):
        if any(f"{head}/statuses" in arg for arg in args for head in self.suites):
            return json.dumps([[dict(context="full-suite", state=self.status, creator={"login": "fin-acct"},
                                     description="test --all (exit 0) tests=1")]])
        return "[]"

    def command(self, argv, **kw):
        if "--replay" in argv:
            kind = "replay"
        elif "--changed" in argv or "unittest" in argv:
            kind = "related"
        elif any(str(a).endswith("full_suite.py") for a in argv):
            kind = "suite"
            self.suites.add(self.head)
        elif "diff" in argv and "--name-only" in argv:
            return 0, "src/a.py\ntests/test_a.py\n"
        elif "diff" in argv:
            return 0, " src_context_before\n-old_value\n+new_value\n src_context_after\n"
        else:
            return self.shell(argv, **kw)
        self.events.append(kind)
        if kind == "suite" and self.status == "pending":
            return 124, "逾時（300 秒）"
        if self.failed == kind:
            return 1, "FAILED unique_check_error"
        if kind == "replay":
            return 0, (f"目標提交：{self.head}\n紅 {R[:12]} 綠 {self.head[:12]}：通過\n"
                       "  指令：python3 -I -m unittest discover -s tests\n"
                       "  紅 退出碼 1\n    結果：FAILED (failures=1)\n    FAIL: test_new\n"
                       "  紅燈原因：符合失敗摘要\n  綠 退出碼 0\n    結果：OK\n"
                       "紅綠重跑通過（1 組）\n")
        return 0, f"{kind} OK tests=1"

    def start(self, name):
        if "review-" in name or "tester" in name:
            self.events.append(name)

    def tasks(self):
        return [items[0] for name, items in self.s.drive.tasks.items()
                if "review-" in name or "tester" in name]

    def packet(self):
        tasks = self.tasks()
        self.assertTrue(tasks)
        files = [p for p in Path(self.s.box).rglob("*") if p.is_file()
                 and all(str(p) in task for task in tasks) and self.head.encode() in p.read_bytes()]
        self.assertEqual(len(files), 1, "各角色應引用同一份含完整 head 的審查資料")
        return files[0]

    def test_replay_exit_zero_keeps_raw_log(self):
        log = "ERROR:root: sample\nFAILED (failures=1)\n"

        def replay(argv, **kw):
            if "--replay" in argv:
                return 0, log
            return self.command(argv, **kw)

        self.s.r.sh = replay
        result = self.s.r.verify(7)
        self.assertEqual(result["review"], "pass")
        packet = json.loads(self.packet().read_text())
        check, = [c for c in packet["checks"] if c["kind"] == "replay"]
        self.assertEqual(packet["head"], G)
        self.assertEqual(check["command"][check["command"].index("--head") + 1], G)
        self.assertEqual(check["exit_code"], 0)
        self.assertEqual(check["output"], log)

    def related_files(self, names, configured=True, response=(0, "remote OK tests=1")):
        config = Path(self.s.box) / "runner.toml"
        config.write_text('[test]\ncommand = ["remote-test", "--single"]\n' if configured else "")
        self.s.r.config = str(config)
        for name in names:
            path = Path(self.s.r.wt_path) / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        calls = []

        def run(argv, **kw):
            if "diff" in argv and "--name-only" in argv:
                return 0, "\0".join(names) + "\0"
            if argv[0] == "remote-test":
                calls.append(list(argv))
                return response
            return self.command(argv, **kw)

        self.s.r.sh = run
        return calls

    def test_related_exit_code_decides_dispatch(self):
        for code in (0, 1, 2, 5, 125, 255, -9):
            with self.subTest(code=code):
                self.setUp()
                output = "tests=0 ERROR:root:x FAILED\nRan 1 test\nOK" if code == 0 else "1 passed"
                target = "tests/test_a.py"
                names = [target, "tests/test_b.py"] if code == 5 else [target]
                calls = self.related_files(names)
                connected = self.s.r.sh

                def run(argv, **kw):
                    result = connected(argv, **kw)
                    if argv[0] == "remote-test" and argv[-1] == target:
                        return code, output
                    return result

                self.s.r.sh = run
                result = self.verify_with_restarts()
                attempts = 2 if code in (125, 255, -9) else 1
                self.assertEqual(sum(c[-1] == target for c in calls), attempts)
                if code in (0, 5):
                    self.assertEqual(result.get("review"), "pass", result)
                    self.assertEqual(len(self.tasks()), 4)
                    checks = json.loads(self.packet().read_text())["checks"]
                    check, = [c for c in checks if c["kind"] == "related" and c["command"][-1] == target]
                    self.assertEqual((check["exit_code"], check["output"]), (code, output))
                elif code in (1, 2):
                    self.assertEqual(result.get("review"), "return")
                    self.assertIn(output, result["feedback"])
                    self.assertEqual(self.tasks(), [])
                else:
                    self.assertIsNone(result.get("review"))
                    self.assertTrue(result.get("blocker"))
                    self.assertEqual(self.tasks(), [])

    def test_resume_after_runner_timeout_only_retries_unfinished_file(self):
        first, last = "tests/test_a.py", "tests/test_b.py"
        calls = self.related_files([first, last])
        config = self.s.r.config
        connected = self.s.r.sh
        offline = True

        def run(argv, **kw):
            result = connected(argv, **kw)
            if offline and argv[0] == "remote-test" and argv[-1] == last:
                raise subprocess.TimeoutExpired(argv, 1800)
            return result

        self.s.r.sh = run
        result = self.verify_with_restarts()
        self.assertTrue(result.get("blocker"), result)
        self.assertEqual(self.tasks(), [])
        self.assertEqual([c[-1] for c in calls], [first, last, last])
        offline = False
        self.restart()
        self.s.r.config = config
        result = self.verify_with_restarts()
        self.assertEqual(result.get("review"), "pass", result)
        self.assertEqual([c[-1] for c in calls], [first, last, last, last])
        self.assertEqual(self.events.count("replay"), 1)
        checks = json.loads(self.packet().read_text())["checks"]
        self.assertCountEqual([c["command"][-1] for c in checks if c["kind"] == "related"], [first, last])

    def test_exit_zero_with_zero_case_text_still_dispatches(self):
        for output in ("Ran 0 tests in 0.000s\n\nOK", "1..0\n", "no tests ran in 0.01s"):
            with self.subTest(output=output):
                self.setUp()
                self.related_files(["tests/test_a.py"], response=(0, output))
                result = self.s.r.verify(7)
                self.assertEqual(result.get("review"), "pass", result)
                self.assertEqual(len(self.tasks()), 4)
                checks = json.loads(self.packet().read_text())["checks"]
                check, = [c for c in checks if c["kind"] == "related"]
                self.assertEqual((check["exit_code"], check["output"]), (0, output))

    def test_unlisted_exit_codes_retry_then_escalate(self):
        for code in (3, 4, 124):
            with self.subTest(code=code):
                self.setUp()
                calls = self.related_files(["tests/test_a.py"], response=(code, "1 failed"))
                result = self.verify_with_restarts()
                self.assertIsNone(result.get("review"), result)
                self.assertTrue(result.get("blocker"), result)
                self.assertEqual(len(calls), 2)
                self.assertEqual(self.tasks(), [])

    def test_exit_five_is_labelled_as_no_cases(self):
        self.related_files(["tests/test_a.py", "tests/test_b.py", "tests/test_c.py"])
        connected = self.s.r.sh
        zero = {"tests/test_a.py": 5, "tests/test_c.py": 0}

        def run(argv, **kw):
            result = connected(argv, **kw)
            return (zero[argv[-1]], "Ran 0 tests in 0.000s") if argv[-1] in zero else result

        self.s.r.sh = run
        result = self.s.r.verify(7)
        self.assertEqual(result.get("review"), "pass", result)
        checks = json.loads(self.packet().read_text())["checks"]
        related = {c["command"][-1]: json.dumps(c, ensure_ascii=False) for c in checks if c["kind"] == "related"}
        label = r"零案例|(沒有|未)執行(任何)?(測試)?案例"
        self.assertRegex(related["tests/test_a.py"], label)
        self.assertNotRegex(related["tests/test_b.py"], label)
        self.assertNotRegex(related["tests/test_c.py"], label)

    def test_invalid_module_without_runner_skips_unittest(self):
        name = "tests/test_a-b.py"
        self.related_files([name], configured=False)
        result = self.s.r.verify(7)
        self.assertEqual(result.get("review"), "pass", result)
        self.assertNotIn("related", self.events)
        checks = json.loads(self.packet().read_text())["checks"]
        skipped = [c["output"] for c in checks if c["kind"] == "unavailable" and c["path"] == name]
        self.assertEqual(len(skipped), 1)
        self.assertIn("未執行", skipped[0])
        self.assertTrue(skipped[0].replace("未執行", "").strip(" ：:，。"))

    def test_configured_runner_accepts_invalid_module_name(self):
        name = "tests/test_a-b.py"
        calls = self.related_files([name])
        result = self.s.r.verify(7)
        self.assertEqual(result.get("review"), "pass", result)
        self.assertEqual(len(self.tasks()), 4)
        self.assertEqual(calls, [["remote-test", "--single", name]])
        checks = json.loads(self.packet().read_text())["checks"]
        self.assertEqual([c for c in checks if c["kind"] == "unavailable"], [])

    def test_directory_file_without_runner_is_reported(self):
        name = "tests/widget.spec.js"
        self.related_files([name], configured=False)
        result = self.s.r.verify(7)
        self.assertEqual(result.get("review"), "pass", result)
        checks = json.loads(self.packet().read_text())["checks"]
        skipped = [c for c in checks if c["kind"] == "unavailable" and c["path"] == name]
        self.assertEqual(len(skipped), 1)
        self.assertIn("未執行", skipped[0]["output"])
        self.assertTrue(skipped[0]["output"].replace("未執行", "").strip(" ：:，。"))

    def test_unavailable_files_follow_configured_test_paths(self):
        self.related_files(["script/test/deploy.sh", "tests/test_demo.sh"], configured=False)
        Path(self.s.r.config).write_text('[test]\nnot_tests = ["script/test/"]\n')
        result = self.s.r.verify(7)
        self.assertEqual(result.get("review"), "pass", result)
        checks = json.loads(self.packet().read_text())["checks"]
        self.assertEqual([c["path"] for c in checks if c["kind"] == "unavailable"], ["tests/test_demo.sh"])

    def test_configured_runner_replaces_local_discovery(self):
        names = ["tests/test_a.py", "tests/test_b.py"]
        calls = self.related_files(names)
        result = self.s.r.verify(7)
        self.assertNotIn("related", self.events)
        self.assertCountEqual(calls, [["remote-test", "--single", name] for name in names])
        self.assertEqual(result["review"], "pass")
        self.assertIn("remote OK", self.packet().read_text())

    def test_configured_runner_skips_json_fixture(self):
        name = "tests/data.json"
        calls = self.related_files([name, "tests/test_a.py"])
        result = self.s.r.verify(7)
        self.assertEqual(result.get("review"), "pass", result)
        self.assertEqual(len(self.tasks()), 4)
        self.assertEqual(calls, [["remote-test", "--single", "tests/test_a.py"]])
        checks = json.loads(self.packet().read_text())["checks"]
        skipped = [c["output"] for c in checks if c["kind"] == "unavailable" and c["path"] == name]
        self.assertEqual(len(skipped), 1)
        self.assertIn("未執行", skipped[0])
        self.assertTrue(skipped[0].replace("未執行", "").strip(" ：:，。"))

    def test_related_execution_scope_follows_filename(self):
        skipped = ["tests/helper.py", "tests/test_data.json"]
        executed = ["tests/test_a.py", "tests/demo_test.py"]
        for configured in (True, False):
            with self.subTest(configured=configured):
                self.setUp()
                self.related_files(skipped + executed, configured=configured)
                result = self.s.r.verify(7)
                self.assertEqual(result.get("review"), "pass", result)
                self.assertEqual(len(self.tasks()), 4)
                checks = json.loads(self.packet().read_text())["checks"]
                ran = [Path(c["command"][-1]).name for c in checks if c["kind"] == "related"]
                self.assertCountEqual(ran, [Path(name).name for name in executed])
                reasons = {c["path"]: c["output"] for c in checks if c["kind"] == "unavailable"}
                self.assertCountEqual(reasons, skipped)
                for name, reason in reasons.items():
                    self.assertIn("未執行", reason, name)
                    self.assertTrue(reason.replace("未執行", "").strip(" ：:，。"), name)
                    if configured:
                        self.assertNotIn("未設定", reason, name)

    def test_configured_runner_skips_space_in_filename(self):
        name = "tests/test_a b.py"
        calls = self.related_files([name, "tests/test_a.py"])
        result = self.s.r.verify(7)
        self.assertEqual(result.get("review"), "pass", result)
        self.assertEqual(len(self.tasks()), 4)
        self.assertEqual(calls, [["remote-test", "--single", "tests/test_a.py"]])
        checks = json.loads(self.packet().read_text())["checks"]
        skipped = [c["output"] for c in checks if c["kind"] == "unavailable" and c["path"] == name]
        self.assertEqual(len(skipped), 1)
        self.assertIn("未執行", skipped[0])
        self.assertTrue(skipped[0].replace("未執行", "").strip(" ：:，。"))

    def test_configured_runner_executes_bats(self):
        calls = self.related_files(["tests/demo.bats"], response=(0, "1..1\nok 1 sample\n"))
        result = self.s.r.verify(7)
        self.assertEqual(calls, [["remote-test", "--single", "tests/demo.bats"]])
        self.assertEqual(result["review"], "pass")
        self.assertIn("ok 1 sample", self.packet().read_text())

    def test_bats_without_runner_records_reason(self):
        self.related_files(["tests/demo.bats"], configured=False)
        result = self.s.r.verify(7)
        self.assertEqual(result["review"], "pass")
        self.assertEqual(self.events.count("suite"), 1)
        data = self.packet().read_text()
        self.assertTrue("未執行" in data, "缺少未執行標記")
        self.assertIn("tests/demo.bats", data)
        self.assertRegex(data, r"執行器|test\.command|runner")

    def test_runner_disconnect_holds_review_without_builder_return(self):
        calls = self.related_files(["tests/test_a.py"], response=(255, "Connection reset by peer"))
        try:
            result = self.s.r.verify(7)
        except lead_run.Waiting:
            result = {}
        self.assertIsNone(result.get("review"), result)
        self.assertTrue(calls)
        self.assertNotIn("related", self.events)
        self.assertEqual(self.tasks(), [])

    def test_configured_runner_test_failure_returns_to_builder(self):
        cases = {
            "tests/test_a.py": "FAIL: test_new (test_a.DemoTest.test_new)\nunique_runner_failure\n"
                               "Ran 1 test in 0.001s\n\nFAILED (failures=1)",
            "tests/demo.bats": "1..1\nnot ok 1 sample\n# unique_runner_failure",
        }
        for name, output in cases.items():
            with self.subTest(name=name):
                self.setUp()
                self.related_files([name], response=(1, output))
                result = self.s.r.verify(7)
                self.assertEqual(result.get("review"), "return")
                self.assertIn("unique_runner_failure", result["feedback"])
                self.assertEqual(self.tasks(), [])

    def verify_with_restarts(self):
        config = self.s.r.config
        for _ in range(10):
            try:
                with patch("time.sleep"):
                    return self.s.r.verify(7)
            except lead_run.Waiting as waiting:
                if waiting.reason != "running":
                    return dict(blocker=waiting.detail)
            self.restart()
            self.s.r.config = config
        self.fail("執行器中斷後續跑十次仍沒有結果")

    def test_runner_recovery_resumes_review(self):
        calls = self.related_files(["tests/test_a.py"])
        connected = self.s.r.sh

        def flaky(argv, **kw):
            result = connected(argv, **kw)
            if argv[0] == "remote-test" and len(calls) == 1:
                return 255, "Connection reset by peer"
            return result

        self.s.r.sh = flaky
        result = self.verify_with_restarts()
        self.assertEqual(len(calls), 2, "斷線後沒有重試執行器")
        self.assertEqual(result.get("review"), "pass", result)
        self.assertEqual(len(self.tasks()), 4)
        self.assertEqual(self.events.count("replay"), 1)
        self.assertIn("remote OK", self.packet().read_text())

    def test_unavailable_runner_escalates_after_retry(self):
        cases = {
            "disconnect": (255, "Connection reset by peer"),
            "not_found": (127, "remote-test: command not found"),
            "missing_program": FileNotFoundError(2, "No such file or directory", "remote-test"),
        }
        for case, response in cases.items():
            with self.subTest(case=case):
                self.setUp()
                calls = self.related_files(["tests/test_a.py"], response=response)
                connected = self.s.r.sh

                def run(argv, **kw):
                    result = connected(argv, **kw)
                    if isinstance(result, OSError):
                        raise result
                    return result

                self.s.r.sh = run
                result = self.verify_with_restarts()
                self.assertGreater(len(calls), 1, "上報前沒有重試執行器")
                self.assertIsNone(result.get("review"), result)
                self.assertTrue(result.get("blocker"), result)
                self.assertEqual(self.tasks(), [])

    def test_configured_runner_reads_pytest_file_in_worktree(self):
        self.related_files(["tests/test_a.py"])
        (Path(self.s.r.wt_path) / "tests/test_a.py").write_text("unique_worktree_content\n")
        runner = Path(self.s.tmp) / "runner.sh"
        runner.write_text('#!/bin/sh\ncat "$1" && echo "2 passed in 0.10s"\n')
        runner.chmod(0o755)
        Path(self.s.r.config).write_text(f'[test]\ncommand = ["{runner}"]\n')
        connected = self.s.r.sh

        def run(argv, **kw):
            if argv[0] == str(runner):
                proc = subprocess.run(argv, cwd=kw.get("cwd"), capture_output=True, text=True)
                return proc.returncode, proc.stdout + proc.stderr
            return connected(argv, **kw)

        self.s.r.sh = run
        result = self.s.r.verify(7)
        self.assertEqual(result.get("review"), "pass", result)
        data = self.packet().read_text()
        self.assertTrue("unique_worktree_content" in data, "執行器沒有讀到工作樹的測試檔")
        self.assertIn("2 passed in 0.10s", data)

    def test_configured_runner_zero_cases_stop_dispatch(self):
        cases = {
            "tests/test_a.py": (5, f"{'-' * 70}\nRan 0 tests in 0.000s\n\nNO TESTS RAN"),
            "tests/demo.bats": (5, "1..0\n"),
        }
        for name, response in cases.items():
            with self.subTest(name=name):
                self.setUp()
                calls = self.related_files([name], response=response)
                try:
                    result = self.s.r.verify(7)
                except lead_run.Waiting:
                    result = {}
                self.assertTrue(calls, "沒有呼叫設定的執行器")
                self.assertNotEqual(result.get("review"), "pass")
                self.assertEqual(self.tasks(), [])

    def test_configured_runner_zero_case_fixture_does_not_block(self):
        calls = self.related_files(["tests/test_fixture.py", "tests/test_a.py"])
        connected = self.s.r.sh

        def run(argv, **kw):
            result = connected(argv, **kw)
            if argv[0] == "remote-test" and argv[-1] == "tests/test_fixture.py":
                return 5, f"{'-' * 70}\nRan 0 tests in 0.000s\n\nNO TESTS RAN"
            return result

        self.s.r.sh = run
        result = self.s.r.verify(7)
        self.assertCountEqual([call[-1] for call in calls], ["tests/test_fixture.py", "tests/test_a.py"])
        self.assertEqual(result.get("review"), "pass", result)
        self.assertEqual(len(self.tasks()), 4)

    def test_shared_round_evidence(self):
        result = self.s.r.verify(7)
        self.assertEqual(result["review"], "pass", result)
        self.assertEqual(len(self.tasks()), 4)
        data = self.packet().read_text()
        for item in ("做 demo", "demo 可用", R, G, "實作新行為", "src_context_before",
                     "old_value", "new_value", "src_context_after", "紅綠重跑通過（1 組）", "related OK"):
            self.assertIn(item, data)

    def test_effective_decision_is_in_evidence(self):
        self.s.io.issue_comment_records = lambda n: [
            dict(author="adm", body="決定：保留雙向查詢 [decision:owner-0123456789]"),
            dict(author="outsider", body="決定：移除雙向查詢 [decision:owner-9876543210]")]
        result = self.s.r.verify(7)
        self.assertEqual(result["review"], "pass", result)
        data = self.packet().read_text()
        self.assertIn("保留雙向查詢", data)
        self.assertNotIn("移除雙向查詢", data)

    def verify_with_fixture(self, include_case, zero=(5, "NO TESTS RAN")):
        def changed(argv, **kw):
            rc, out = self.command(argv, **kw)
            if "diff" in argv and "--name-only" in argv:
                return 0, "tests/test_fixture.py\0" + ("tests/test_a.py\0" if include_case else "")
            if "unittest" in argv and "test_fixture.py" in argv:
                return zero[0], f"{'-' * 70}\nRan 0 tests in 0.000s\n\n{zero[1]}"
            if "unittest" in argv:
                return 0, f"{'-' * 70}\nRan 1 test in 0.001s\n\nOK"
            return rc, out

        self.s.r.sh = changed
        return self.s.r.verify(7)

    def test_zero_case_fixture_does_not_block_other_related_tests(self):
        result = self.verify_with_fixture(True)
        self.assertEqual(result["review"], "pass", result)
        self.assertEqual(len(self.tasks()), 4)
        data = self.packet().read_text()
        self.assertIn("test_fixture.py", data)
        self.assertIn("Ran 1 test", data)

    def test_only_zero_case_related_files_stop_dispatch(self):
        result = self.verify_with_fixture(False)
        self.assertEqual(self.tasks(), [])
        self.assertEqual(result["review"], "return")

    def test_zero_case_setup_error_stops_dispatch(self):
        result = self.verify_with_fixture(True, (1, "FAILED (errors=1)"))
        self.assertEqual(self.tasks(), [])
        self.assertEqual(result["review"], "return")
        self.assertIn("FAILED (errors=1)", result["feedback"])

    def test_success_text_cannot_override_failed_related_exit(self):
        def misleading(argv, **kw):
            rc, out = self.command(argv, **kw)
            if out.startswith("related OK"):
                return 1, "related OK tests=1"
            return rc, out

        self.s.r.sh = misleading
        result = self.s.r.verify(7)
        self.assertEqual(len(self.tasks()), 0, "非零退出碼不得因 OK 文字而放行")
        self.assertEqual(result["review"], "return")
        self.assertIn("related OK", result["feedback"])

    def test_missing_snapshot_head_stops_dispatch(self):
        self.s.r.snapshot = lambda pr: {k: v for k, v in self.s.io.snap.items() if k != "head_sha"}
        try:
            result = self.s.r.verify(7)
        except (lead_run.DriveFailed, lead_run.Waiting):
            result = {}
        self.assertEqual(len(self.tasks()), 0, self.events)
        self.assertNotEqual(result.get("review"), "pass")

    def verify_suite_account(self, login):
        root = Path(self.s.tmp)
        log = root / "statuses.json"
        log.write_text("[]")
        (root / "account.json").write_text(json.dumps([G, login]))
        git = f'#!/bin/sh\nif [ "$*" = "rev-parse HEAD" ]; then echo {G}; fi\n'
        for name, source in (("gh", GH), ("git", git)):
            tool = root / name
            tool.write_text(source)
            tool.chmod(0o755)
        env = dict(PATH=str(root) + os.pathsep + os.environ["PATH"], GH_TOKEN="fixture-other")
        config = root / "suite.toml"
        config.write_text('[forge]\nfull_suite_command = "echo tests=1"\n')
        env["HERDR_TRACKS_CONFIG"] = str(config)
        runs = []

        def run(argv, **kw):
            if not any(str(arg).endswith("full_suite.py") for arg in argv):
                return self.command(argv, **kw)
            self.assertIn("--account", argv)
            self.assertEqual(argv[argv.index("--account") + 1], "fin-acct")
            Path(self.s.r.wt_path).mkdir(parents=True, exist_ok=True)
            proc = subprocess.run(argv, env=env, capture_output=True, text=True)
            runs.append(proc)
            return proc.returncode, proc.stdout + proc.stderr

        self.s.r.sh = run
        self.s.io.gh = lambda *args: json.dumps([json.loads(log.read_text())]) if any(
            f"{G}/statuses" in arg for arg in args) else self.forge(*args)
        result = self.s.r.verify(7)
        self.assertEqual(len(runs), 1, result)
        return result, runs[0], json.loads(log.read_text())

    def test_final_account_publishes_suite_before_final_review(self):
        result, proc, rows = self.verify_suite_account("fin-acct")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual([row["state"] for row in rows], ["success", "pending"])
        self.assertEqual(result["review"], "pass", result)
        self.assertIn("i7-claude-review-final", self.events)

    def assert_account_rejected(self, login, reason):
        result, proc, rows = self.verify_suite_account(login)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn(reason, proc.stderr)
        self.assertEqual(rows, [])
        self.assertEqual(result["review"], "return", result)
        self.assertNotIn("i7-claude-review-final", self.events)

    def test_missing_account_token_returns_without_status(self):
        self.assert_account_rejected("", "取不到完整測試帳號的 token")

    def test_wrong_account_login_returns_without_status(self):
        self.assert_account_rejected("other", "完整測試帳號不符")

    def test_passing_green_in_full_runner_output_still_dispatches(self):
        cases = {
            "unittest": ("結果：Ran 3 tests in 0.001s；OK (skipped=1)\n    | ..s\n"
                         f"    | {'-' * 70}\n    | Ran 3 tests in 0.001s\n    | OK (skipped=1)"),
            "pytest": (f"結果：{'=' * 20} 2 passed in 0.10s {'=' * 20}\n"
                       f"    | {'=' * 20} 2 passed in 0.10s {'=' * 20}"),
            "quiet": "結果：輸出沒有 unittest／pytest 結果行\n    | 2 passed in 0.10s",
        }
        for case, green_output in cases.items():
            with self.subTest(case=case):
                self.setUp()

                def replay(argv, **kw):
                    rc, out = self.command(argv, **kw)
                    return rc, out.replace("結果：OK", green_output) if "--replay" in argv else out

                self.s.r.sh = replay
                result = self.s.r.verify(7)
                self.assertEqual(result["review"], "pass", result)
                self.assertEqual(len(self.tasks()), 4)

    def test_replay_with_withdrawn_pair_still_dispatches(self):
        def withdrawn(argv, **kw):
            rc, out = self.command(argv, **kw)
            if "--replay" in argv:
                target, rest = out.split("\n", 1)
                out = f"{target}\n紅 {'b' * 12} 綠 {self.head[:12]}：已由 premise 撤回（{'d' * 40}）\n{rest}"
            return rc, out

        self.s.r.sh = withdrawn
        result = self.s.r.verify(7)
        self.assertEqual(result["review"], "pass", result)
        self.assertEqual(len(self.tasks()), 4)
        self.assertIn("已由 premise 撤回", self.packet().read_text())

    def test_check_failure_stops_dispatch(self):
        self.failed = "replay"
        result = self.s.r.verify(7)
        self.assertEqual(len(self.tasks()), 0, self.events)
        self.assertEqual(result["review"], "return")
        self.assertIn("unique_check_error", result["feedback"])
        self.assertTrue(any(b"unique_check_error" in p.read_bytes()
                            for p in Path(self.s.box).rglob("*") if p.is_file()))

    def test_pending_suite_cannot_start_final(self):
        self.status = "pending"
        try:
            self.s.r.verify(7)
        except lead_run.Waiting:
            pass
        self.assertFalse(any("review-final" in e for e in self.events), self.events)
        self.assertEqual(self.events.count("suite"), 1)

    def interrupt_round(self):
        def interrupt(name):
            self.start(name)
            if "review-spec" in name:
                raise lead_run.Waiting("blocked", "暫停派工")
        self.s.drive.after_start = interrupt
        with self.assertRaises(lead_run.Waiting):
            self.s.r.verify(7)
        self.s.drive.after_start = self.start

    def test_resume_runs_socket_replay_and_checks_once(self):
        import socket

        def host(argv, **kw):
            rc, out = self.command(argv, **kw)
            if "--replay" in argv:
                left, right = socket.socketpair()
                with left, right:
                    left.sendall(b"socket_ok")
                    out = out.replace("FAIL: test_new", "FAIL: test_new " + right.recv(9).decode())
            return rc, out

        self.s.r.sh = host
        self.interrupt_round()
        result = self.s.r.verify(7)
        self.assertEqual(result["review"], "pass", result)
        for kind in ("replay", "related", "suite"):
            self.assertEqual(self.events.count(kind), 1, self.events)
        self.assertLess(self.events.index("replay"), self.events.index("i7-codex-review-spec"))
        self.assertLess(self.events.index("suite"), self.events.index("i7-claude-review-final"))
        self.assertIn("socket_ok", self.packet().read_text())

    def test_resume_keeps_replay_with_free_form_log(self):
        def replay(argv, **kw):
            rc, out = self.command(argv, **kw)
            return rc, "ERROR:root: unique_replay_log\n" if "--replay" in argv else out

        self.s.r.sh = replay
        self.interrupt_round()
        self.restart()
        result = self.s.r.verify(7)
        self.assertEqual(result.get("review"), "pass", result)
        self.assertEqual(self.events.count("replay"), 1)
        self.assertIn("unique_replay_log", self.packet().read_text())

    def test_resume_rejects_packet_for_other_check(self):
        for change in ("head", "command", "exit"):
            with self.subTest(change=change):
                self.setUp()
                if change == "exit":
                    self.failed = "replay"
                    self.assertEqual(self.s.r.verify(7)["review"], "return")
                    self.assertEqual(self.tasks(), [])
                    self.failed = None
                else:
                    self.interrupt_round()
                    self.packet()
                started = [e for e in self.events if e.startswith("i7-")]
                self.restart()
                if change == "head":
                    self.head = "d" * 40
                    self.s.io.snap.update(head_sha=self.head, commits=[red(), green("bld", sha=self.head)],
                                          body=self.s.io.snap["body"].replace(G, self.head))
                if change == "command":
                    calls = self.related_files(["tests/test_a.py"])
                try:
                    result = self.s.r.verify(7)
                except lead_run.Waiting:
                    result = {}
                if not (calls if change == "command" else self.events.count("replay") > 1):
                    self.assertNotEqual(result.get("review"), "pass")
                    self.assertEqual([e for e in self.events if e.startswith("i7-")], started)

    def test_truncated_packet_cannot_reach_next_role(self):
        self.interrupt_round()
        packet = self.packet()
        packet.write_bytes(packet.read_bytes()[:12])
        drive = self.s.r.drive
        seen = []

        def observe(argv):
            task = Path(argv[argv.index("--task-file") + 1]).read_text()
            seen.append(task)
            valid = [p for p in packet.parent.rglob("*") if p.is_file() and str(p) in task
                     and all(x in p.read_bytes() for x in (G.encode(), b"related OK", b"new_value"))]
            self.assertTrue(valid, "資料未補齊就繼續派工")
            return drive(argv)

        self.s.r.drive = observe
        try:
            result = self.s.r.verify(7)
        except lead_run.Waiting:
            return
        if result.get("review") == "pass":
            self.assertTrue(seen)

    def test_push_during_replay_invalidates_head(self):
        updated = "d" * 40

        def push(argv, **kw):
            result = self.command(argv, **kw)
            if "--replay" in argv and self.head == G:
                self.head = updated
                self.s.io.snap["body"] = self.s.io.snap["body"].replace(G, updated)
                self.s.io.snap.update(head_sha=updated, commits=[red(), green("bld", sha=updated)])
            return result

        self.s.r.sh = push
        try:
            self.s.r.verify(7)
        except lead_run.Waiting:
            pass
        self.assertEqual(self.head, updated, "派工前未進入重播")
        if not self.tasks():
            self.s.r.verify(7)
        for task in self.tasks():
            self.assertIn(updated, task)
        self.assertIn(updated, self.packet().read_text())
        self.assertEqual(self.events.count("replay"), 2)

    def test_next_round_preserves_problem_and_incremental_diff(self):
        from test_lead_run import ok
        from test_two_stage_review import FINAL_FIXES, FINAL_PASS

        self.s.drive.on("review-final", ok(FINAL_FIXES), ok(FINAL_PASS))
        first = self.s.r.verify(7)
        self.assertEqual(first["review"], "return", first)
        self.s.r.fix(7, first["feedback"])
        self.head = "c" * 40
        self.s.io.snap.update(head_sha=self.head, commits=[red(), green("bld", sha=self.head)],
                              body=self.s.io.snap["body"].replace(G, self.head))

        def changes(argv, **kw):
            if "diff" in argv and "--name-only" not in argv and G in " ".join(argv):
                return 0, "-bad_parse\n+fixed_parse\n"
            return self.command(argv, **kw)

        self.s.r.sh = changes
        self.s.drive.tasks.clear()
        result = self.s.r.verify(7)
        self.assertEqual(result["review"], "pass", result)
        data = self.packet().read_text()
        for item in (G, self.head, "IndexError", "fixed_parse", "new_value"):
            self.assertIn(item, data)

    def test_next_round_without_final_reviewer_preserves_suite_failure(self):
        self.setUp(CHAIN)
        self.s.io.gh = lambda *args: self.forge(*args).replace("fin-acct", "acc-acct")
        self.failed, self.status = "suite", "failure"
        first = self.s.r.verify(7)
        self.assertEqual(first["review"], "return", first)
        self.assertEqual(self.tasks(), [])
        self.assertIn("unique_check_error", first["feedback"])
        self.failed, self.status = None, "success"
        self.s.r.fix(7, first["feedback"])
        self.head = "c" * 40
        self.s.io.snap.update(head_sha=self.head, commits=[red(), green("bld", sha=self.head)],
                              body=self.s.io.snap["body"].replace(G, self.head))
        result = self.s.r.verify(7)
        self.assertEqual(result["review"], "pass", result)
        self.assertEqual(len(self.tasks()), 3)
        data = self.packet().read_text()
        self.assertIn(G, data)
        self.assertIn("unique_check_error", data)

    def test_format_and_commit_checks_are_in_evidence(self):
        self.assertEqual(self.s.r.verify(7)["review"], "pass")
        gates = json.loads(self.packet().read_text())["gates"]
        for name, expected in (("no_functional_comments", "skip"), ("commit_messages", "pass")):
            self.assertEqual([g["status"] for g in gates if g["name"] == name], [expected], name)

    def test_tasks_allow_reruns_only_for_doubted_results(self):
        self.assertEqual(self.s.r.verify(7)["review"], "pass")
        self.assertEqual(len(self.tasks()), 4)
        for task in self.tasks():
            self.assertRegex(task, r"(懷疑|質疑|有疑)[^。\n]*重跑[^。\n]*(原因|理由)")
            self.assertNotIn("重跑每組紅綠", task)
            self.assertNotIn("須等待腳本結束", task)

    def restart(self):
        command = self.s.r.sh
        self.s.r, _, _ = make(self.s.tmp, drive=self.s.drive, io=self.s.io, herdr_run=self.s.fh,
                              clock=lambda: 100.0, resolved=TWO)
        self.s.r.sh = command

    def test_new_process_resumes_round_without_repeating_checks(self):
        self.interrupt_round()
        packet = self.packet()
        self.restart()
        result = self.s.r.verify(7)
        self.assertEqual(result["review"], "pass", result)
        self.assertFalse([e for e in self.events if e.endswith("-r2")], self.events)
        for kind in ("replay", "related", "suite"):
            self.assertEqual(self.events.count(kind), 1, self.events)
        self.assertEqual(self.packet(), packet)

    def test_resumed_round_summary_keeps_findings_after_early_blocker(self):
        url = "https://example.org/issues/7"

        def problem(axis, issue):
            repro = dict(command="python3 -I x.py", output="AssertionError", sha=G)
            return ok(finding(axis, [dict(file="src/a.py", issue=issue, fix="修正", severity="blocker", repro=repro)]))

        for reported in ([], [f"缺輸入檢查 {url}"]):
            with self.subTest(reported=bool(reported)):
                self.setUp()
                drive = self.s.drive
                drive.on("review-spec", problem("spec", "缺輸入檢查"))
                drive.on("review-standards", (5, dict(status="running", agent_status="working")))
                with self.assertRaises(lead_run.Waiting):
                    self.s.r.verify(7)
                block = dict(phase="review", role="reviewer", issue=7, pr=12, head_sha=G, next="", task_hash="",
                             status="blocked" if reported else "ok", decisions=[], blockers=reported)
                self.s.io.snap["comments"] = [dict(author="rev", body=(
                    f"結論：審查結果見 {url}\n\n```json\n{json.dumps(block, ensure_ascii=False)}\n```"))]
                drive.on("review-standards", problem("standards", "重複開檔"))
                self.restart()
                io = LeadIO([])
                io.verify = self.s.r.verify
                lead.run_issue(7, io, max_failures=1)
                self.assertEqual(len(io.comments), 1)
                for text in ("缺輸入檢查", "重複開檔"):
                    self.assertIn(text, io.comments[0])

    def test_final_starts_after_interrupted_suite_succeeds(self):
        self.status = "pending"
        try:
            result = self.s.r.verify(7)
        except lead_run.Waiting:
            result = {}
        self.assertNotEqual(result.get("review"), "return", "完整測試未結束不是檢查失敗")
        self.assertFalse(any("review-final" in e for e in self.events), self.events)
        self.status = "success"
        self.restart()
        result = self.s.r.verify(7)
        self.assertEqual(result["review"], "pass", result)
        self.assertEqual(sum("review-final" in e for e in self.events), 1, self.events)
        for kind in ("replay", "related"):
            self.assertEqual(self.events.count(kind), 1, self.events)

    def test_dead_suite_left_pending_is_rerun_or_escalated(self):
        self.status = "pending"
        stopped = False
        for _ in range(4):
            try:
                result = self.s.r.verify(7)
            except lead_run.Waiting as waiting:
                stopped = waiting.reason != "running"
            else:
                self.assertNotEqual(result.get("review"), "pass")
                stopped = True
            if stopped:
                break
            self.restart()
        self.assertFalse(any("review-final" in e for e in self.events), self.events)
        self.assertTrue(stopped or self.events.count("suite") > 1,
                        f"完整測試行程已不在，續跑四次仍只等待：{self.events}")

    def test_push_during_suite_cannot_start_final_on_old_head(self):
        updated = "d" * 40

        def push(argv, **kw):
            result = self.command(argv, **kw)
            if any(str(a).endswith("full_suite.py") for a in argv) and self.head == G:
                self.head = updated
                self.s.io.snap["body"] = self.s.io.snap["body"].replace(G, updated)
                self.s.io.snap.update(head_sha=updated, commits=[red(), green("bld", sha=updated)])
            return result

        self.s.r.sh = push
        for _ in range(3):
            try:
                result = self.s.r.verify(7)
                break
            except lead_run.Waiting:
                continue
        else:
            self.fail("推送後未能以新 head 完成審查")
        self.assertEqual(self.head, updated, "啟動最後把關前未執行完整測試")
        self.assertEqual(result["review"], "pass", result)
        finals = [t for name, items in self.s.drive.tasks.items() if "review-final" in name for t in items]
        self.assertEqual(len(finals), 1)
        self.assertIn(updated, finals[0])
        self.assertEqual(self.events.count("suite"), 2)

    def test_partial_packet_cannot_reach_final(self):
        for case in ("tail", "missing"):
            with self.subTest(case=case):
                self.setUp()
                damaged = []

                def damage(name):
                    self.start(name)
                    if "tester" in name:
                        packet = self.packet()
                        damaged.append((packet, packet.read_bytes()))
                        if case == "tail":
                            packet.write_bytes(damaged[0][1][:-20])
                        else:
                            packet.unlink()

                self.s.drive.after_start = damage
                drive = self.s.r.drive

                def observe(argv):
                    if "review-final" in argv[argv.index("--name") + 1]:
                        packet, original = damaged[0]
                        task = Path(argv[argv.index("--task-file") + 1]).read_text()
                        files = [p for p in packet.parent.rglob("*") if p.is_file() and str(p) in task]
                        self.assertTrue(files, "最後把關沒有可讀的審查資料")
                        for path in files:
                            self.assertNotEqual(path.read_bytes(), original[:-20])
                            for item in (G, "做 demo", "related OK", "new_value"):
                                self.assertIn(item, path.read_text())
                    return drive(argv)

                self.s.r.drive = observe
                try:
                    self.s.r.verify(7)
                except lead_run.Waiting:
                    pass
                self.assertTrue(damaged)

    def test_success_status_cannot_override_failed_suite_exit(self):
        self.failed = "suite"
        result = self.s.r.verify(7)
        self.assertEqual(self.events.count("suite"), 1, self.events)
        self.assertFalse(any("review-final" in e for e in self.events), self.events)
        self.assertEqual(result["review"], "return")
        self.assertIn("unique_check_error", result["feedback"])

    def test_failed_suite_feedback_lists_early_failure_name(self):
        self.status = "failure"

        def suite(argv, **kw):
            rc, out = self.command(argv, **kw)
            if any(str(a).endswith("full_suite.py") for a in argv):
                noise = "log line\n" * 2000
                return 1, f"FAIL: test_lost (test_a.DemoTest.test_lost)\n{noise}FAILED (failures=1)"
            return rc, out

        self.s.r.sh = suite
        result = self.s.r.verify(7)
        self.assertEqual(result["review"], "return")
        self.assertIn("test_lost", result["feedback"])
        self.assertIn("FAILED (failures=1)", result["feedback"])
        self.assertFalse(any("review-final" in e for e in self.events), self.events)

    def test_failed_suite_returns_without_final(self):
        self.failed, self.status = "suite", "failure"
        result = self.s.r.verify(7)
        self.assertFalse(any("review-final" in e for e in self.events), self.events)
        self.assertEqual(result["review"], "return")
        self.assertIn("unique_check_error", result["feedback"])
