"""「不得執行 .box 下的自製腳本」只看工作區／worktree 內的 .box（#392）：repo 放在哪裡不影響判定。

coordinator 的驗證 clone 依 #382 放在某個工作區的 .box 內；skill（含 commit_tdd.py、lead_run.py）的實際路徑因此可能
含上層的 .box。政策要擋的是 agent 在 <ws>/.box 或 worktree 內的 .box 自己寫的腳本，不是上層目錄剛好叫 .box。
全部是字串路徑（realpath 對不存在的路徑也可用），不碰檔案系統。
"""
import os
import unittest

import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import policy  # noqa: E402

WS = "/w/demo_ws"
WT = f"{WS}/worktree/7/demo"
CTX = {"worktree": WT, "box": f"{WS}/.box", "ws": WS}

# 三種 checkout 位置：上層含 .box、/tmp 下、家目錄下（家目錄執行期組出，不寫死）
ROOTS = ("/x/sf_ws/.box/coord/v", "/tmp/sf-checkout/v", os.path.join(os.path.expanduser("~"), "sf-checkout", "v"))


def commit_cmd(root):
    return (f"git add a.py && python3 -I {root}/herdr-tracks/use/commit_tdd.py "
            f"--worktree {WT} --message-file {WS}/.box/c.txt")


def lead_run_cmd(root):
    return (f"HERDR_TRACKS_CONFIG=/c/config.toml python3 -I {root}/herdr-tracks/use/lead_run.py --config /c/config.toml "
            f"--issue 7 --slug demo --ws {WS} --cwd {WS}/src")


class CheckoutLocationTest(unittest.TestCase):
    def setUp(self):
        self.pol = policy.load()

    def d(self, cmd, role="builder", cwd=WT, ctx=CTX):
        return policy.decide_command(self.pol, role, cmd, ctx, cwd)

    def test_commit_line_same_verdict_in_every_checkout_location(self):
        got = [self.d(commit_cmd(r)) for r in ROOTS]
        self.assertEqual(got, [("allow", "")] * len(ROOTS), got)

    def test_lead_run_line_same_verdict_in_every_checkout_location(self):
        got = [self.d(lead_run_cmd(r), role="lead") for r in ROOTS]
        self.assertEqual(got, [("allow", "")] * len(ROOTS), got)


class WorkspaceBoxStillDeniedTest(unittest.TestCase):
    """真正在 <ws>/.box 或 worktree 內 .box 的腳本仍擋；檔名冒充合法入口（commit_tdd.py、lead_run.py）也一樣。"""

    def setUp(self):
        self.pol = policy.load()

    def d(self, cmd, role="builder", cwd=WT, ctx=CTX):
        return policy.decide_command(self.pol, role, cmd, ctx, cwd)

    def assertDenied(self, cmd, **kw):
        v, why = self.d(cmd, **kw)
        self.assertEqual(v, "deny", cmd)
        self.assertIn(".box", why, cmd)

    def test_scripts_in_ws_box_denied(self):
        for cmd in (f"python3 -I {WS}/.box/mk.py",
                    f"python3 -I {WS}/.box/herdr-tracks/use/commit_tdd.py --worktree {WT} --message-file {WS}/.box/c.txt",
                    f"bash {WS}/.box/x.sh", f"node {WS}/.box/x.js",
                    f"python3 -I {WT}/../../../.box/mk.py",
                    f"env A=1 python3 {WS}/.box/mk.py", f"A=1 python3 {WS}/.box/mk.py",
                    f"bash -c 'python3 {WS}/.box/mk.py'"):
            self.assertDenied(cmd)
        self.assertDenied(lead_run_cmd(f"{WS}/.box/coord/v"), role="lead")

    def test_checkout_inside_own_ws_box_is_still_ws_box(self):
        self.assertDenied(commit_cmd(f"{WS}/.box/coord/v"))

    def test_scripts_in_worktree_box_denied(self):
        for cmd in ("python3 .box/mk.py", "./.box/x.py", "sh ./.box/x.sh", f"python3 {WT}/.box/mk.py",
                    f"python3 {WT}/sub/.box/mk.py", "python3 sub/.box/mk.py", "python3 ../.box/mk.py",
                    "git add a && python3 .box/batch_commit.py"):
            self.assertDenied(cmd)

    def test_unknown_location_stays_conservative(self):
        # 沒有 ctx（判不出工作區）或相對路徑沒有工作目錄：任何 .box 路徑都擋，不因修正而放寬
        self.assertDenied("python3 /x/.box/mk.py", ctx={}, cwd=None)
        self.assertDenied("python3 .box/mk.py", cwd=None)
        self.assertDenied("python3 $WS/.box/mk.py")


if __name__ == "__main__":
    unittest.main()
