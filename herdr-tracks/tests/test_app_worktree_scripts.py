import json
import os
import subprocess
import sys
import unittest

from init_helpers import WsCase, complete_marker, fake_gh_env, init

import trust

APP = os.path.join(".herdr-tracks", "app")
CFG = ('[roles]\ncoding="codex"\nsupervise="claude"\nreview="claude"\ntriage="claude"\nresearch="agy"\n'
       '[forge]\nrepo="o/r"\n[forge.accounts]\nadmin="adm"\nlead="led"\nbuilder="bld"\ntest_writer="tw"\n'
       'acceptance="acc"\nfinal_reviewer="fin"\nreviewer="rev"\n')
WALK = """
import json, os, subprocess, sys
app, ws, cfg = sys.argv[1:4]
sys.path.insert(0, os.path.join(app, "use"))
import lead_run
seen = {}
def walk(r, user):
    try:
        r.ensure_worktree()
        seen["error"] = ""
    except lead_run.DriveFailed as e:
        seen["error"] = str(e)
    seen["made"] = os.path.isfile(os.path.join(r.wt_path, "README"))
    seen["prune"] = r.sh(["bash", r.prune, r.ws, "--branch", r.branch], timeout=60)
    seen["left"] = os.path.exists(r.wt_path)
    return {}
lead_run.plan = walk
sys.stdout = sys.stderr
rc = lead_run.main(["--config", cfg, "--issue", "7", "--slug", "demo", "--ws", ws, "--cwd", ws, "--base", "main", "--dry-run"])
sys.__stdout__.write(json.dumps(dict(seen, rc=rc)))
"""


class AppCase(WsCase):
    def setUp(self):
        super().setUp()
        env = {k: v for k, v in fake_gh_env(self.tmp).items()
               if not k.startswith(("HERDR_", "GH_", "GITHUB_", "GIT_", "WT_")) and k != "TRUST_PY"}
        self.env = dict(env, HOME=self.home, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull,
                        GIT_TERMINAL_PROMPT="0", PYTHONDONTWRITEBYTECODE="1",
                        GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@users.noreply.github.com",
                        GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@users.noreply.github.com")
        remote = os.path.join(self.tmp, "remote.git")
        self.src = os.path.join(self.ws, "src")
        self.sh("git", "init", "-q", "--bare", "-b", "main", remote)
        self.sh("git", "clone", "-q", remote, self.src)
        self.sh("git", "checkout", "-q", "-B", "main", cwd=self.src)
        with open(os.path.join(self.src, "README"), "w", encoding="utf-8") as f:
            f.write("x\n")
        self.sh("git", "add", "README", cwd=self.src)
        self.sh("git", "commit", "-q", "-m", "init", cwd=self.src)
        self.sh("git", "push", "-q", "-u", "origin", "main", cwd=self.src)
        self.sh("git", "remote", "set-head", "origin", "main", cwd=self.src)
        self.install()
        complete_marker(self.ws, home=self.home)
        self.cfg = os.path.join(self.tmp, "config.toml")
        self.write_config()

    def write_config(self, extra=""):
        with open(self.cfg, "w", encoding="utf-8") as f:
            f.write(CFG + extra)

    def install(self):
        plan = init.run(self.ws, home=self.home, only=["ws-harness"], dry_run=False, consent=True)
        self.assertEqual([i["state"] for i in plan["items"] if i["name"] == "ws-harness"], ["done"], plan)

    def app(self, *parts):
        return os.path.join(self.ws, APP, *parts)

    def sh(self, *argv, cwd=None, check=True):
        p = subprocess.run(argv, cwd=cwd or self.tmp, env=self.env, capture_output=True, text=True, timeout=60)
        if check:
            self.assertEqual(p.returncode, 0, p.stderr)
        return p

    def walk(self):
        p = self.sh(sys.executable, "-I", "-c", WALK, self.app(), self.ws, self.cfg)
        return json.loads(p.stdout)


class LeadRunWorktreeFromAppTest(AppCase):
    def test_installed_lead_run_creates_and_prunes_a_worktree_with_its_defaults(self):
        res = self.walk()
        self.assertEqual((res["rc"], res["error"]), (0, ""))
        self.assertTrue(res["made"], res)
        self.assertEqual(res["prune"][0], 0, res)
        self.assertFalse(res["left"], res)


class ExecutableBitTest(AppCase):
    def setUp(self):
        super().setUp()
        self.add = self.app("worktree-tools", "scripts", "worktree-add.sh")

    def use_check(self):
        p = self.sh(sys.executable, "-I", self.app("use", "use_check.py"), "--ws", self.ws, "--config", self.cfg, check=False)
        return json.loads(p.stdout)

    def test_fresh_install_is_not_outdated(self):
        res = self.use_check()
        self.assertEqual((res["outdated"], res["blocked"]), (False, False))
        self.assertEqual(len(res["warnings"]), 1)
        self.assertIn("space", res["warnings"][0].lower())

        settings = os.path.join(self.ws, ".herdr-tracks", "settings")
        os.makedirs(settings, exist_ok=True)
        with open(os.path.join(settings, "herdr_space.json"), "w", encoding="utf-8") as f:
            json.dump({"key": "herdr_space", "value": "demo_ws"}, f)
        herdr = os.path.join(self.tmp, "herdr")
        with open(herdr, "w", encoding="utf-8") as f:
            f.write('#!/bin/sh\n[ "$*" = "workspace list" ] || exit 1\n')
            f.write("""echo '{"result":{"workspaces":[{"workspace_id":"w7","label":"demo_ws"}]}}'\n""")
        os.chmod(herdr, 0o700)
        self.env["PATH"] = self.tmp + os.pathsep + self.env["PATH"]
        res = self.use_check()
        self.assertEqual((res["outdated"], res["warnings"]), (False, []))

    def test_script_without_the_executable_bit_is_outdated_and_named(self):
        os.chmod(self.add, 0o600)
        res = self.use_check()
        self.assertTrue(res["outdated"], res)
        self.assertIn("worktree-add.sh", " ".join(res["warnings"]))

    def test_rerunning_init_restores_the_executable_bit(self):
        os.chmod(self.add, 0o600)
        self.install()
        self.assertTrue(os.access(self.add, os.X_OK))
        self.assertEqual(self.walk()["error"], "")

    def test_missing_script_is_outdated_and_rerunning_init_restores_it(self):
        os.remove(self.add)
        res = self.use_check()
        self.assertTrue(res["outdated"], res)
        self.assertIn("worktree-add.sh", " ".join(res["warnings"]))
        self.install()
        self.assertEqual(self.walk()["error"], "")


class WorktreeTrustFromAppTest(AppCase):
    def test_installed_worktree_add_records_trust_with_the_installed_trust_tool(self):
        self.write_config(f'[workspace]\nws_dir="{self.ws}"\n[trust]\nauto_worktrees=true\nkinds=["agy"]\n')
        add = self.app("worktree-tools", "scripts", "worktree-add.sh")
        p = self.sh("env", f"HERDR_TRACKS_CONFIG={self.cfg}", add, self.ws, "feat/7-demo")
        target = os.path.join(self.ws, "worktree", "7", "demo")
        self.assertEqual(trust.state("agy", self.home, target, strict=True), "trusted", p.stderr)


if __name__ == "__main__":
    unittest.main()
