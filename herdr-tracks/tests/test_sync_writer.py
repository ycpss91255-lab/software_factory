import json
import subprocess
import unittest
from pathlib import Path
from unittest import mock

import _paths  # noqa: F401
import decisions
import test_shared_review_data
from test_cap_decision import CapIO
from test_lead_run import GOOD_BUILD, make, ok
from test_red_by_tester_chain import CHAIN, WROTE, chain_drive, names, val


SYNC = "只併入 origin/main 並同步測試文件。"
FIRST = "i7-codex-test-writer-r3"
SECOND = "i7-claude-test-writer-r4"
BUILDER = "i7-codex-builder"
INITIAL = "i7-codex-test-writer"


class SyncWriterTest(unittest.TestCase):
    def dispatch(self, *, request=SYNC, available=True, extra="", kind="premise", replace=("", ""), earlier=None,
                 new_file=False, generator=None, branch_change=None, other_conflict=False, executable=False,
                 premise_mode=None, binary=False, io=None, initial_tail="", acceptance=""):
        io = self.io = io or CapIO()
        if request:
            io.comment(7, decisions.decision_comment("coordinator", "return", "#976", request, "2026-12-30",
                                                     acceptance=acceptance))
        else:
            io.pr_state = lambda issue: None
        drive = chain_drive([ok(dict(GOOD_BUILD, status="blocked_real", blockers=["stop"]))])
        drive.on("test-writer", ok(dict(WROTE, summary="僅同步測試文件", red_commits=[])))

        def git(*args):
            return subprocess.run(["git", "-C", runner.wt_path, *args], check=True,
                                  capture_output=True, text=True).stdout.strip()

        def dispatch_writer(argv):
            if val(argv, "--name") in (FIRST, INITIAL):
                if earlier:
                    path.write_text('VERSION = "v2"\n', encoding="utf-8")
                    git("commit", "-qam", f"test(demo): {earlier} — 前一筆（#7）\n\n原因：同步基底。")
                path.write_text(updated.replace(*replace) + extra, encoding="utf-8")
                if premise_mode is not None:
                    path.chmod(premise_mode)
                if new_file:
                    git("add", "tests/test_demo.py")
                git("commit", "-qam", f"test(demo): {kind} — 同步測試文件（#7）\n\n原因：同步基底。")
            return drive(argv)

        tmp = _paths.tmpdir()
        config = None
        if generator is not None:
            script = Path(tmp) / "sync.py"
            script.write_text(generator, encoding="utf-8")
            config = str(Path(tmp) / "project.toml")
            command = json.dumps(["python3", "-I", str(script)])
            Path(config).write_text(f"[sync]\ncommand = {command}\n", encoding="utf-8")
        self.config = config
        runner, _, _ = make(tmp, drive=dispatch_writer, io=io, resolved=CHAIN, base="main", config=config)
        runner.bind(io)
        self.worktree = runner.wt_path
        path = Path(runner.wt_path) / "tests/test_demo.py"
        path.parent.mkdir(parents=True, exist_ok=True)
        other = Path(runner.wt_path) / "module.py"
        git("init", "-q")
        if binary:
            (Path(runner.wt_path) / ".gitattributes").write_text("tests/test_demo.py -diff\n")
            git("add", ".gitattributes")
        git("config", "user.name", "tw")
        git("config", "user.email", "tw@example.invalid")
        body = "def test_demo():\n    assert 1 == 1\n"
        updated = 'VERSION = "v2"\n' + body
        if new_file:
            git("commit", "--allow-empty", "-qm", "initial")
        else:
            path.write_text('VERSION = "v1"\n' + body + initial_tail, encoding="utf-8")
            if executable:
                path.chmod(0o755)
            git("add", "tests/test_demo.py")
            git("commit", "-qm", "initial")
        io.head = git("rev-parse", "HEAD")
        if available:
            git("checkout", "-qb", "upstream")
            path.write_text(updated, encoding="utf-8")
            git("add", "tests/test_demo.py")
            if other_conflict:
                other.write_text("base\n", encoding="utf-8")
                git("add", "module.py")
            git("commit", "-qam", "update")
            git("update-ref", "refs/remotes/origin/main", git("rev-parse", "HEAD"))
            git("checkout", "-q", "--detach", io.head)
            path.parent.mkdir(exist_ok=True)
        if other_conflict:
            other.write_text("branch\n", encoding="utf-8")
            git("add", "module.py")
            git("commit", "-qm", "branch module")
            io.head = git("rev-parse", "HEAD")
        if branch_change:
            path.write_text(path.read_text(encoding="utf-8").replace(*branch_change), encoding="utf-8")
            git("commit", "-qam", "branch assertion")
            io.head = git("rev-parse", "HEAD")
        runner.resume_state(7)
        runner.verify(7)
        return names(drive)

    def test_assertion_on_second_acceptance_line_keeps_confirmation(self):
        dispatched = self.dispatch(acceptance="不變\n新增邊界斷言。")
        self.assertEqual(dispatched, [FIRST, SECOND, BUILDER])

    def test_assertion_after_blank_acceptance_line_keeps_confirmation(self):
        dispatched = self.dispatch(acceptance="不變\n\n新增邊界斷言。")
        self.assertEqual(dispatched, [FIRST, SECOND, BUILDER])

    def test_sync_decision_with_return_target_skips_confirmation(self):
        class TargetIO(CapIO):
            def issue_comment_records(self, issue):
                decision, *rest = super().issue_comment_records(issue)
                return [dict(decision, body=decision["body"] + f"退回對象：PR #12 @ {self.head}\n"), *rest]

        self.assertEqual(self.dispatch(io=TargetIO()), [FIRST, BUILDER])

    def test_sync_preserving_executable_mode_skips_confirmation(self):
        dispatched = self.dispatch(executable=True)
        for ref in ("HEAD^", "HEAD", "origin/main"):
            entry = subprocess.check_output(
                ["git", "-C", self.worktree, "ls-tree", ref, "--", "tests/test_demo.py"], text=True)
            self.assertEqual(entry.split()[0], "100755")
        self.assertEqual(dispatched, [FIRST, BUILDER])

    def test_sync_that_changes_file_mode_keeps_confirmation(self):
        for executable, premise_mode, expected in ((False, 0o755, ["100644", "100755"]),
                                                   (True, 0o644, ["100755", "100644"])):
            with self.subTest(expected=expected):
                dispatched = self.dispatch(executable=executable, premise_mode=premise_mode)
                modes = [subprocess.check_output(
                    ["git", "-C", self.worktree, "ls-tree", ref, "--", "tests/test_demo.py"], text=True).split()[0]
                    for ref in ("HEAD^", "HEAD")]
                self.assertEqual(modes, expected)
                self.assertEqual(dispatched, [FIRST, SECOND, BUILDER])

    def test_binary_regeneration_reverting_branch_assertion_keeps_confirmation(self):
        generator = ("from pathlib import Path\n"
                     "p = Path('tests/test_demo.py')\n"
                     "p.write_text(p.read_text().replace('v1', 'v3').replace('assert VERSION', 'assert 1 == 1'))\n")
        dispatched = self.dispatch(binary=True, branch_change=("assert 1 == 1", "assert VERSION"),
                                   replace=("v2", "v3"), generator=generator)
        for revision in ("HEAD^", "HEAD"):
            stat = subprocess.check_output(["git", "-C", self.worktree, "diff", "--numstat",
                                            revision + "^", revision, "--", "tests/test_demo.py"])
            self.assertEqual(stat, b"-\t-\ttests/test_demo.py\n")
        self.assertEqual(dispatched, [FIRST, SECOND, BUILDER])

    def test_regeneration_without_text_diff_on_either_side_keeps_confirmation(self):
        generator = ("from pathlib import Path\n"
                     "p = Path('tests/test_demo.py')\n"
                     "text = p.read_text().replace('v1', 'v3').replace('assert VERSION', 'assert 1 == 1')\n")
        opaque, text = b"-\t-\ttests/test_demo.py\n", b"2\t2\ttests/test_demo.py\n"
        cases = (
            ("round", dict(branch_change=("assert 1 == 1", "assert VERSION"), extra="\0",
                           generator=generator + "p.write_text(text + chr(0))\n"),
             [b"1\t1\ttests/test_demo.py\n", opaque]),
            ("branch", dict(branch_change=("assert 1 == 1\n\0", "assert VERSION\n"), initial_tail="\0",
                            generator=generator + "p.write_text(text)\n"),
             [opaque, text]),
        )
        for side, options, expected in cases:
            with self.subTest(side=side):
                dispatched = self.dispatch(replace=("v2", "v3"), **options)
                stats = [subprocess.check_output(["git", "-C", self.worktree, "diff", "--numstat",
                                                  revision + "^", revision, "--", "tests/test_demo.py"])
                         for revision in ("HEAD^", "HEAD")]
                self.assertEqual(stats, expected)
                self.assertEqual(dispatched, [FIRST, SECOND, BUILDER])

    def test_regeneration_cannot_remove_branch_assertion(self):
        assertion, own = "    assert 1 == 1\n", "    assert VERSION\n"
        change = (assertion, assertion + own)
        keeps = ("from pathlib import Path\n"
                 "p = Path('tests/test_demo.py')\n"
                 "p.write_text(p.read_text().replace('v1', 'v3'))\n")
        drops = keeps + "p.write_text(p.read_text().replace('    assert VERSION\\n', ''))\n"
        self.assertEqual(self.dispatch(branch_change=change, replace=("v2", "v3"), generator=drops),
                         [FIRST, SECOND, BUILDER])
        self.assertEqual(self.dispatch(branch_change=change, replace=("v2", "v3"), generator=keeps, extra=own),
                         [FIRST, BUILDER])

    def test_only_verified_sync_skips_confirmation(self):
        both = [FIRST, SECOND, BUILDER]
        self.assertEqual(self.dispatch(extra="    assert VERSION == 'v2'\n"), both)
        self.assertEqual(self.dispatch(available=False), both)
        self.assertEqual(self.dispatch(kind="red"), both)
        self.assertEqual(self.dispatch(request="併入 origin/main 並同步測試文件，另請新增邊界案例。"), both)
        self.assertEqual(self.dispatch(), [FIRST, BUILDER])

    def test_regenerated_content_requires_success_and_full_match(self):
        generator = (
            "from pathlib import Path\n"
            "p = Path('tests/test_demo.py')\n"
            "p.write_text(p.read_text().replace('v1', 'v3'))\n"
        )
        change = ("v2", "v3")
        both = [FIRST, SECOND, BUILDER]
        self.assertEqual(self.dispatch(replace=change), both)
        self.assertEqual(self.dispatch(replace=change, generator=generator + "raise SystemExit(1)"), both)
        self.assertEqual(self.dispatch(replace=change, generator=generator, extra="    assert False\n"), both)
        self.assertEqual(self.dispatch(replace=change, generator=generator), [FIRST, BUILDER])

    def test_regeneration_leaves_worktree_untouched(self):
        generator = (
            "from pathlib import Path\n"
            "p = Path('tests/test_demo.py')\n"
            "p.write_text(p.read_text().replace('v3', 'v4').replace('v1', 'v3'))\n"
        )
        for ending, expected in (("raise SystemExit(1)", [FIRST, SECOND, BUILDER]), ("", [FIRST, BUILDER])):
            with self.subTest(ending=ending):
                dispatched = self.dispatch(replace=("v2", "v3"), generator=generator + ending)
                status = subprocess.run(["git", "-C", self.worktree, "status", "--porcelain"], check=True,
                                        capture_output=True, text=True).stdout
                self.assertEqual(status, "")
                self.assertEqual((Path(self.worktree) / "tests/test_demo.py").read_text(encoding="utf-8"),
                                 'VERSION = "v3"\ndef test_demo():\n    assert 1 == 1\n')
                self.assertEqual(dispatched, expected)

    def test_sync_only_config_preserves_unittest_discovery(self):
        dispatched = self.dispatch(
            replace=("v2", "generated"),
            generator="from pathlib import Path\np = Path('tests/test_demo.py')\n"
                      "p.write_text(p.read_text().replace('v1', 'generated'))\n",
        )
        review = test_shared_review_data.SharedReviewTest()
        review.setUp()
        review.related_files(["tests/test_demo.py"], configured=False)
        review.s.r.config = self.config
        result = review.s.r.verify(7)
        self.assertEqual(result.get("review"), "pass", result)
        checks = json.loads(review.packet().read_text())["checks"]
        related = [c["command"] for c in checks if c["kind"] == "related"]
        self.assertIn(["python3", "-I", "-m", "unittest", "discover", "-s",
                       str(Path(review.s.r.wt_path) / "tests"), "-p", "test_demo.py"], related)
        self.assertEqual(dispatched, [FIRST, BUILDER])

    def test_added_file_requires_exact_base_content(self):
        self.assertEqual(self.dispatch(new_file=True, extra="    assert False\n"), [FIRST, SECOND, BUILDER])
        self.assertEqual(self.dispatch(new_file=True), [FIRST, BUILDER])

    def test_unlisted_sync_wording_keeps_confirmation(self):
        self.assertEqual(self.dispatch(request="僅需併入 main 及同步測試檔。"), [FIRST, SECOND, BUILDER])

    def test_each_single_word_variant_keeps_confirmation(self):
        for listed, variant in (("只", "僅"), ("只", "只需"), ("並", "與"), ("並", "及"),
                                ("文件", "檔案"), ("文件", "檔")):
            with self.subTest(variant=variant):
                self.assertEqual(self.dispatch(request=SYNC.replace(listed, variant)), [FIRST, SECOND, BUILDER])

    def test_merge_synonym_skips_only_for_sync_alone(self):
        request = "只合併 origin/main 並同步測試文件"
        self.assertEqual(self.dispatch(request=request + "，另請新增邊界案例。"), [FIRST, SECOND, BUILDER])
        self.assertEqual(self.dispatch(request=request + "。"), [FIRST, BUILDER])

    def test_sync_cannot_remove_or_revert_branch_assertions(self):
        assertion = "    assert 1 == 1\n"
        for change in (assertion + "    assert VERSION\n", "    assert VERSION\n"):
            with self.subTest(change=change):
                self.assertEqual(self.dispatch(branch_change=(assertion, change)), [FIRST, SECOND, BUILDER])

    def test_sync_that_keeps_branch_assertions_skips_confirmation(self):
        assertion, own = "    assert 1 == 1\n", "    assert VERSION\n"
        self.assertEqual(self.dispatch(branch_change=(assertion, assertion + own), extra=own), [FIRST, BUILDER])

    def test_sync_preserving_adjacent_branch_assertion_skips_confirmation(self):
        insertion = ("def test_demo():", "assert VERSION\ndef test_demo():")
        self.assertEqual(self.dispatch(branch_change=insertion, replace=insertion), [FIRST, BUILDER])

    def test_conflict_outside_the_synced_file_does_not_require_confirmation(self):
        self.assertEqual(self.dispatch(other_conflict=True, extra="    assert False\n"), [FIRST, SECOND, BUILDER])
        self.assertEqual(self.dispatch(other_conflict=True), [FIRST, BUILDER])

    def test_sync_cannot_remove_or_change_adjacent_branch_assertion(self):
        insertion = ("def test_demo():", "assert VERSION\ndef test_demo():")
        for synced in ("def test_demo():", "assert VERSION == 'v2'\ndef test_demo():"):
            with self.subTest(synced=synced):
                self.assertEqual(self.dispatch(branch_change=insertion, replace=("def test_demo():", synced)),
                                 [FIRST, SECOND, BUILDER])

    def test_regeneration_timeout_keeps_confirmation(self):
        generator = (
            "import time\n"
            "from pathlib import Path\n"
            "time.sleep(1)\n"
            "p = Path('tests/test_demo.py')\n"
            "p.write_text(p.read_text().replace('v1', 'v3'))\n"
        )
        run = subprocess.run

        def expire_early(argv, *args, **kwargs):
            if str(argv[-1]).endswith("/sync.py") and kwargs.get("timeout"):
                kwargs["timeout"] = 0.2
            return run(argv, *args, **kwargs)

        self.assertEqual(self.dispatch(replace=("v2", "v3"), generator=generator), [FIRST, BUILDER])
        with mock.patch.object(subprocess, "run", expire_early):
            self.assertEqual(self.dispatch(replace=("v2", "v3"), generator=generator), [FIRST, SECOND, BUILDER])

    def test_changed_or_removed_assertion_keeps_confirmation(self):
        both = [FIRST, SECOND, BUILDER]
        self.assertEqual(self.dispatch(replace=("assert 1 == 1", "assert 2 == 2")), both)
        self.assertEqual(self.dispatch(replace=("    assert 1 == 1\n", "")), both)

    def test_any_non_premise_commit_in_the_round_keeps_confirmation(self):
        self.assertEqual(self.dispatch(earlier="red"), [FIRST, SECOND, BUILDER])

    def test_first_round_without_return_decision_keeps_confirmation(self):
        self.assertEqual(self.dispatch(request=None), [INITIAL, "i7-claude-test-writer-r2", BUILDER])

    def skip_basis(self):
        return [record["body"] for record in self.io.records[1:]
                if "premise" in record["body"] and "origin/main" in record["body"]]

    def test_queued_sync_basis_skips_confirmation(self):
        class QueuedIO(CapIO):
            def __init__(self):
                super().__init__()
                self.pending = []

            def comment(self, issue, body):
                if "premise" in body and "origin/main" in body:
                    self.pending.append((issue, {"author": self.gh_user, "body": body}))
                    return ""
                return super().comment(issue, body)

            def _pending_comments(self, issue):
                return [record for target, record in self.pending if target == issue]

        io = QueuedIO()
        dispatched = self.dispatch(io=io)
        self.assertEqual([target for target, _ in io.pending], [7])
        self.assertEqual(self.skip_basis(), [])
        self.assertEqual(dispatched, [FIRST, BUILDER])

    def test_rejected_sync_basis_keeps_confirmation(self):
        class RejectedIO(CapIO):
            def __init__(self):
                super().__init__()
                self.rejected = []

            def comment(self, issue, body):
                if "premise" in body and "origin/main" in body:
                    self.rejected.append(issue)
                    return ""
                return super().comment(issue, body)

            def _pending_comments(self, issue):
                return [{"author": self.gh_user, "body": "結論：其他待送留言。"}]

        io = RejectedIO()
        dispatched = self.dispatch(io=io)
        self.assertEqual(io.rejected, [7])
        self.assertEqual(self.skip_basis(), [])
        self.assertEqual(dispatched, [FIRST, SECOND, BUILDER])

    def test_skipped_confirmation_records_its_basis_on_the_issue(self):
        self.dispatch(extra="    assert VERSION == 'v2'\n")
        self.assertEqual(self.skip_basis(), [])
        self.dispatch()
        self.assertEqual(len(self.skip_basis()), 1, "略過第二位時 issue 沒有依據留言")
