"""approve_cmd 帶入生效政策（#311）：設定檔 [policy] file 指定自訂政策時，核准指令要帶 --policy，
且 approvals.py 依那份政策判定；路徑含空白、相對路徑、~ 都要正確。全部以假設定與假 herdr 測試。"""
import io
import os
import shlex
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout

HERE = os.path.dirname(__file__)
import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import approvals  # noqa: E402
import lead_run  # noqa: E402
import policy  # noqa: E402
import test_lead_run  # noqa: E402
from init_helpers import complete_marker  # noqa: E402
from test_approvals import CODEX_SCREEN, FakeHerdr  # noqa: E402
from test_box_default_ws import CFG  # noqa: E402

CUSTOM_DENY = ("\n[[commands.deny]]\npattern = '^git\\s+status\\b'\n"
               "reason = \"custom-311: git status denied by custom policy\"\n")


def write_custom_policy(path):
    with open(policy.DEFAULT, encoding="utf-8") as f:
        text = f.read()
    with open(path, "w", encoding="utf-8") as f:
        f.write(text + CUSTOM_DENY)


def policy_arg(cmd):
    argv = shlex.split(cmd)
    return argv[argv.index("--policy") + 1] if "--policy" in argv else None


class ConfigFileTest(unittest.TestCase):
    def test_absent_means_default(self):
        self.assertIsNone(policy.config_file({}))
        self.assertIsNone(policy.config_file({"policy": {}}))

    def test_relative_path_is_made_absolute_against_cwd(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        old = os.getcwd()
        os.chdir(tmp)
        self.addCleanup(os.chdir, old)
        got = policy.config_file({"policy": {"file": "my dir/p.toml"}})
        self.assertEqual(got, os.path.join(os.path.realpath(tmp), "my dir", "p.toml"))

    def test_tilde_is_expanded(self):
        got = policy.config_file({"policy": {"file": "~/p.toml"}})
        self.assertEqual(got, os.path.join(os.path.expanduser("~"), "p.toml"))


class ApproveCmdPolicyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_no_custom_policy_no_flag(self):
        r, _, _ = test_lead_run.make(self.tmp)
        self.assertIsNone(policy_arg(r.approve_cmd(r.builder_name(), "codex", "coding")))

    def test_custom_policy_with_space_is_passed_and_quoted(self):
        pf = os.path.join(self.tmp, "my policies", "p.toml")
        r, _, _ = test_lead_run.make(self.tmp, policy_file=pf)
        self.assertEqual(policy_arg(r.approve_cmd(r.builder_name(), "codex", "coding")), pf)

    def run_approve(self, pf):
        os.makedirs(os.path.dirname(pf), exist_ok=True)
        write_custom_policy(pf)
        r, _, _ = test_lead_run.make(self.tmp, policy_file=pf)
        argv = shlex.split(r.approve_cmd("i7-codex-builder", "codex", "coding"))
        herdr = FakeHerdr(CODEX_SCREEN.format(cmd="git status"))
        with redirect_stdout(io.StringIO()):
            rc = approvals.main(argv[3:], herdr=herdr)
        return rc, herdr

    def test_verdict_follows_custom_policy(self):
        rc, herdr = self.run_approve(os.path.join(self.tmp, "my policies", "p.toml"))
        self.assertEqual(rc, 2)                       # 自訂政策拒絕 git status（預設政策會批准）
        self.assertEqual(herdr.keys(), [("p9", "esc")])

    def test_default_policy_approves_same_command(self):
        r, _, _ = test_lead_run.make(self.tmp)
        argv = shlex.split(r.approve_cmd("i7-codex-builder", "codex", "coding"))
        herdr = FakeHerdr(CODEX_SCREEN.format(cmd="git status"))
        with redirect_stdout(io.StringIO()):
            self.assertEqual(approvals.main(argv[3:], herdr=herdr), 0)


class MainWiringTest(unittest.TestCase):
    """lead_run.main 把設定檔 [policy] file 傳給 Runner；相對路徑以執行時的目錄解析成絕對路徑（與預檢相同）。"""

    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.ws = os.path.join(self.tmp, "p_ws")
        self.src = os.path.join(self.ws, "src")
        os.makedirs(self.src)

    def runner_for(self, policy_line):
        cfg = os.path.join(self.tmp, "c.toml")
        with open(cfg, "w", encoding="utf-8") as f:
            f.write(CFG + policy_line)
        captured = {}
        orig = lead_run.Runner

        class Spy(orig):
            def __init__(s, *a, **k):
                super().__init__(*a, **k)
                captured["r"] = s
        lead_run.Runner = Spy
        old = os.getcwd()
        os.chdir(self.tmp)
        try:
            with redirect_stdout(io.StringIO()):
                complete_marker(self.ws)
                rc = lead_run.main(["--config", cfg, "--issue", "7", "--slug", "demo", "--ws", self.ws,
                                    "--cwd", self.src, "--dry-run"])
        finally:
            lead_run.Runner = orig
            os.chdir(old)
        self.assertEqual(rc, 0)
        r = captured["r"]
        return policy_arg(r.approve_cmd(r.builder_name(), "codex", "coding"))

    def test_relative_custom_policy_with_space(self):
        got = self.runner_for('[policy]\nfile = "my policies/p.toml"\n')
        self.assertEqual(got, os.path.join(self.tmp, "my policies", "p.toml"))

    def test_no_policy_section(self):
        self.assertIsNone(self.runner_for(""))


if __name__ == "__main__":
    unittest.main()
