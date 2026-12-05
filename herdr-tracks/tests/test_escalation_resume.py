"""上報後使用者已決定的接續（#296）：重跑時有新的決策留言就重新派工給 builder，沒有就沿用結果（冪等）。

結果重用判定走真實的 herdr_drive.main（同一個 box、同一套 hash 與狀態檔），herdr 本身是假的：
agent prompt 時把預先設定的結果寫進結果檔，agent wait 直接回 idle。不連 GitHub 與 herdr。"""
import io
import json
import os
import re
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import herdr_drive as hd  # noqa: E402
import lead  # noqa: E402
import lead_io  # noqa: E402
import lead_run  # noqa: E402
from fake_herdr import FakeHerdr  # noqa: E402
from test_lead_run import GOOD_BUILD, GOOD_ISSUE, RESOLVED, SNAP, finding  # noqa: E402

BLOCKED = dict(GOOD_BUILD, status="blocked_real", pr="", blockers=["政策未涵蓋 docker compose"])
ESCALATION = ("決策請求（2026-01-01）\n\n問題：builder 無法完成：政策未涵蓋 docker compose\n\n"
              "```json\n" + json.dumps({"phase": "report", "role": "supervisor", "issue": 7, "pr": None, "head_sha": "",
                                        "status": "blocked", "decisions": [], "blockers": ["builder 無法完成：政策未涵蓋 docker compose"],
                                        "next": "等待排除阻礙", "task_hash": "esc-aaaaaaaaaaaa"}, ensure_ascii=False) + "\n```\n")


def decision(text, did):
    return f"owner 決定（2026-01-02）\n\n決定：{text}\n\n[decision:{did}]\n"


class DriveHarness:
    """以真實 herdr_drive.main 執行每次派工；results[name] 是該 agent 這次會寫出的結果。"""

    def __init__(self):
        self.results = {}
        self.prompts = []

    def __call__(self, argv):
        name = argv[argv.index("--name") + 1]

        def fake_herdr(*a, **k):
            if a[:2] == ("agent", "prompt"):
                self.prompts.append(name)
                path = re.search(r"寫到 (\S+?\.result\.json)", a[3]).group(1)
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(self.results[name], f, ensure_ascii=False)
                return {}
            if a[:2] == ("agent", "wait"):
                return {"result": {"agent": {"agent_status": "idle"}}}
            return {}

        out = io.StringIO()
        code = None
        with mock.patch.object(sys, "argv", ["herdr_drive.py", *argv[3:]]), \
                mock.patch.object(hd, "ensure_agent"), \
                mock.patch.object(hd, "herdr", side_effect=fake_herdr), \
                mock.patch.object(hd, "agent_status", return_value="idle"), \
                mock.patch.object(hd, "box_in_worktree", return_value=False), \
                mock.patch.object(hd.time, "sleep"), \
                redirect_stdout(out):
            try:
                hd.main()
            except SystemExit as e:
                code = e.code
        return code, out.getvalue().strip().splitlines()[-1]


class CommentIO:
    """有作者的 issue 留言（由舊到新）；lead_run 只透過 issue_comment_records 讀作者。"""

    def __init__(self, records=()):
        self.records = [dict(r) for r in records]
        self.removed = []
        self.held = ["ready-for-human"]

    def issue_body(self, n):
        return GOOD_ISSUE

    def pr_snapshot(self, pr):
        return SNAP

    def comment(self, issue, body):
        self.records.append({"author": "lead-acct", "body": body})
        return "https://example.test/c/1"

    def issue_comments(self, issue):
        return [r["body"] for r in self.records]

    def issue_comment_records(self, issue):
        return [dict(r) for r in self.records]

    def pr_state(self, issue):
        return None

    def labels(self, issue):
        return list(self.held)

    def remove_label(self, issue, label):
        self.removed.append(label)
        self.held.remove(label)

    # ---- lead.run_issue 需要的其餘動作（整段流程測試用）----
    def verify(self, issue):
        return self._verifier(issue)

    def fix(self, issue, feedback):
        return self._fixer(issue, feedback)

    def issue_url(self, issue):
        return f"https://example.test/issues/{issue}"

    def add_label(self, issue, label):
        self.added = getattr(self, "added", []) + [label]
        if label not in self.held:
            self.held.append(label)

    def has_label(self, issue, label):
        return label in self.held

    def has_comment(self, issue, task_hash):
        return any(task_hash in r["body"] for r in self.records)

    def notify(self, line):
        pass


class ResumeAfterDecisionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.drive = DriveHarness()
        self.drive.results["i7-codex-builder"] = BLOCKED
        for name, axis in (("i7-claude-review-spec", "spec"), ("i7-claude-review-standards", "standards"),
                           ("i7-claude-tester", "tester")):
            self.drive.results[name] = finding(axis)

    def builds(self):
        return [n for n in self.drive.prompts if n.endswith("-builder")]

    def run_lead(self, io):
        """模擬一次 lead_run 重跑：每次都是新的 Runner，只共用 box（與真實重跑相同）。"""
        r = lead_run.Runner(io=io, drive=self.drive, sh=lambda argv, timeout=None: (0, ""), snapshot=io.pr_snapshot,
                            resolved=RESOLVED, issue=7, slug="demo", repo="o/r", ws=os.path.join(self.tmp, "p_ws"),
                            cwd=self.tmp, box=os.path.join(self.tmp, "box"), driver="/t/herdr_drive.py", workspace="w1",
                            base="agent", prune="/t/p.sh", add="/t/a.sh", branch_type="fix", herdr_run=FakeHerdr())
        return r, r.verify(7)

    def blocked_once(self, records=()):
        io = CommentIO([{"author": "lead-acct", "body": ESCALATION}, *records])
        _, res = self.run_lead(CommentIO())
        self.assertIn("政策未涵蓋", res["blocker"])
        self.assertEqual(self.drive.prompts, ["i7-codex-builder"])
        return io

    def test_rerun_without_decision_reuses_blocked_result(self):
        io = self.blocked_once()
        _, res = self.run_lead(io)
        self.assertEqual(self.drive.prompts, ["i7-codex-builder"], "沒有新決策卻重新派工（應沿用結果）")
        self.assertIn("政策未涵蓋", res["blocker"])

    def test_rerun_with_trusted_decision_redispatches_builder_with_decision(self):
        io = self.blocked_once([{"author": "lead-acct", "body": decision("允許改用 docker run", "owner-1a2b3c")}])
        self.drive.results["i7-codex-builder"] = GOOD_BUILD
        r, res = self.run_lead(io)
        self.assertEqual(self.builds(), ["i7-codex-builder", "i7-codex-builder"], "有新決策仍重用舊 blocked 結果")
        self.assertNotIn("blocker", res)
        task = open(os.path.join(self.tmp, "box", "i7-codex-builder.task.md"), encoding="utf-8").read()
        self.assertIn("允許改用 docker run", task)
        self.assertIn("[decision:owner-1a2b3c]", task)

    def test_admin_decision_also_counts(self):
        io = self.blocked_once([{"author": "adm", "body": decision("同意", "owner-9f9f9f")}])
        self.run_lead(io)
        self.assertEqual(len(self.builds()), 2)

    def test_second_rerun_after_decision_is_idempotent(self):
        io = self.blocked_once([{"author": "lead-acct", "body": decision("允許改用 docker run", "owner-1a2b3c")}])
        self.run_lead(io)
        self.run_lead(io)
        self.assertEqual(len(self.builds()), 2, "同一個決策重跑兩次不得再派工")

    def test_bypass_untrusted_author_decision_is_ignored(self):
        """繞過測試：builder 帳號或外人留下決策標記，不算決定，維持上報（沿用結果）。"""
        self.blocked_once()
        for author in ("bld", "rev", "someone-else"):
            io = CommentIO([{"author": "lead-acct", "body": ESCALATION},
                            {"author": author, "body": decision("自己放行", f"owner-{author}")}])
            _, res = self.run_lead(io)
            self.assertIn("政策未涵蓋", res["blocker"], author)
        self.assertEqual(self.drive.prompts, ["i7-codex-builder"])

    def test_bypass_plain_comment_without_marker_is_not_a_decision(self):
        io = self.blocked_once([{"author": "lead-acct", "body": "使用者說可以改用 docker run"}])
        self.run_lead(io)
        self.assertEqual(self.drive.prompts, ["i7-codex-builder"])



class LabelOnResumeTest(unittest.TestCase):
    """重跑時有比最新上報更新的信任決定 → 由程式移除上報標籤；沒有就不動（#296）。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.drive = DriveHarness()
        self.drive.results["i7-codex-builder"] = BLOCKED

    def runner(self, io):
        return lead_run.Runner(io=io, drive=self.drive, sh=lambda argv, timeout=None: (0, ""), snapshot=io.pr_snapshot,
                               resolved=RESOLVED, issue=7, slug="demo", repo="o/r", ws=os.path.join(self.tmp, "p_ws"),
                               cwd=self.tmp, box=os.path.join(self.tmp, "box"), driver="/t/herdr_drive.py", workspace="w1",
                               base="agent", prune="/t/p.sh", add="/t/a.sh", branch_type="fix", herdr_run=FakeHerdr())

    def test_decision_after_escalation_removes_label(self):
        io = CommentIO([{"author": "lead-acct", "body": ESCALATION},
                        {"author": "lead-acct", "body": decision("允許", "owner-1a2b3c")}])
        self.runner(io).resume_state(7)
        self.assertEqual(io.removed, ["ready-for-human"])

    def test_bypass_no_decision_keeps_label(self):
        io = CommentIO([{"author": "lead-acct", "body": ESCALATION}])
        self.runner(io).resume_state(7)
        self.assertEqual(io.removed, [])

    def test_bypass_untrusted_decision_keeps_label(self):
        io = CommentIO([{"author": "lead-acct", "body": ESCALATION},
                        {"author": "bld", "body": decision("自己放行", "owner-x")}])
        self.runner(io).resume_state(7)
        self.assertEqual(io.removed, [])

    def test_escalation_newer_than_decision_keeps_label(self):
        io = CommentIO([{"author": "lead-acct", "body": decision("允許", "owner-1a2b3c")},
                        {"author": "lead-acct", "body": ESCALATION}])
        self.runner(io).resume_state(7)
        self.assertEqual(io.removed, [])

    def test_full_sequence_block_decide_block_again_without_label_churn(self):
        io = CommentIO()
        io.held = []

        def run():
            r = self.runner(io)
            r.bind(io)
            return lead.run_issue_safe(7, io, passthrough=(lead_run.Waiting,))

        builds = lambda: [n for n in self.drive.prompts if n.endswith("-builder")]  # noqa: E731
        res = run()                                     # 第一次：builder 回 blocked_real → 上報
        self.assertEqual((res["status"], io.held, len(io.records)), ("blocked", ["ready-for-human"], 1))
        res = run()                                     # 沒有決定就重跑：沿用結果，不重貼、不動標籤
        self.assertEqual((len(builds()), len(io.records), io.removed), (1, 1, []))
        io.records.append({"author": "lead-acct", "body": decision("允許改用 docker run", "owner-1a2b3c")})
        res = run()                                     # 有新決定：移除標籤 → 重新派工；builder 仍受阻 → 新的上報留言
        self.assertEqual(len(builds()), 2)
        self.assertEqual(io.removed, ["ready-for-human"])
        self.assertEqual(len(io.records), 3, "依決定重新派工後仍受阻，必須留新的上報留言（不可被去重吃掉）")
        self.assertIn("owner-1a2b3c", io.records[-1]["body"])
        self.assertEqual(io.held, ["ready-for-human"])
        res = run()                                     # 再重跑、沒有新決定：不再移除標籤、不再派工
        self.assertEqual((len(builds()), io.removed, len(io.records)), (2, ["ready-for-human"], 3))
        self.assertEqual(res["status"], "blocked")


class NoChurnAnyEscalationTest(unittest.TestCase):
    """不只 builder：任何上報（例如 Test seams 缺漏）在決定之後仍出現同一個問題，要留新的上報留言，
    否則決定永遠比最新上報新，每次重跑都會移除再加回標籤（#296）。去重用真實的 LeadIO.has_comment 判定。"""

    class DedupIO(CommentIO):
        has_comment = lead_io.LeadIO.has_comment

        def issue_body(self, n):
            return "## 任務目標\n做 demo\n"   # 缺 Test seams → needs_decision（seam_change）→ needs-info

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.drive = DriveHarness()

    def run_once(self, io):
        r = lead_run.Runner(io=io, drive=self.drive, sh=lambda argv, timeout=None: (0, ""), snapshot=io.pr_snapshot,
                            resolved=RESOLVED, issue=7, slug="demo", repo="o/r", ws=os.path.join(self.tmp, "p_ws"),
                            cwd=self.tmp, box=os.path.join(self.tmp, "box"), driver="/t/herdr_drive.py", workspace="w1",
                            base="agent", prune="/t/p.sh", add="/t/a.sh", branch_type="fix", herdr_run=FakeHerdr())
        r.bind(io)
        return lead.run_issue_safe(7, io, passthrough=(lead_run.Waiting,))

    def test_same_question_after_decision_posts_new_escalation_and_label_settles(self):
        io = self.DedupIO()
        io.held = []
        self.run_once(io)
        self.assertEqual((len(io.records), io.held), (1, ["needs-info"]))
        self.run_once(io)
        self.assertEqual(len(io.records), 1, "沒有決定的重跑不得重貼（#218 去重）")
        io.records.append({"author": "lead-acct", "body": decision("先照現況做", "owner-5e5e5e")})
        self.run_once(io)
        self.assertEqual(io.removed, ["needs-info"])
        self.assertEqual(len(io.records), 3, "決定之後仍是同一個問題，要留新的上報留言")
        for _ in range(2):
            self.run_once(io)
        self.assertEqual(io.removed, ["needs-info"], "沒有新決定的重跑不得反覆移除標籤")
        self.assertEqual(io.held, ["needs-info"])

    def test_bypass_untrusted_decision_does_not_reset_dedup(self):
        io = self.DedupIO()
        io.held = []
        self.run_once(io)
        io.records.append({"author": "bld", "body": decision("自己放行", "owner-x")})
        self.run_once(io)
        self.assertEqual((len(io.records), io.removed), (2, []))


class CommentRecordsTest(unittest.TestCase):
    def test_reads_author_and_body_oldest_first(self):
        from test_lead_io import FakeRun, mk
        run = FakeRun()
        run.on("gh", "issue", "view", out=json.dumps([{"author": "lead-acct", "body": "a"}, {"author": "bld", "body": "b"}]))
        io_, _ = mk(run)
        self.assertEqual(io_.issue_comment_records(7), [{"author": "lead-acct", "body": "a"}, {"author": "bld", "body": "b"}])
        self.assertIn(".author.login", " ".join(run.cmds()[-1]))
        self.assertIsInstance(io_, lead_io.LeadIO)



class RecordDecisionTest(unittest.TestCase):
    """lead_run.py --decision "<決定>"：lead 以程式記錄使用者的決定（含 [decision:owner-<hash>] 標記），同一決定不重複貼。"""

    def io_with(self, records):
        from test_lead_io import FakeRun, mk
        run = FakeRun()
        run.on("gh", "issue", "view", out=json.dumps(records))
        io_, _ = mk(run)
        return io_, run

    def posted(self, run):
        return [c for c in run.cmds() if c[:3] == ["gh", "issue", "comment"]]

    def test_records_owner_decision_with_marker(self):
        io_, run = self.io_with([])
        bodies = []
        orig = io_.comment
        io_.comment = lambda issue, body: bodies.append(body) or orig(issue, body)
        self.assertTrue(io_.record_owner_decision(7, "允許改用 docker run"))
        self.assertEqual(len(self.posted(run)), 1)
        self.assertIn("owner 決定", bodies[0])
        self.assertIn("允許改用 docker run", bodies[0])
        self.assertRegex(bodies[0], r"\[decision:owner-[0-9a-f]{10}\]")

    def test_same_decision_is_not_posted_twice(self):
        io_, run = self.io_with([])
        body = []
        io_.comment = lambda issue, b: body.append(b) or "u"
        io_.record_owner_decision(7, "允許")
        io2, run2 = self.io_with([{"author": "lead-acct", "body": body[0]}])
        self.assertFalse(io2.record_owner_decision(7, "允許"))
        self.assertEqual(self.posted(run2), [])

    def test_bypass_marker_from_other_author_does_not_count_as_recorded(self):
        io_, _ = self.io_with([])
        body = []
        io_.comment = lambda issue, b: body.append(b) or "u"
        io_.record_owner_decision(7, "允許")
        io2, run2 = self.io_with([{"author": "bld", "body": body[0]}])
        self.assertTrue(io2.record_owner_decision(7, "允許"))
        self.assertEqual(len(self.posted(run2)), 1)

    def test_rejects_empty_or_private_text(self):
        io_, run = self.io_with([])
        for bad in ("", "   ", "請寄到 someone" + "@" + "example.com"):
            with self.assertRaises(ValueError):
                io_.record_owner_decision(7, bad)
        self.assertEqual(self.posted(run), [])

    def test_apply_decision_reports_errors(self):
        class Ok:   # #377 起 apply_decision 自己組留言（標明實際決定者），不再呼叫 record_owner_decision
            gh_user = "lead-acct"

            def issue_comment_records(self, issue):
                return []

            def comment(self, issue, body):
                return "u"

        class Bad(Ok):
            def comment(self, issue, body):
                raise lead_io.GhError("gh 失敗")
        self.assertIn("gh 失敗", lead_run.apply_decision(Bad(), 7, "允許"))
        self.assertIsNone(lead_run.apply_decision(Ok(), 7, "允許"))

    def test_dry_run_shows_decision_without_posting(self):
        from test_lead_run import MainTest
        from init_helpers import complete_marker
        tmp = tempfile.mkdtemp()
        cfg = MainTest.write_cfg(MainTest(), tmp)
        buf = io.StringIO()
        with redirect_stdout(buf):
            complete_marker(tmp + "/p_ws")
            rc = lead_run.main(["--config", cfg, "--issue", "7", "--slug", "demo", "--ws", tmp + "/p_ws",
                                "--cwd", tmp, "--dry-run", "--decision", "允許改用 docker run"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(buf.getvalue())["decision"], "允許改用 docker run")



class NotifyDiagnosticTest(unittest.TestCase):
    """incomplete 列出步驟時要留得下原因（#296 調查）：記錄步驟失敗的原因（已遮蔽）寫到標準錯誤，結果照常回傳。
    #371 起 lead 不再 notify，改以加標籤失敗驗證同一個機制。"""

    class IO:
        def __init__(self, err):
            self.err = err

        def issue_url(self, issue):
            return f"https://example.test/issues/{issue}"

        def comment(self, issue, body):
            return "https://example.test/c/1"

        def add_label(self, issue, label):
            raise self.err

    def test_record_step_failure_reason_goes_to_stderr_redacted(self):
        import lead as lead_mod
        from contextlib import redirect_stderr
        tok = "ghp_" + "A" * 36
        err = RuntimeError('gh issue edit 失敗：{"error":{"code":"agent_not_found"}} ' + tok)
        buf = io.StringIO()
        with redirect_stderr(buf):
            res = lead_mod._escalate(7, self.IO(err), {"kind": "unrecoverable", "question": "builder 無法完成：x"})
        self.assertEqual(res["incomplete"], ["label"])
        text = buf.getvalue()
        self.assertIn("label", text)
        self.assertIn("agent_not_found", text)
        self.assertNotIn(tok, text)



class CoordinatorDecisionCommandTest(unittest.TestCase):
    """coordinator 轉述決定時組出完整指令（與 --abandon 相同做法）：決定內容經 shlex.quote，lead 不必自己拼引號。"""

    def test_decision_is_quoted_into_the_lead_run_command(self):
        import shlex
        import coordinator
        text = "允許改用 docker run；不要 'rm -rf' 也不要 $HOME"
        cmd = coordinator.lead_run_command("/c.toml", 7, "demo", "/w/p_ws", "/w/p_ws/src", decision=text)
        argv = shlex.split(cmd)
        self.assertEqual(argv[argv.index("--decision") + 1], text)
        self.assertIn("lead_run.py", cmd)

    def test_without_decision_command_is_unchanged(self):
        import coordinator
        cmd = coordinator.lead_run_command("/c.toml", 7, "demo", "/w/p_ws", "/w/p_ws/src")
        self.assertNotIn("--decision", cmd)


if __name__ == "__main__":
    unittest.main()
