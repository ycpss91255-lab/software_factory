"""續跑偵測只認「同一次工作」的 PR（#216）：head 分支名等於本次分支才算；--ignore-pr 明確放棄已關閉未合併的舊 PR。
全部以假 gh 測試，不連 GitHub。"""
import io as _io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

sys.path.insert(0, os.path.dirname(__file__))
import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
from init_helpers import complete_marker  # noqa: E402
import lead_io  # noqa: E402
import lead_run  # noqa: E402
from test_lead_io import FakeRun, mk  # noqa: E402
from test_lead_resume import ResumeIOForRunner, OPEN, _block, _comment  # noqa: E402
from test_lead_run import make  # noqa: E402

BRANCH = "feat/7-demo"


def pr(number, state, branch, body="Closes #7"):
    return {"number": number, "state": state, "body": body, "headRefOid": "abc1234def5678", "headRefName": branch}


def io_with(prs, branch=BRANCH, ignore=()):
    run = FakeRun()
    run.on("gh", "pr", "list", out=json.dumps(prs))
    io, _ = mk(run)
    io.branch, io.ignore_prs = branch, set(ignore)
    return io, run


class PrStateByBranchTest(unittest.TestCase):
    def test_closed_pr_on_a_different_branch_is_not_the_same_work(self):
        io, _ = io_with([pr(194, "CLOSED", "feat/7-old")])
        self.assertIsNone(io.pr_state(7))

    def test_closed_pr_on_the_same_branch_still_counts(self):
        io, _ = io_with([pr(194, "CLOSED", BRANCH)])
        self.assertEqual(io.pr_state(7)["number"], 194)

    def test_open_pr_on_the_same_branch_wins_over_an_old_closed_one(self):
        io, _ = io_with([pr(194, "CLOSED", "feat/7-old"), pr(200, "OPEN", BRANCH)])
        self.assertEqual(io.pr_state(7)["number"], 200)

    def test_open_pr_on_a_different_branch_is_not_picked_up(self):
        io, _ = io_with([pr(201, "OPEN", "feat/7-other")])
        self.assertIsNone(io.pr_state(7))

    def test_ignored_pr_does_not_block(self):
        io, _ = io_with([pr(194, "CLOSED", BRANCH)], ignore={194})
        self.assertIsNone(io.pr_state(7))

    def test_ignore_only_skips_the_named_pr(self):
        io, _ = io_with([pr(194, "CLOSED", BRANCH), pr(195, "CLOSED", BRANCH)], ignore={194})
        self.assertEqual(io.pr_state(7)["number"], 195)

    def test_query_asks_for_the_head_branch_name(self):
        io, run = io_with([])
        io.pr_state(7)
        cmd = [c for c in run.cmds() if c[:3] == ["gh", "pr", "list"]][0]
        self.assertIn("number,state,body,headRefOid,headRefName", cmd)

    def test_merge_only_considers_the_pr_on_this_branch(self):
        run = FakeRun()
        run.on("gh", "pr", "list", out=json.dumps([pr(194, "CLOSED", "feat/7-old"), pr(200, "OPEN", BRANCH)]))
        run.on("gh", "pr", "merge", out="")
        sha = "abc1234def5678" + "0" * 26   # 合併綁定完整 head SHA（#313）
        run.on("gh", "pr", "view", seq=[(0, json.dumps({"state": "OPEN", "baseRefName": "agent", "headRefOid": sha})),
                                        (0, json.dumps({"state": "MERGED", "headRefOid": sha}))])
        io, _ = mk(run)
        io.branch, io.ignore_prs = BRANCH, set()
        self.assertEqual(io.merge(7, {"repo": io.repo, "pr": 200, "base": "agent", "head_sha": sha})["pr"], 200)
        merged = [c for c in run.cmds() if c[:3] == ["gh", "pr", "merge"]][0]
        self.assertEqual(merged[3], "200")

    def test_without_a_branch_the_legacy_lookup_is_unchanged(self):
        run = FakeRun()
        run.on("gh", "pr", "list", out=json.dumps([{"number": 3, "state": "MERGED", "body": "Closes #7", "headRefOid": "a"}]))
        io, _ = mk(run)
        self.assertEqual(io.pr_state(7)["number"], 3)


class RecordIgnoreTest(unittest.TestCase):
    def setUp(self):
        self.run = FakeRun()
        self.io, _ = mk(self.run)

    def view(self, state):
        self.run.on("gh", "pr", "view", out=json.dumps({"state": state}))

    def comments(self, bodies):
        self.run.on("gh", "issue", "view", out=json.dumps(bodies))

    def posted(self):
        return [c for c in self.run.cmds() if c[:3] == ["gh", "issue", "comment"]]

    def test_closed_pr_is_recorded_with_a_machine_marker(self):
        self.view("CLOSED")
        self.comments([])
        self.io.record_ignore_pr(7, 194)
        self.assertEqual(len(self.posted()), 1)
        self.assertEqual(lead_io.IGNORE_MARKER.format(n=194), "<!-- herdr-tracks:ignore-pr:194 -->")

    def test_open_pr_cannot_be_ignored(self):
        self.view("OPEN")
        self.comments([])
        with self.assertRaises(lead_io.GhError):
            self.io.record_ignore_pr(7, 194)
        self.assertEqual(self.posted(), [])

    def test_merged_pr_cannot_be_ignored(self):
        self.view("MERGED")
        self.comments([])
        with self.assertRaises(lead_io.GhError):
            self.io.record_ignore_pr(7, 194)
        self.assertEqual(self.posted(), [])

    def test_already_recorded_is_not_posted_twice(self):
        self.view("CLOSED")
        self.comments(["放棄舊 PR\n<!-- herdr-tracks:ignore-pr:194 -->\n"])
        self.io.record_ignore_pr(7, 194)
        self.assertEqual(self.posted(), [])

    def test_ignored_prs_are_parsed_from_comments(self):
        self.assertEqual(lead_io.ignored_prs(["x", "<!-- herdr-tracks:ignore-pr:194 -->", "<!-- herdr-tracks:ignore-pr:195 -->"]),
                         {194, 195})


class RunnerWiringTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)

    def mk(self, prs=None, comments=(), **kw):
        io = ResumeIOForRunner(prs, comments)
        r, drive, cmds = make(self.d.name, io=io, **kw)
        return r, io

    def test_bind_gives_the_io_the_branch_and_the_explicit_ignores(self):
        r, io = self.mk(ignore_prs=[194])
        r.bind(io)
        self.assertEqual(io.branch, r.branch)
        self.assertEqual(io.ignore_prs, {194})

    def test_resume_reads_recorded_ignores_from_the_issue(self):
        r, io = self.mk(None, ["<!-- herdr-tracks:ignore-pr:194 -->"])
        r.bind(io)
        r.resume_state(7)
        self.assertIn(194, io.ignore_prs)

    def test_same_branch_closed_pr_tears_the_team_down_unless_ignored(self):   # #243：取代原本的 blocked 與 --ignore-pr 提示
        r, io = self.mk(dict(OPEN, state="CLOSED"))
        self.assertEqual(r.resume_state(7)["stage"], "closed")


class CliTest(unittest.TestCase):
    CFG = ('[roles]\ncoding="codex"\nsupervise="claude"\nreview="claude"\ntriage="claude"\nresearch="agy"\n'
           '[workspace]\ndefault_branch="agent"\n[forge]\nrepo="o/r"\n[forge.accounts]\nadmin="adm"\nlead="lead-acct"\nbuilder="bld"\ntest_writer="tw"\nacceptance="acc"\nfinal_reviewer="fin"\nreviewer="rev"\n')

    def test_dry_run_plan_lists_the_ignored_prs(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "c.toml")
            open(p, "w", encoding="utf-8").write(self.CFG)
            buf = _io.StringIO()
            with redirect_stdout(buf):
                complete_marker(tmp)
                rc = lead_run.main(["--config", p, "--issue", "7", "--slug", "demo", "--ws", tmp, "--cwd", tmp,
                                    "--ignore-pr", "194", "--ignore-pr", "195", "--dry-run"])
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(buf.getvalue())["ignore_prs"], [194, 195])

    def test_apply_ignores_records_each_pr(self):
        class IO:
            def __init__(self):
                self.recorded = []

            def record_ignore_pr(self, issue, n):
                self.recorded.append((issue, n))
        io = IO()
        self.assertIsNone(lead_run.apply_ignores(io, 7, [194, 195]))
        self.assertEqual(io.recorded, [(7, 194), (7, 195)])

    def test_apply_ignores_reports_a_refusal(self):
        class IO:
            def record_ignore_pr(self, issue, n):
                raise lead_io.GhError("PR #194 不是已關閉未合併")
        err = lead_run.apply_ignores(IO(), 7, [194])
        self.assertIn("#194", err)


if __name__ == "__main__":
    unittest.main()
