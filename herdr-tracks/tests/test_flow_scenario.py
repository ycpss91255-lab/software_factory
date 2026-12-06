"""端到端情境（#316）：派工 → 拒絕 → 改走合法入口 → 驗收 → 合併 → 收尾，全部走 Python 核心這一條路徑。

用既有的假 herdr（coordinator 測試）與假 io（lead 測試），不連 GitHub、不啟動真的 agent。
抓不到：真實 herdr 與 GitHub 的互動、agent 是否真的照 deny 訊息改走合法入口。
"""
import os
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
import _paths  # noqa: F401,E402  (shared、init、use 加入 sys.path，#287)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "gates"))
import coordinator  # noqa: E402
import handoff  # noqa: E402
import lead  # noqa: E402
import policy  # noqa: E402
import pr_gates  # noqa: E402
from test_coordinator import FakeHerdr  # noqa: E402
from test_lead import BAD, OK, FakeIO  # noqa: E402

WS = "/w/demo_ws"
WT = f"{WS}/worktree/7/demo"
CTX = {"worktree": WT, "box": f"{WS}/.box", "ws": WS}
TOK = "GH_TOKEN=$(gh auth token --user a) "


class FlowScenarioTest(unittest.TestCase):
    def test_dispatch_deny_legal_entry_accept_merge_wrapup(self):
        pol = policy.load()

        # 1. 派工：coordinator 開 i7 tab、啟動 lead，prompt 只含 issue 編號
        h = FakeHerdr()
        with tempfile.TemporaryDirectory() as box:
            coordinator.dispatch(7, h, cwd=f"{WS}/src", box=box)
        flat = [" ".join(c) for c in h.calls]
        self.assertTrue(any("agent start i7-claude-lead" in c for c in flat), flat)
        self.assertTrue(any(c.startswith("agent prompt i7-claude-lead") and "#7" in c for c in flat), flat)

        # 2. 拒絕：lead 或 builder 想自己合併，政策擋下並指向 lead_run
        for role in ("lead", "builder"):
            verdict, why = policy.decide_command(pol, role, TOK + "gh pr merge 12 --merge", CTX, WT)
            self.assertEqual(verdict, "deny", role)
            self.assertIn("lead_run", why)

        # 3. 改走合法入口：coordinator 組出的 lead_run 指令，政策放行
        with mock.patch.object(coordinator, "HERE", "/s/herdr-tracks/use"):   # 不取 checkout 實際位置（#392）
            cmd = coordinator.lead_run_command("/c/config.toml", 7, "demo", WS, f"{WS}/src")
        self.assertIn("lead_run.py", cmd)
        self.assertEqual(policy.decide_command(pol, "lead", cmd, CTX, WT)[0], "allow")

        # 4–6. 驗收（第一輪退回、第二輪通過）→ 合併（lead_run 內部）→ 收尾（清理、最終交接留言、回報）
        io = FakeIO([BAD, OK])
        res = lead.run_issue(7, io)
        self.assertEqual(res["status"], "done", res)
        order = [x if isinstance(x, str) else x[0] for x in io.log]
        want = ["verify", "fix", "verify", "merge", "cleanup", "comment"]   # 不回傳 coordinator（#371）
        it = iter(order)
        self.assertTrue(all(step in it for step in want), order)   # 依序出現

        # 最終交接留言：lead 與 PR gate 用同一套驗證（use/handoff.py）都通過
        final = io.comments[-1]
        self.assertEqual(handoff.check_comment(final), [])
        gate = pr_gates.gate_handoff({"comments": [{"body": final}]}, dict(pr_gates.DEFAULTS, require_handoff=True))
        self.assertEqual(gate["status"], "pass", gate)


if __name__ == "__main__":
    unittest.main()
