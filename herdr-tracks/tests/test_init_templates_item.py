"""init 的模板項目（#250）：issue 表單與 PR 模板經 PR 進 repo（沿用 init_templates，不 commit、不 push），
是唯一寫進 repo 的項目；src 的預設分支不被動到，重跑冪等（分支已建立不當作缺少）。以臨時 git repo 測試。"""
import os
import subprocess
import unittest

from init_helpers import WsCase, init, snapshot

NAME = "issue-pr-templates"
BRANCH = "chore/herdr-tracks-templates"


def sh(*cmd):
    return subprocess.run(cmd, capture_output=True, text=True, check=True).stdout.strip()


def git(d, *a):
    return sh("git", "-C", d, "-c", "user.name=t", "-c", "user.email=t@users.noreply.github.com", *a)


def row(plan):
    return [i for i in plan["items"] if i["name"] == NAME][0]


class TemplatesItemTest(WsCase):
    def setUp(self):
        super().setUp()
        origin = os.path.join(self.tmp, "origin.git")
        sh("git", "init", "-q", "--bare", "-b", "main", origin)
        self.src = os.path.join(self.ws, "src")
        sh("git", "clone", "-q", origin, self.src)
        with open(os.path.join(self.src, "README.md"), "w") as f:
            f.write("x\n")
        git(self.src, "checkout", "-q", "-b", "main")
        git(self.src, "add", "README.md")
        git(self.src, "commit", "-q", "-m", "init")
        git(self.src, "push", "-q", "origin", "main")
        sh("git", "-C", self.src, "remote", "set-head", "origin", "main")
        self.wt = os.path.join(self.ws, "worktree", "init", "herdr-tracks-templates")   # 沒有 issue：第一層用途名 init（#238）

    def go(self, **kw):
        return init.run(self.ws, home=self.home, only=[NAME], **kw)

    def test_is_registered_and_is_the_only_item_that_writes_the_repo(self):
        self.assertIn(NAME, [i.name for i in init.items()])
        self.assertEqual([i.name for i in init.items() if i.writes_repo], [NAME])

    def test_dry_run_reports_missing_and_creates_no_branch_or_worktree(self):
        before = snapshot(self.tmp)
        branches = git(self.src, "branch", "--format=%(refname:short)")
        plan = self.go()
        self.assertEqual(snapshot(self.tmp), before)
        self.assertEqual(git(self.src, "branch", "--format=%(refname:short)"), branches)
        self.assertEqual(row(plan)["state"], "missing")

    def test_apply_writes_only_under_github_in_a_work_branch_and_leaves_default_branch_alone(self):
        tip = git(self.src, "rev-parse", "main")
        plan = self.go(dry_run=False, consent=True)
        self.assertEqual(row(plan)["state"], "done")
        self.assertIn(BRANCH, row(plan)["detail"])                           # 標明：已在工作分支，待以 PR 提交
        self.assertEqual(git(self.src, "rev-parse", "main"), tip)             # 不 commit
        self.assertEqual(git(self.src, "status", "--porcelain"), "")           # src 工作樹乾淨
        changed = git(self.wt, "status", "--porcelain", "-uall").splitlines()
        self.assertTrue(changed)
        self.assertTrue(all(ln[3:].startswith(".github/") for ln in changed), changed)
        self.assertEqual(git(self.wt, "rev-parse", "HEAD"), tip)              # 工作分支也沒有 commit
        self.assertEqual(git(self.src, "ls-remote", "origin", BRANCH), "")    # 不 push

    def test_second_run_changes_nothing_and_does_not_error_on_existing_branch(self):
        self.go(dry_run=False, consent=True)
        snap = snapshot(self.tmp)
        plan = self.go(dry_run=False, consent=True)
        self.assertEqual(snapshot(self.tmp), snap)
        self.assertEqual((row(plan)["state"], row(plan)["action"]), ("done", "skip"))
        self.assertFalse(plan.get("failed"))

    def test_existing_different_file_is_never_overwritten_and_is_listed_as_conflict(self):
        os.makedirs(os.path.join(self.src, ".github"))
        mine = os.path.join(self.src, ".github", "pull_request_template.md")
        with open(mine, "w", encoding="utf-8") as f:
            f.write("我自己的 PR 模板\n")
        git(self.src, "add", ".github")
        git(self.src, "commit", "-q", "-m", "mine")
        git(self.src, "push", "-q", "origin", "main")
        plan = self.go(dry_run=False, consent=True)
        r = row(plan)
        self.assertEqual(r["state"], "conflict")
        self.assertTrue(r["diff"])
        with open(os.path.join(self.wt, ".github", "pull_request_template.md"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "我自己的 PR 模板\n")

    def test_src_that_is_not_a_git_repo_is_a_conflict_and_nothing_is_written(self):
        import shutil
        shutil.rmtree(self.src)
        os.makedirs(self.src)
        before = snapshot(self.tmp)
        plan = self.go(dry_run=False, consent=True)
        self.assertEqual(row(plan)["state"], "conflict")
        self.assertEqual(row(plan)["action"], "manual")
        self.assertFalse(os.path.exists(os.path.join(self.ws, "worktree")))
        after = snapshot(self.tmp)
        after.pop(os.path.join("demo_ws", ".herdr-tracks"), None)
        after.pop(os.path.join("demo_ws", ".herdr-tracks", "init.json"), None)
        self.assertEqual(after, before)


if __name__ == "__main__":
    unittest.main()
