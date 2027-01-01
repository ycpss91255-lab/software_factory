import json
import re
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

import _paths
import lead_io
import lead_run
from test_cap_decision import CapIO
from test_lead_run import GOOD_BUILD, finding, make, ok
from test_red_by_tester_chain import CHAIN, chain_drive


OLD_HEAD = "bca98417d5e26f3a0b91c7684e2fd5a9603b18ce"
NEW_HEAD = "dcaf321097b6e4f15a8c02d3e9674b1f20d85ac7"
WORKTREE_HEAD = "5e71c0a94d8b36f2079ae1c5b4d3820f96ba7e1d"
RELATED_PASSED = r"test_related940\.py.{0,20}(結束碼 0|exit 0|通過|成功)"


class LeadStartStatusTest(unittest.TestCase):
    def prompt(self, error=None, extra="", stale=False, offline=None, changes=" M draft940.py",
               reason_code=None, worktree_head=None):
        io = CapIO()
        io.head = OLD_HEAD
        statuses = io.gh
        pr_state = io.pr_state

        def stopped():
            return any("tester" in name for name in drive.tasks)

        def read_pr(issue):
            if offline == "pr" and stopped():
                raise lead_io.GhError("offline940 無法連線")
            return pr_state(issue)

        io.pr_state = read_pr

        def gh(*args):
            if "/statuses" in str(args):
                if offline == "suite" and stopped():
                    raise lead_io.GhError("offline940 無法連線")
                if OLD_HEAD not in str(args):
                    return "[[]]"
                rows = json.loads(statuses(*args))
                for row in rows[0]:
                    row["description"] = "test --all (exit 0) tests=8421"
                return json.dumps(rows)
            return statuses(*args)

        io.gh = gh
        self.root = Path(_paths.tmpdir())
        build = dict(GOOD_BUILD, summary="相關測試通過，核對分支輸出")
        drive = chain_drive([ok(build)])
        issue = dict(file="check.py", issue="漏查分支名稱", fix="補查", severity="minor",
                     needs_decision="none")
        drive.on("review-spec", ok(finding("spec", [issue])))
        reason = "請核對 PR、分支落後與未提交檔案、相關及完整測試、各角色審查結果。" + extra
        report = dict(finding("tester"), status="stalled", blockers=[reason],
                      summary="驗收暫停", needs_decision="none")
        if reason_code:
            report.update(reason_code=reason_code, blockers=["請核對 PR 與停下原因"])
        drive.on("tester", ok(report))

        def dispatch(argv):
            response = drive(argv)
            if stale and "tester" in argv[argv.index("--name") + 1]:
                io.head = NEW_HEAD
            return response

        runner, _, _ = make(str(self.root), io=io, drive=dispatch, resolved=CHAIN,
                            patch_id_fn=lambda: io.head)
        runner.autonomous = True
        runner.bind(io)
        shell = runner.sh

        def query(argv, *args, **kwargs):
            if argv[0] == "git" and argv[-2:] == ["branch", "--show-current"] and stopped():
                return 0, "fix/940-current-worktree"
            if worktree_head and argv[0] == "git" and argv[-2:] == ["rev-parse", "HEAD"] and stopped():
                return 0, worktree_head
            if argv[0] == "git" and "rev-list" in argv and "--count" in argv:
                return 0, "37"
            if argv[0] == "git" and "status" in argv and any("tester" in k for k in drive.tasks):
                return (1, error) if error else (0, changes)
            if argv[0] == "git" and "--name-only" in argv:
                return 0, "herdr-tracks/tests/test_related940.py"
            if argv[-1] == "test_related940.py":
                return 0, "Ran 6 tests\n\nOK"
            return shell(argv, *args, **kwargs)

        runner.sh = query
        prompts = []
        run = subprocess.run

        def launch(argv, *args, **kwargs):
            if argv[:2] != ["claude", "-p"]:
                return run(argv, *args, **kwargs)
            prompts.append(argv[2])
            return subprocess.CompletedProcess(argv, 1)

        with patch("subprocess.run", launch):
            result = runner.verify(7)
        self.assertEqual(len(prompts), 1, result)
        self.assertIn("請核對 PR", prompts[0])
        self.head = io.head
        return prompts[0]

    def test_status_filters_by_stop_reason(self):
        for code, suite, findings in (
            ("approval_stuck", False, False),
            ("denied_stuck", False, False),
            ("prompt_changed", False, False),
            ("format", False, True),
            ("branch_behind", True, False),
            ("stalled", True, True),
        ):
            with self.subTest(code=code):
                prompt = self.prompt(reason_code=code)
                self.assertIn("OPEN", prompt)
                self.assertEqual(("8421" in prompt, "漏查分支名稱" in prompt),
                                 (suite, findings))

    def test_format_stop_includes_worktree_head(self):
        prompt = self.prompt(reason_code="format", worktree_head=WORKTREE_HEAD)
        self.assertIn(WORKTREE_HEAD[:7], prompt)

    def test_review_stop_includes_current_status(self):
        prompt = self.prompt()
        self.assertIn("draft940.py", prompt)
        self.assertIn("fix/940-current-worktree", prompt)
        self.assertRegex(prompt, r"落後\D{0,12}37(?!\d)")
        self.assertIn("OPEN", prompt)
        self.assertGreaterEqual(prompt.count(self.head[:8]), 2)
        self.assertRegex(prompt, r"\d{4}-\d\d-\d\d[T ]\d\d:\d\d")
        self.assertIn("相關測試通過", prompt)
        self.assertRegex(prompt, RELATED_PASSED)
        self.assertIn("漏查分支名稱", prompt)
        self.assertIn("8421", prompt)

    def test_each_source_has_time_and_its_own_commit(self):
        prompt = self.prompt(stale=True)
        self.assertGreaterEqual(len(re.findall(r"\d{4}-\d\d-\d\d[T ]\d\d:\d\d", prompt)), 4)
        self.assertIn("漏查分支名稱", prompt)
        self.assertIn(OLD_HEAD[:7], prompt)
        self.assertIn(NEW_HEAD[:7], prompt)

    def test_reports_are_marked_as_data_not_instructions(self):
        prompt = self.prompt()
        label = re.search(r"(不|非|勿)[^\n，。]{0,10}(指令|指示|命令)", prompt)
        self.assertIsNotNone(label, prompt)
        for report in ("請核對 PR", "漏查分支名稱"):
            self.assertIn(report, prompt[label.end():])

    def test_failed_status_keeps_reason_and_other_results(self):
        prompt = self.prompt(error="index940 unreadable")
        self.assertIn("讀取失敗", prompt)
        self.assertIn("index940 unreadable", prompt)
        self.assertIn("OPEN", prompt)
        self.assertIn(self.head[:8], prompt)

    def test_github_error_keeps_reason_and_other_results(self):
        for source, kept in (("pr", "8421"), ("suite", "OPEN")):
            with self.subTest(source=source):
                prompt = self.prompt(offline=source)
                self.assertIn("讀取失敗", prompt)
                self.assertRegex(prompt, "offline940|GhError")
                self.assertIn("draft940.py", prompt)
                self.assertIn(kept, prompt)

    def test_long_report_links_to_complete_data(self):
        report = "檔案明細940\n" * 20000 + "最後一項940"
        prompt = self.prompt(extra=report)
        self.assertLess(len(prompt.encode()), 131072)
        self.assertIn("摘要", prompt)
        files = [p for p in self.root.rglob("*") if p.is_file()
                 and (str(p) in prompt or str(p.relative_to(self.root)) in prompt)]
        self.assertTrue(any(report in p.read_text().replace("\\n", "\n") for p in files), prompt[:500])

    def test_long_change_list_links_to_complete_data(self):
        names = [f"part{n:05d}.py" for n in range(20000)]
        prompt = self.prompt(changes="\n".join(f"?? {name}" for name in names))
        self.assertLess(len(prompt.encode()), 131072)
        self.assertIn("摘要", prompt)
        files = [p for p in self.root.rglob("*") if p.is_file()
                 and (str(p) in prompt or str(p.relative_to(self.root)) in prompt)]
        texts = [p.read_text() for p in files]
        self.assertTrue(any(all(name in text for name in names) for text in texts), prompt[:500])

    def test_old_suite_success_is_not_current(self):
        prompt = self.prompt(stale=True)
        self.assertNotIn("8421", prompt)
        self.assertNotRegex(prompt, r"(完整測試|full-suite).*(success|exit 0)")
        self.assertRegex(prompt, r"(完整測試|full-suite).*(無|未|沒有|不符|失敗|過期)")
        self.assertNotRegex(prompt, RELATED_PASSED)
        self.assertRegex(prompt, r"相關測試.*(無|未|沒有|不符|過期|舊)")
        self.assertIn(self.head[:8], prompt)
