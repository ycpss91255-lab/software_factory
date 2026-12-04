"""builder 的 commit 只經 commit_tdd.py（#303）：多行 git commit -m 在核准畫面會被截斷成「[… 16 lines]」，
approvals 看不到完整指令只能上報。政策對 builder 的直接 git commit（-m、-F、--amend、串接、包在 bash -c 裡）一律拒絕並指向腳本；
腳本只收 --worktree 與 --message-file，夾帶旗標或以環境變數前綴改身分都拒絕；拒絕理由的指引在 approvals 截短的 120 字內。
lead 等其他角色的 git commit 與提到這些字的訊息不受影響。"""
import os
import sys
import unittest

import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
sys.path.insert(0, os.path.dirname(__file__))
import approvals  # noqa: E402
import policy  # noqa: E402
from test_approvals import CODEX_SCREEN, FakeHerdr  # noqa: E402

WT = "/w/demo_ws/worktree/303/x"
CTX = {"worktree": WT, "box": "/w/demo_ws/.box", "ws": "/w/demo_ws", "skill": "/s/skill", "config_dir": "/c"}
MSG = "/w/demo_ws/.box/i303-msg.txt"
SCRIPT = f"python3 -I /s/skill/herdr-tracks/use/commit_tdd.py --worktree {WT} --message-file {MSG}"

ALLOWED = [
    SCRIPT,
    f"python3 -I herdr-tracks/use/commit_tdd.py --worktree {WT} --message-file {MSG}",
    f"python3 -I /s/skill/herdr-tracks/use/commit_tdd.py --message-file={MSG} --worktree={WT}",
    f"git add herdr-tracks/use/a.py && {SCRIPT}",
    f"cd {WT} && git add a.py b.py && {SCRIPT}",
]
# Pilot 7 的實際畫面：codex 把多行 -m 摺成「[… 16 lines]」，引號不平衡
PILOT = ("git commit -m 'test(policy): red — 拒絕 sed -i（#303）' -m '指令：\n"
         "  python3 -I -m unittest discover -s herdr-tracks/tests\n[… 16 lines]")
RAW_COMMIT = [
    "git commit -m x",
    "git commit -m 'subject（#303）' -m 'body line 1\nbody line 2'",
    "git commit -F /w/demo_ws/.box/msg.txt",
    "git commit -F - <<'EOF'\nsubject（#303）\n\nRed: abc1234\nEOF",
    'git commit -m "$(cat <<\'EOF\'\nsubject\n\nbody\nEOF\n)"',
    "git commit --amend --no-edit",
    "git commit --amend -m x",
    "git commit --no-verify -m x",
    "git commit -am x",
    "git commit --allow-empty -m x",
    f"git -C {WT} commit -m x",
    "/usr/bin/git commit -m x",
    "env X=1 git commit -m x",
    "GIT_AUTHOR_DATE=2001-01-01 git commit -m x",
    "git --no-pager commit -m x",
    "git add a.py && git commit -m x",
    "git add a.py; git commit -m x",
    "git status || git commit -m x",
    "bash -lc 'git add a.py && git commit -m x'",
    "sh -c 'git commit -m x'",
    f"{SCRIPT} && git commit --amend --no-edit",
    PILOT,
]
SCRIPT_EXTRA = [
    SCRIPT + " --amend",
    SCRIPT + " --no-verify",
    SCRIPT + " -a",
    SCRIPT + " --allow-empty",
    SCRIPT + " -m x",
    SCRIPT + " --author x",
    f"GIT_AUTHOR_EMAIL=x {SCRIPT}",
    f"env GIT_AUTHOR_NAME=x {SCRIPT}",
]
MENTIONS = [   # 角色 lead：提到 git commit／commit_tdd.py 的訊息與唯讀查詢不被誤擋
    'git commit -m "docs: builder 改用 commit_tdd.py，不直接 git commit --amend（#303）"',
    "git commit -m x",
    "git log --oneline --grep 'git commit'",
]


def first120(why):
    return approvals._mask(why)


class CommitPolicyTest(unittest.TestCase):
    def setUp(self):
        self.pol = policy.load()

    def d(self, cmd, role="builder"):
        return policy.decide_command(self.pol, role, cmd, CTX, WT)

    def test_builder_may_run_commit_script(self):
        for cmd in ALLOWED:
            with self.subTest(cmd=cmd):
                self.assertEqual(self.d(cmd), ("allow", ""))

    def test_builder_raw_commit_denied_pointing_to_script(self):
        for cmd in RAW_COMMIT:
            with self.subTest(cmd=cmd):
                v, why = self.d(cmd)
                self.assertEqual(v, "deny", why)
                self.assertIn("commit_tdd.py", first120(why))
                self.assertIn("policy.default.toml", first120(why))

    def test_script_extra_args_or_env_prefix_denied(self):
        for cmd in SCRIPT_EXTRA:
            with self.subTest(cmd=cmd):
                v, why = self.d(cmd)
                self.assertEqual(v, "deny", why)
                self.assertIn("commit_tdd.py", first120(why))

    def test_non_writing_roles_may_not_run_script(self):
        for role in ("coordinator", "reviewer", "researcher"):
            with self.subTest(role=role):
                self.assertEqual(self.d(SCRIPT, role)[0], "deny")

    def test_lead_commits_and_mentions_unaffected(self):
        for cmd in MENTIONS:
            with self.subTest(cmd=cmd):
                self.assertEqual(self.d(cmd, "lead")[0], "allow")
        self.assertEqual(self.d("grep -rn 'git commit' herdr-tracks/skills")[0], "allow")


class PilotApprovalTest(unittest.TestCase):
    """Pilot 7 的截斷畫面走 approvals.handle：拒絕送 esc（不上報），依據保留腳本指引。"""

    def handle(self, cmd):
        h = FakeHerdr(CODEX_SCREEN.format(cmd=cmd))
        return approvals.handle(policy.load(), "builder", "codex", "i7-codex-builder", CTX, WT, h, None), h.keys()

    def test_truncated_multiline_commit_is_rejected_not_escalated(self):
        res, keys = self.handle(PILOT)
        self.assertEqual(res["action"], "rejected")
        self.assertEqual(keys, [("p9", "esc")])
        self.assertIn("commit_tdd.py", res["basis"])

    def test_script_is_approved(self):
        res, keys = self.handle(SCRIPT)
        self.assertEqual(res["action"], "approved")
        self.assertEqual(keys, [("p9", "y")])


if __name__ == "__main__":
    unittest.main()
