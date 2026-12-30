import json
import os
from pathlib import Path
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
        self.git("-C", "../remote.git", "fetch", str(self.src), f"{OLD}:refs/heads/{OLD}")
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
