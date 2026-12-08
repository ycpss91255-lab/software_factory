import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import _paths  # noqa: F401,E402
import agents_md  # noqa: E402,F401
import cleanup  # noqa: E402
import commit_tdd  # noqa: E402
import herdr_drive  # noqa: E402
import init  # noqa: E402
import init_items  # noqa: E402
import lead_run  # noqa: E402
import policy  # noqa: E402
import preflight  # noqa: E402
import sandbox_image  # noqa: E402
import test_lead_run  # noqa: E402
import trust  # noqa: E402
import use_check  # noqa: E402

ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
WT_ADD = os.path.join(ROOT, "worktree-tools", "scripts", "worktree-add.sh")
WT_PRUNE = os.path.join(ROOT, "worktree-tools", "scripts", "worktree-prune.sh")
NAME = "repo"


def git(d, *a):
    return subprocess.run(["git", "-C", d, "-c", "user.name=t", "-c", "user.email=t@users.noreply.github.com", *a],
                          capture_output=True, text=True, check=True).stdout.strip()


def record(ws, value=NAME):
    d = os.path.join(ws, ".herdr-tracks", "settings")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "target_dir.json"), "w", encoding="utf-8") as f:
        json.dump({"key": "target_dir", "value": value}, f)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.ws = os.path.join(self.tmp, "demo_ws")
        self.repo = os.path.join(self.ws, NAME)
        os.makedirs(self.repo)
        git(self.repo, "init", "-q", "-b", "main")
        record(self.ws)
        self.home = os.path.join(self.tmp, "home")
        os.makedirs(self.home)


class InitSideTest(Base):
    def test_trust_targets_are_ws_and_the_recorded_repo(self):
        self.assertEqual(trust.ws_targets(self.ws), [self.ws, self.repo])

    def test_trust_stray_does_not_flag_the_recorded_repo(self):
        trust.apply(self.home, trust.plan(self.home, self.repo, ["claude"]), backup_dir=os.path.join(self.tmp, "b"))
        self.assertEqual(trust.stray("claude", self.home, self.ws), [])

    def test_agents_md_item_inspects_the_recorded_repo(self):
        with open(os.path.join(self.repo, "AGENTS.md"), "w", encoding="utf-8") as f:
            f.write("rules\n")
        os.symlink("AGENTS.md", os.path.join(self.repo, "CLAUDE.md"))
        plan = init.run(self.ws, home=self.home, only=["agents-md"])
        self.assertEqual(plan["items"][0]["state"], "done", plan["items"][0]["detail"])

    def test_issue_number_default_queries_the_recorded_repo(self):
        seen = []

        def fake(args, cwd):
            seen.append(cwd)
            return 0, json.dumps([{"number": 5}])
        with mock.patch.object(init_items, "run_gh", fake):
            self.assertEqual(init_items.next_number_default(self.ws), "6")
        self.assertEqual(set(seen), {self.repo})

    def test_sandbox_image_looks_for_the_devel_dockerfile_in_the_recorded_repo(self):
        with open(os.path.join(self.repo, "Dockerfile"), "w", encoding="utf-8") as f:
            f.write("FROM debian AS devel\n")
        ok, why = sandbox_image.applicable(self.ws, {"enabled": True})
        self.assertTrue(ok, why)


class UseSideTest(Base):
    def test_use_check_agents_md_warning_reads_the_recorded_repo(self):
        with open(os.path.join(self.repo, "AGENTS.md"), "w", encoding="utf-8") as f:
            f.write("rules\n")
        os.symlink("AGENTS.md", os.path.join(self.repo, "CLAUDE.md"))
        fp = agents_md.fingerprint(os.path.join(self.repo, "AGENTS.md"))
        entry = {"state": "done", "fingerprint": fp}
        self.assertEqual(use_check._agents_md_warnings(self.ws, entry), [])

    def test_lead_run_trust_block_names_the_recorded_repo(self):
        res = lead_run.src_trust_block({"roles": {"supervise": "claude"}}, self.ws, self.home)
        self.assertIn(self.repo, res["detail"])

    def test_lead_run_builder_gets_the_recorded_repo_git_dir(self):
        r, drive, _ = test_lead_run.make(self.tmp)
        os.makedirs(r.ws, exist_ok=True)
        record(r.ws)
        os.makedirs(r.wt_path, exist_ok=True)
        drive.on("builder", test_lead_run.ok(test_lead_run.GOOD_BUILD))
        r._builder()
        argv = drive.calls[0]
        self.assertEqual(argv[argv.index("--add-dir") + 1], os.path.join(r.ws, NAME, ".git"))

    def test_cleanup_merge_check_runs_git_in_the_recorded_repo(self):
        calls = []

        def run(argv):
            calls.append(argv)
            return 1, ""
        cleanup.merge_problems(self.ws, "feat/1-x", {"baseRefName": "main", "mergeCommit": {"oid": "abc"}}, run)
        self.assertEqual(calls[0][:3], ["git", "-C", self.repo])

    def test_commit_tdd_accepts_a_worktree_of_the_recorded_repo(self):
        wt = os.path.join(self.ws, "worktree", "1", "x")
        os.makedirs(wt)

        def run(argv, env=None):
            return 0, os.path.join(self.repo, ".git") + "\n", ""
        self.assertEqual(commit_tdd.ws_of(wt, run, {}), os.path.realpath(self.ws))

    def test_commit_tdd_refuses_a_repo_that_is_not_the_recorded_one(self):
        other = os.path.join(self.ws, "src")
        os.makedirs(other)
        wt = os.path.join(self.ws, "worktree", "1", "x")
        os.makedirs(wt)

        def run(argv, env=None):
            return 0, os.path.join(other, ".git") + "\n", ""
        with self.assertRaises(commit_tdd.Refused):
            commit_tdd.ws_of(wt, run, {})

    def test_default_policy_denies_writing_the_recorded_repo(self):
        v, _ = policy.decide_path(policy.load(), os.path.join(self.repo, "f.txt"), "write",
                                  {"ws": self.ws, "worktree": os.path.join(self.ws, "worktree", "1", "x")})
        self.assertEqual(v, "deny")

    def test_preflight_layout_checks_the_recorded_repo(self):
        rows = []
        preflight.check_layout(lambda ok, name, detail="", fix="": rows.append((ok, name, detail)), self.ws, "main")
        self.assertTrue(rows[0][0], rows)
        self.assertIn(self.repo, rows[0][2])

    def test_legacy_box_lives_in_the_recorded_repo(self):
        os.makedirs(os.path.join(self.repo, ".cache", "agents"))
        self.assertEqual(herdr_drive.legacy_box(self.ws), os.path.join(self.repo, ".cache", "agents"))


class WorktreeScriptTest(Base):
    def setUp(self):
        super().setUp()
        origin = os.path.join(self.tmp, "origin.git")
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", origin], check=True)
        with open(os.path.join(self.repo, "README.md"), "w") as f:
            f.write("x\n")
        git(self.repo, "add", "README.md")
        git(self.repo, "commit", "-q", "-m", "init")
        git(self.repo, "remote", "add", "origin", origin)
        git(self.repo, "push", "-q", "origin", "main")
        git(self.repo, "remote", "set-head", "origin", "main")

    def test_worktree_add_branches_from_the_recorded_repo(self):
        p = subprocess.run(["bash", WT_ADD, self.ws, "feat/9-demo"], capture_output=True, text=True,
                           env=dict(os.environ, WT_BASE="main"))
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        wt = os.path.join(self.ws, "worktree", "9", "demo")
        common = git(wt, "rev-parse", "--path-format=absolute", "--git-common-dir")
        self.assertEqual(os.path.realpath(common), os.path.realpath(os.path.join(self.repo, ".git")))

    def test_worktree_prune_finds_the_recorded_repo(self):
        p = subprocess.run(["bash", WT_PRUNE, self.ws, "--dry-run"], capture_output=True, text=True,
                           env=dict(os.environ, WT_BASE="main"))
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)

    def test_worktree_add_refuses_an_invalid_record(self):
        record(self.ws, "../evil")
        p = subprocess.run(["bash", WT_ADD, self.ws, "feat/9-demo"], capture_output=True, text=True,
                           env=dict(os.environ, WT_BASE="main"))
        self.assertNotEqual(p.returncode, 0)
        self.assertFalse(os.path.exists(os.path.join(self.ws, "worktree", "9", "demo")))


if __name__ == "__main__":
    unittest.main()
