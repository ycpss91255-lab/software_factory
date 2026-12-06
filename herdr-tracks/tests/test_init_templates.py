"""init 建立模板（#228）：預設唯讀；--apply 才寫入，只寫缺少的檔，已存在不覆蓋、只列差異；
寫入目標是工作分支（另建 worktree），不改預設分支，也不 commit 或 push。以臨時 git repo 測試，不連 GitHub。"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(__file__)
TOOL = os.path.join(HERE, "..", "init", "init_templates.py")
TPL = os.path.join(HERE, "..", "..", ".agents", "skills", "tdd-workflow-init", "templates", "github")


def sh(*cmd, cwd=None):
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


def git(d, *a):
    return sh("git", "-C", d, "-c", "user.name=t", "-c", "user.email=t@users.noreply.github.com", *a)


def tpl_files():
    out = []
    for root, _, names in os.walk(TPL):
        for n in names:
            out.append(os.path.relpath(os.path.join(root, n), TPL).replace(os.sep, "/"))
    return sorted(out)


class InitTemplatesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        origin = os.path.join(self.tmp, "origin.git")
        sh("git", "init", "-q", "--bare", "-b", "main", origin)
        self.ws = os.path.join(self.tmp, "demo_ws")
        os.makedirs(self.ws)
        self.src = os.path.join(self.ws, "src")
        sh("git", "clone", "-q", origin, self.src)
        open(os.path.join(self.src, "README.md"), "w").write("x\n")
        git(self.src, "checkout", "-q", "-b", "main")
        git(self.src, "add", "README.md")
        git(self.src, "commit", "-q", "-m", "init")
        git(self.src, "push", "-q", "origin", "main")
        sh("git", "-C", self.src, "remote", "set-head", "origin", "main")
        self.origin = origin

    def run_tool(self, *args, expect=0):
        p = subprocess.run([sys.executable, "-I", TOOL, "--target", self.src, *args], capture_output=True, text=True)
        self.assertEqual(p.returncode, expect, p.stdout + p.stderr)
        return p.stdout + p.stderr

    def tip(self, ref="main"):
        return git(self.src, "rev-parse", ref)

    def branches(self):
        return sorted(git(self.src, "branch", "--format=%(refname:short)").split())

    def test_source_templates_are_present(self):
        self.assertIn("ISSUE_TEMPLATE/01-feature.yml", tpl_files())
        self.assertIn("pull_request_template.md", tpl_files())

    def test_dry_run_is_default_and_writes_nothing(self):
        before = (self.tip(), self.branches(), git(self.src, "worktree", "list"))
        out = self.run_tool()
        self.assertEqual((self.tip(), self.branches(), git(self.src, "worktree", "list")), before)
        self.assertFalse(os.path.exists(os.path.join(self.src, ".github")))
        self.assertFalse(os.path.exists(os.path.join(self.ws, "worktree")))
        for f in tpl_files():
            self.assertIn(f, out)
        self.assertIn("--apply", out)

    def test_json_plan_lists_status_per_file(self):
        plan = json.loads(self.run_tool("--json"))
        self.assertEqual(plan["applied"], False)
        self.assertEqual(sorted(x["path"] for x in plan["files"]), tpl_files())
        self.assertTrue(all(x["status"] == "missing" for x in plan["files"]))

    def test_apply_writes_missing_files_in_a_work_branch_worktree(self):
        main_tip = self.tip()
        plan = json.loads(self.run_tool("--apply", "--json"))
        self.assertTrue(plan["applied"])
        wt = plan["worktree"]
        self.assertEqual(wt, os.path.join(self.ws, "worktree", "init", "herdr-tracks-templates"))   # 沒有 issue：第一層用途名 init（#238）
        self.assertNotEqual(plan["branch"], "main")
        for f in tpl_files():
            self.assertTrue(os.path.isfile(os.path.join(wt, ".github", f)), f)
        # 預設分支與 src 工作樹完全沒動；沒有 commit、沒有 push
        self.assertEqual(self.tip(), main_tip)
        self.assertFalse(os.path.exists(os.path.join(self.src, ".github")))
        self.assertEqual(git(wt, "rev-parse", "HEAD"), main_tip)
        self.assertEqual(sh("git", "-C", self.origin, "branch", "--format=%(refname:short)"), "main")
        self.assertIn("git add", plan["next_steps"])
        self.assertIn("PR", plan["next_steps"])

    def test_existing_files_are_never_overwritten_and_differences_are_listed(self):
        gh = os.path.join(self.src, ".github")
        os.makedirs(gh)
        mine = "我自己的 PR 範本\n"
        open(os.path.join(gh, "pull_request_template.md"), "w").write(mine)
        os.makedirs(os.path.join(gh, "ISSUE_TEMPLATE"))
        shutil.copy(os.path.join(TPL, "ISSUE_TEMPLATE", "config.yml"), os.path.join(gh, "ISSUE_TEMPLATE", "config.yml"))
        git(self.src, "add", ".github")
        git(self.src, "commit", "-q", "-m", "templates")
        git(self.src, "push", "-q", "origin", "main")
        plan = json.loads(self.run_tool("--apply", "--json"))
        by = {x["path"]: x for x in plan["files"]}
        self.assertEqual(by["pull_request_template.md"]["status"], "differs")
        self.assertIn("我自己的 PR 範本", by["pull_request_template.md"]["diff"])
        self.assertEqual(by["ISSUE_TEMPLATE/config.yml"]["status"], "identical")
        self.assertEqual(by["ISSUE_TEMPLATE/01-feature.yml"]["status"], "created")
        wt = plan["worktree"]
        self.assertEqual(open(os.path.join(wt, ".github", "pull_request_template.md")).read(), mine)

    def test_refuses_to_write_to_the_default_branch(self):
        out = self.run_tool("--apply", "--branch", "main", expect=2)
        self.assertIn("default branch", out)
        self.assertFalse(os.path.exists(os.path.join(self.src, ".github")))

    def test_on_a_work_branch_writes_in_place_without_new_worktree(self):
        git(self.src, "checkout", "-q", "-b", "chore/mine")
        plan = json.loads(self.run_tool("--apply", "--json"))
        self.assertEqual(plan["worktree"], self.src)
        self.assertEqual(plan["branch"], "chore/mine")
        self.assertTrue(os.path.isfile(os.path.join(self.src, ".github", "pull_request_template.md")))
        self.assertEqual(git(self.src, "rev-parse", "main"), self.tip("main"))
        self.assertFalse(os.path.exists(os.path.join(self.ws, "worktree")))

    def test_existing_branch_name_is_an_error_not_a_reuse(self):
        git(self.src, "branch", "chore/herdr-tracks-templates")
        out = self.run_tool("--apply", expect=2)
        self.assertIn("already exists", out)

    def test_not_a_git_repo_is_an_error(self):
        p = subprocess.run([sys.executable, "-I", TOOL, "--target", self.tmp], capture_output=True, text=True)
        self.assertEqual(p.returncode, 2)


if __name__ == "__main__":
    unittest.main()
