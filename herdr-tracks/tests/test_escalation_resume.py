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


if __name__ == "__main__":
    unittest.main()
