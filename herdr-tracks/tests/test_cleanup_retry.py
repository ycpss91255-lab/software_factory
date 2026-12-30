import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

import _paths  # noqa: F401
import lead_io
from test_lead_run import make


ROOT = Path(__file__).resolve().parents[2]
PRUNE = ROOT / "worktree-tools/scripts/worktree-prune.sh"
OLD = "feat/7-demo"
NEW = OLD + "-r2"


class RetryCleanupTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws = Path(tmp.name)
        self.src = self.ws / "src"
        self.src.mkdir()
        self.old = self.ws / "worktree/7/demo"
        self.new = self.old.with_name("demo-r2")
        self.env = dict(os.environ, PATH=f"{self.ws}:{os.environ['PATH']}", WT_BASE="agent",
                        OLD_STATE="CLOSED", GIT_CONFIG_GLOBAL=os.devnull)
        self.git("init", "-b", "agent")
        self.git("config", "user.name", "Fixture")
        self.git("config", "user.email", "fixture@example.test")
        self.git("commit", "--allow-empty", "-m", "base")
        self.env["BASE"] = self.git("rev-parse", "HEAD")
        self.git("clone", "--bare", ".", "../remote.git")
        self.git("remote", "add", "origin", str(self.ws / "remote.git"))
        for name, script in {
            "herdr": """echo '{"result":{"tabs":[],"agents":[]}}'""",
            "gh": """
case "$1 $2" in
  "auth token") echo fixture ;;
  "issue view") echo '{"state":"CLOSED","comments":[{"body":"<!-- herdr-tracks:ignore-pr:11 -->"}]}' ;;
  "pr view"|"pr list")
    case "$*" in
      "pr view 12 "*) echo "{\\"number\\":12,\\"state\\":\\"MERGED\\",\\"baseRefName\\":\\"agent\\",\\"headRefName\\":\\"feat/7-demo-r2\\",\\"headRefOid\\":\\"$BASE\\",\\"mergeCommit\\":{\\"oid\\":\\"$BASE\\"}}" ;;
      *)
        row="{\\"number\\":11,\\"state\\":\\"$OLD_STATE\\",\\"headRefName\\":\\"feat/7-demo\\",\\"baseRefName\\":\\"agent\\",\\"headRefOid\\":\\"$TIP\\",\\"mergedAt\\":null}"
        if [ "$2" = list ]; then echo "[$row]"; else echo "$row"; fi ;;
    esac ;;
  *) exit 1 ;;
esac""",
        }.items():
            path = self.ws / name
            path.write_text("#!/bin/sh\n" + script)
            path.chmod(0o700)

    def git(self, *args):
        return subprocess.check_output(["git", "-C", self.src, *args], env=self.env,
                                       stderr=subprocess.PIPE, text=True).strip()

    def retry(self):
        self.git("worktree", "add", "-b", OLD, self.old)
        self.git("-C", self.old, "commit", "--allow-empty", "-m", "old")
        self.env["TIP"] = self.git("rev-parse", OLD)
        self.git("-C", self.old, "push", "origin", OLD)
        self.git("worktree", "add", "-b", NEW, self.new)

    def test_merged_retry_finishes_once_and_leaves_other_issue(self):
        self.retry()
        other = self.ws / "worktree/8/demo"
        self.git("worktree", "add", "-b", "feat/8-demo", other)
        runner, _, _ = make(str(self.ws), ws=str(self.ws), slug="demo-r2",
                            ignore_prs=[11], prune=str(PRUNE))
        runner.ctx["pr"] = 12
        runner.agents_closed = True

        def run(argv, timeout):
            p = subprocess.run(argv, env=self.env, text=True, capture_output=True, timeout=timeout)
            return p.returncode, p.stdout or p.stderr

        runner.sh = run
        try:
            runner.cleanup(7)
        except lead_io.RequestError as error:
            self.fail(str(error))
        self.assertFalse(self.old.exists())
        self.assertFalse(self.new.exists())
        self.assertTrue((other / ".git").exists())

    def cleanup(self, *options):
        p = subprocess.run(["python3", "-I", ROOT / "herdr-tracks/use/cleanup.py",
                            "--issue", "7", "--pr", "12", "--repo", "o/r", "--gh-user", "lead",
                            "--ws", self.ws, "--branch", NEW, "--prune", PRUNE,
                            "--execute", "--phase", "rest", *options],
                           env=self.env, capture_output=True, text=True, check=False)
        return p.returncode, json.loads(p.stdout)["results"]

    def check_retained(self, reason):
        rc, results = self.cleanup()
        self.assertEqual(rc, 1)
        self.assertTrue((self.old / ".git").exists())
        self.assertFalse(self.new.exists())
        failures = [r["output"] for r in results if r["status"] == "failed"]
        self.assertTrue(any("worktree/7/demo" in line and re.search(reason, line)
                            for line in failures), failures)

    def test_dirty_old_tree(self):
        self.retry()
        (self.old / "draft").write_text("work")
        self.check_retained("未提交|未追蹤|不乾淨")
        self.assertEqual((self.old / "draft").read_text(), "work")

    def test_unpushed_old_tip(self):
        self.retry()
        self.git("-C", self.old, "commit", "--allow-empty", "-m", "local")
        tip = self.git("rev-parse", OLD)
        self.check_retained("遠端|未推送")
        self.assertEqual(self.git("rev-parse", OLD), tip)

    def test_open_old_pr(self):
        self.retry()
        self.env["OLD_STATE"] = "OPEN"
        self.check_retained("OPEN|未關閉|開啟|未關聯|仍開")

    def test_rerun_removes_old_tree_once_it_is_clean(self):
        self.retry()
        draft = self.old / "draft"
        draft.write_text("work")
        rc, results = self.cleanup()
        self.assertEqual(rc, 1, results)
        self.assertFalse(self.new.exists())
        rc, results = self.cleanup()
        self.assertEqual(rc, 1, results)
        self.assertEqual(draft.read_text(), "work")
        draft.unlink()
        rc, results = self.cleanup()
        self.assertEqual(rc, 0, results)
        self.assertFalse(self.old.exists())

    def test_retry_only_succeeds_when_branch_is_also_gone(self):
        self.git("branch", NEW)
        rc, results = self.cleanup()
        self.assertEqual(rc, 1)
        self.assertTrue(any(r["kind"] == "worktree" and r["status"] == "failed" for r in results))
        self.assertEqual(self.git("rev-parse", NEW), self.env["BASE"])
        self.git("branch", "-d", NEW)
        box = self.ws / ".box"
        box.mkdir(exist_ok=True)
        layout = box / "team-7.layout.json"
        layout.write_text("{}")
        trust = self.ws / "trust.py"
        trust.write_text("import sys\nprint(sys.argv[sys.argv.index('--path') + 1])\n")
        rc, results = self.cleanup("--box", box, "--trust-script", trust)
        self.assertEqual(rc, 0, results)
        self.assertTrue(any(r["kind"] == "trust" and r["status"] == "done"
                            and str(self.new) in r["output"] for r in results))
        self.assertFalse(layout.exists())
