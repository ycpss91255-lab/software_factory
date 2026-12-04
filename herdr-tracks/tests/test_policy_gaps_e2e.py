"""#295 的三種判定走到真正的入口：policy.py check-command 的結束碼（0 放行、2 拒絕、3 未涵蓋），
以及 approvals.handle 對 codex 核准提示的回應（放行送 y、拒絕送 esc，不上報）。"""
import contextlib
import io
import os
import sys
import unittest

HERE = os.path.dirname(__file__)
import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
sys.path.insert(0, HERE)
import approvals  # noqa: E402
import policy  # noqa: E402
from test_approvals import CODEX_SCREEN, FakeHerdr  # noqa: E402

WT = "/w/demo_ws/worktree/1/x"
CTX = {"worktree": WT, "box": "/w/demo_ws/.box", "ws": "/w/demo_ws", "skill": "/s/skill", "config_dir": "/c"}
FULL = "python3 -I -m unittest discover -s herdr-tracks/tests -q 2>&1 | tail -5"
FULL_WT = "PYTHONDONTWRITEBYTECODE=1 python3 -I -m unittest discover -s worktree-tools/tests"
PUSH = f"python3 -I /s/skill/herdr-tracks/use/push_branch.py --config /c/config.toml --worktree {WT}"
HIDE = "python3 -I -W ignore::ResourceWarning -m unittest discover -s herdr-tracks/tests -q"
ACCEPT = "python3 -I herdr-tracks/use/accept.py --pr 12"
PILOT_PUSH = ("git -c credential.helper= -c 'credential.helper=!f() { echo username=x-access-token; "
              "echo \"password=$(gh auth token --user bob)\"; }; f' push origin feat/157-x")
CHAINED = "python3 -I -m unittest discover -s herdr-tracks/tests -q; python3 -W ignore -m unittest discover -s x"


def check(cmd, role="builder"):
    argv = ["check-command", "--role", role, "--cwd", WT, "--worktree", WT, "--box", CTX["box"], "--ws", CTX["ws"],
            "--skill", CTX["skill"], "--config-dir", CTX["config_dir"], cmd]
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = policy.main(argv)
    return rc, err.getvalue()


class CheckCommandCliTest(unittest.TestCase):
    def test_exit_codes_for_each_command(self):
        for cmd, want in ((FULL, 0), (FULL_WT, 0), (PUSH, 0), (HIDE, 2), (ACCEPT, 2), (PILOT_PUSH, 2), (CHAINED, 2),
                          ("git push origin feat/1-x", 2), ("frobnicate --all", 3)):
            with self.subTest(cmd=cmd):
                rc, err = check(cmd)
                self.assertEqual(rc, want, err)
                if rc:
                    self.assertIn("policy.default.toml", err)


class ApprovalsTest(unittest.TestCase):
    def handle(self, cmd, role="builder"):
        h = FakeHerdr(CODEX_SCREEN.format(cmd=cmd))
        res = approvals.handle(policy.load(), role, "codex", "i7-codex-builder", CTX, WT, h, None)
        return res, h.keys()

    def test_allowed_commands_get_single_approval(self):
        for cmd in (FULL, PUSH):
            with self.subTest(cmd=cmd):
                res, keys = self.handle(cmd)
                self.assertEqual(res["action"], "approved")
                self.assertEqual(keys, [("p9", "y")])

    def test_denied_commands_are_rejected_not_escalated(self):
        for cmd in (HIDE, ACCEPT, PILOT_PUSH, "git push origin feat/1-x"):
            with self.subTest(cmd=cmd):
                res, keys = self.handle(cmd)
                self.assertEqual(res["action"], "rejected")
                self.assertEqual(keys, [("p9", "esc")])

    def test_unverifiable_basis_keeps_policy_file_pointer(self):
        # #305：無法判定的指令不上報，送 esc；理由仍在 120 字內指向政策檔
        cmd = "frobnicate --input /w/demo_ws/worktree/1/x/data/fixtures/very-long-file-name.json --output /w/demo_ws/.box/out"
        res, keys = self.handle(cmd)
        self.assertEqual(res["action"], "rejected")
        self.assertEqual(keys, [("p9", "esc")])
        self.assertIn("policy.default.toml", res["basis"])


if __name__ == "__main__":
    unittest.main()
