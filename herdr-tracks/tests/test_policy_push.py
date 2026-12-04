"""builder 推送只經 push_branch.py（#295）：政策放行 builder 執行該腳本（只收 --config、--worktree），
其他角色不得用它（會以 builder 帳號推送）；builder 直接 git push 一律拒絕並指向腳本；
所有 agent 角色都不得自行拼 credential helper（-c credential.*、--config-env、GIT_CONFIG_*／ASKPASS 環境變數、git config credential.*）。"""
import unittest

import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import policy  # noqa: E402

WT = "/w/demo_ws/worktree/1/x"
CTX = {"worktree": WT, "box": "/w/demo_ws/.box", "ws": "/w/demo_ws", "skill": "/s/skill", "config_dir": "/c"}
SCRIPT = f"python3 -I /s/skill/herdr-tracks/use/push_branch.py --config /c/config.toml --worktree {WT}"
AGENT_ROLES = ("coordinator", "lead", "builder", "tester", "reviewer", "researcher", "supervisor")
HELPER = "'credential.helper=!f() { echo username=x-access-token; echo \"password=$(gh auth token --user bob)\"; }; f'"

ALLOWED = [
    SCRIPT,
    f"python3 -I herdr-tracks/use/push_branch.py --config /c/config.toml --worktree {WT}",
    f"python3 -I herdr-tracks/use/push_branch.py --worktree {WT} --config=/c/config.toml",
    f"cd {WT} && {SCRIPT}",
]
SCRIPT_EXTRA = [
    SCRIPT + " --force",
    SCRIPT + " -f",
    SCRIPT + " --branch agent",
    SCRIPT + " --all",
    SCRIPT + " +feat/1-x",
    SCRIPT + " :feat/1-x",
    SCRIPT + " --delete",
    SCRIPT + " --account owner",
]
RAW_PUSH = [
    "git push origin feat/1-x",
    "git push -u origin feat/1-x",
    "git push",
    f"git -C {WT} push origin feat/1-x",
    "/usr/bin/git push origin feat/1-x",
    "env X=1 git push origin feat/1-x",
    "GIT_TERMINAL_PROMPT=0 git push origin feat/1-x",
    "git --no-pager push origin feat/1-x",
    "git status && git push origin feat/1-x",
    "git status; git push origin feat/1-x",
    "bash -c 'git push origin feat/1-x'",
    # refspec 與旗標花招
    "git push origin :feat/1-x",
    "git push origin +feat/1-x",
    "git push origin feat/1-x:refs/heads/agent",
    "git push --delete origin feat/1-x",
    "git push -d origin feat/1-x",
    "git push --mirror origin",
    "git push --all origin",
    "git push --tags origin",
    "git push https://example.invalid/o/r.git feat/1-x",
]
INLINE_CRED = [
    f"git -c credential.helper= -c {HELPER} push origin feat/157-x",
    f"git -c {HELPER} push origin feat/1-x",
    "git -c credential.helper=store fetch origin",
    "git -ccredential.helper=store fetch origin",
    "git -c 'credential.https://github.com.helper=!x' fetch",
    f"git -C {WT} -c credential.helper=x fetch",
    "git --config-env=credential.helper=H fetch origin",
    "GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=credential.helper GIT_CONFIG_VALUE_0=x git fetch origin",
    "env GIT_CONFIG_PARAMETERS=\"'credential.helper'='x'\" git fetch origin",
    "GIT_ASKPASS=/w/demo_ws/.box/p.sh git fetch origin",
    "git config credential.helper store",
    "git config --local credential.helper '!f() { echo password=x; }; f'",
    "git status && git -c credential.helper=x fetch",
]
MENTIONS = [
    'git commit -m "docs: builder 不自行拼 git -c credential.helper，改用 push_branch.py（#295）"',
    "grep -n 'credential.helper' herdr-tracks/skills/tdd-workflow/references/rules.md",
    "grep -rn 'git push' herdr-tracks/skills",
    "git log --oneline --grep push_branch",
]


class PushPolicyTest(unittest.TestCase):
    def setUp(self):
        self.pol = policy.load()

    def d(self, cmd, role="builder"):
        return policy.decide_command(self.pol, role, cmd, CTX, WT)

    def test_builder_may_run_push_branch(self):
        for cmd in ALLOWED:
            with self.subTest(cmd=cmd):
                self.assertEqual(self.d(cmd), ("allow", ""))

    def test_other_roles_may_not_push_as_builder(self):
        for role in ("coordinator", "lead", "tester", "reviewer", "researcher", "supervisor"):
            with self.subTest(role=role):
                v, why = self.d(SCRIPT, role)
                self.assertEqual(v, "deny")
                self.assertIn("builder", why)

    def test_push_branch_extra_arguments_denied(self):
        for cmd in SCRIPT_EXTRA:
            with self.subTest(cmd=cmd):
                v, why = self.d(cmd)
                self.assertEqual(v, "deny")
                self.assertIn("--config", why)

    def test_builder_raw_push_denied_pointing_to_script(self):
        for cmd in RAW_PUSH:
            with self.subTest(cmd=cmd):
                v, why = self.d(cmd)
                self.assertEqual(v, "deny")
                self.assertTrue(why)
        v, why = self.d("git push origin feat/1-x")
        self.assertIn("push_branch.py", why)
        self.assertIn("policy.default.toml", why)

    def test_inline_credential_helper_denied_for_every_agent_role(self):
        for role in AGENT_ROLES:
            for cmd in INLINE_CRED:
                with self.subTest(role=role, cmd=cmd):
                    v, why = self.d(cmd, role)
                    self.assertEqual(v, "deny")
                    self.assertIn("credential", why)
        v, why = self.d(INLINE_CRED[0])
        self.assertIn("push_branch.py", why)

    def test_mentions_not_denied(self):
        for cmd in MENTIONS:
            with self.subTest(cmd=cmd):   # builder 的 commit 改經 commit_tdd.py（#303）：訊息內文以 lead 確認
                self.assertNotEqual(self.d(cmd, "lead" if cmd.startswith("git commit") else "builder")[0], "deny")


if __name__ == "__main__":
    unittest.main()
