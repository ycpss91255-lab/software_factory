import os
import subprocess
import unittest

from init_helpers import WsCase, init, snapshot

import init_contract

NAME = "issue-pr-templates"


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
        self.gh = os.path.join(self.ws, ".github")

    def go(self, **kw):
        return init.run(self.ws, home=self.home, only=[NAME], **kw)

    def test_is_registered_as_v2_and_no_item_writes_the_repo(self):
        self.assertIn(NAME, [i.name for i in init.items()])
        self.assertEqual(init_contract.REQUIRED_ITEMS[NAME], 2)
        self.assertEqual([i.name for i in init.items() if i.writes_repo], [])

    def test_dry_run_reports_missing_and_writes_nothing(self):
        before = snapshot(self.tmp)
        plan = self.go()
        self.assertEqual(snapshot(self.tmp), before)
        self.assertEqual(row(plan)["state"], "missing")
        self.assertIn(self.gh, row(plan)["detail"])

    def test_apply_writes_only_under_ws_github_and_never_touches_the_target_repo(self):
        src_before = snapshot(self.src)
        branches = git(self.src, "branch", "--format=%(refname:short)")
        worktrees = git(self.src, "worktree", "list", "--porcelain")
        plan = self.go(dry_run=False, consent=True)
        self.assertEqual(row(plan)["state"], "done")
        self.assertEqual(snapshot(self.src), src_before)
        self.assertEqual(git(self.src, "branch", "--format=%(refname:short)"), branches)
        self.assertEqual(git(self.src, "worktree", "list", "--porcelain"), worktrees)
        self.assertTrue(os.path.isfile(os.path.join(self.gh, "pull_request_template.md")))
        self.assertTrue(os.path.isfile(os.path.join(self.gh, "ISSUE_TEMPLATE", "config.yml")))
        self.assertFalse(os.path.exists(os.path.join(self.ws, "worktree")))

    def test_second_run_changes_nothing(self):
        self.go(dry_run=False, consent=True)
        snap = snapshot(self.tmp)
        plan = self.go(dry_run=False, consent=True)
        self.assertEqual(snapshot(self.tmp), snap)
        self.assertEqual((row(plan)["state"], row(plan)["action"]), ("done", "skip"))
        self.assertFalse(plan.get("failed"))

    def test_existing_different_file_is_never_overwritten_and_is_listed_as_conflict(self):
        os.makedirs(self.gh)
        mine = os.path.join(self.gh, "pull_request_template.md")
        with open(mine, "w", encoding="utf-8") as f:
            f.write("我自己的 PR 模板\n")
        plan = self.go(dry_run=False, consent=True)
        r = row(plan)
        self.assertEqual(r["state"], "conflict")
        self.assertTrue(r["diff"])
        with open(mine, encoding="utf-8") as f:
            self.assertEqual(f.read(), "我自己的 PR 模板\n")

    def test_works_without_any_target_repo(self):
        import shutil
        shutil.rmtree(self.src)
        plan = self.go(dry_run=False, consent=True)
        self.assertEqual(row(plan)["state"], "done")


if __name__ == "__main__":
    unittest.main()
