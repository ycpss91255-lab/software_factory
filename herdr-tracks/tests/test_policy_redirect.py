"""輸出導向的目標（#303）：> >> >| &> &>> 與 tee 只能寫到 <ws>/.box（或 /dev/null 這類裝置）。
寫到 /tmp 等其他位置判拒絕並提示改寫到 <ws>/.box；寫進 worktree（等於改原始碼）判拒絕並提示 CLI 內建的編輯功能（apply_patch）。
理由的指引在 approvals 截短的 120 字內；2>&1 | tail 與寫進 <ws>/.box 的記錄照常放行；引號內的 > 不算重新導向。"""
import os
import sys
import unittest

import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
sys.path.insert(0, os.path.dirname(__file__))
import approvals  # noqa: E402
import policy  # noqa: E402
from test_approvals import CODEX_SCREEN, FakeHerdr  # noqa: E402

WT = "/w/demo_ws/worktree/303/x"
BOX = "/w/demo_ws/.box"
CTX = {"worktree": WT, "box": BOX, "ws": "/w/demo_ws", "skill": "/s/skill", "config_dir": "/c"}
T = "python3 -I -m unittest discover -s herdr-tracks/tests"
ALLOWED = [
    f"{T} -q 2>&1 | tail -5",
    f"PYTHONDONTWRITEBYTECODE=1 {T} > {BOX}/t.log 2>&1",
    f"{T} >> {BOX}/t.log 2>&1",
    f"{T} &> {BOX}/t.log",
    f"{T} >{BOX}/t.log 2>&1",
    f"{T} 2>/dev/null",
    f"{T} 2>&1 | tee {BOX}/t.log",
    f"{T} 2>&1 | tee -a {BOX}/t.log | tail -3",
    f"cat > {BOX}/i303-msg.txt <<'EOF'\nfeat(x): y（#303）\n\nRed: abc1234\nEOF",
    "echo ok > /dev/null",
    "grep -n '>' herdr-tracks/shared/policy.py",
    'grep -rn "a > b" herdr-tracks/skills',
]
TO_TMP = [
    f"{T} > /tmp/x.log 2>&1",
    f"{T} 2> /tmp/err.log",
    f"{T} &> /tmp/x.log",
    f"{T} >> /tmp/x.log",
    f"{T} >/tmp/x.log",
    f"{T} >| /tmp/x.log",
    f"{T} 2>&1 | tee /tmp/x.log",
    f"{T} 2>&1 | tee -a /tmp/x.log",
    "echo x > ~/x.txt",
    "echo x > /w/demo_ws/other/x.txt",
    'echo x > "/tmp/a b.txt"',
    "echo x > $HOME/x.txt",
    "echo x > /tmp/*.log",
]
INTO_WT = [
    "echo x > herdr-tracks/use/a.py",
    f"cat > {WT}/herdr-tracks/use/a.py <<'EOF'\nx = 1\nEOF",
    "printf 'x' >> a.py",
    "echo x | tee herdr-tracks/use/a.py",
    "git status && echo x > a.py",
]


class RedirectTest(unittest.TestCase):
    def setUp(self):
        self.pol = policy.load()

    def d(self, cmd, role="builder"):
        return policy.decide_command(self.pol, role, cmd, CTX, WT)

    def test_box_and_pipes_allowed(self):
        for cmd in ALLOWED:
            with self.subTest(cmd=cmd):
                self.assertEqual(self.d(cmd), ("allow", ""))

    def test_outside_box_denied_with_box_hint_first(self):
        for role in ("builder", "tester", "reviewer"):
            for cmd in TO_TMP:
                with self.subTest(role=role, cmd=cmd):
                    v, why = self.d(cmd, role)
                    self.assertEqual(v, "deny", why)
                    head = approvals._mask(why)
                    self.assertIn("<ws>/.box", head)
                    self.assertIn("policy.default.toml", head)

    def test_into_worktree_denied_with_edit_hint_first(self):
        for cmd in INTO_WT:
            with self.subTest(cmd=cmd):
                v, why = self.d(cmd)
                self.assertEqual(v, "deny", why)
                head = approvals._mask(why)
                self.assertIn("apply_patch", head)
                self.assertIn("policy.default.toml", head)

    def test_protected_paths_keep_their_own_reason(self):
        v, why = self.d("echo x > /w/demo_ws/src/a.py")
        self.assertEqual(v, "deny")
        self.assertIn("worktree", why)
        v, why = self.d("echo x > ~/.ssh/config")
        self.assertEqual(v, "deny")
        self.assertIn("金鑰", why)

    def test_quoted_gt_in_commit_message_not_a_redirect(self):
        self.assertEqual(self.d('git commit -m "docs: a > b（#303）"', "lead"), ("allow", ""))

    def test_approvals_rejects_tmp_log_with_esc(self):
        h = FakeHerdr(CODEX_SCREEN.format(cmd=TO_TMP[0]))
        res = approvals.handle(self.pol, "builder", "codex", "i7-codex-builder", CTX, WT, h, None)
        self.assertEqual(res["action"], "rejected")
        self.assertEqual(h.keys(), [("p9", "esc")])
        self.assertIn("<ws>/.box", res["basis"])

    def test_check_command_cli_exit_codes(self):
        import contextlib
        import io
        for cmd, want in ((ALLOWED[1], 0), (TO_TMP[0], 2), (INTO_WT[0], 2)):
            with self.subTest(cmd=cmd):
                argv = ["check-command", "--role", "builder", "--cwd", WT, "--worktree", WT, "--box", BOX,
                        "--ws", CTX["ws"], cmd]
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(policy.main(argv), want)


if __name__ == "__main__":
    unittest.main()
