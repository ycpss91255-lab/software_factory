"""init 把 skill 放進目標 repo（#388，#382 owner 修正決定）：目標 repo 不是 software_factory 時，把 tdd-workflow／tdd-workflow-init
複製到目標 repo 的 .agents/skills/，並建立 .claude/skills → ../.agents/skills 的相對連結（另建 worktree 與分支，不改預設分支、
不 commit、不 push，由 PR 送出）；不再安裝到全域。目標就是 software_factory（含 herdr-tracks/VERSION）時不寫任何東西，只檢查佈局。
以臨時 git repo 測試，不連 GitHub。"""
import os
import stat
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import _paths  # noqa: F401,E402  (shared、init、use 加入 sys.path，#287)
import init_skills  # noqa: E402
import skill_links  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, "..", "init", "init_skills.py")
SKILLS_SRC = os.path.join(HERE, "..", "..", ".agents", "skills")


def sh(*cmd):
    return subprocess.run(cmd, capture_output=True, text=True, check=True).stdout.strip()


def git(d, *a):
    return sh("git", "-C", d, "-c", "user.name=t", "-c", "user.email=t@users.noreply.github.com", *a)


def skill_files():
    out = []
    for n in skill_links.SKILLS:
        base = os.path.join(SKILLS_SRC, n)
        for root, _, names in os.walk(base):
            out += [n + "/" + os.path.relpath(os.path.join(root, x), base).replace(os.sep, "/") for x in names]
    return sorted(out)


class InitSkillsTest(unittest.TestCase):
    def setUp(self):
        tmp = _paths.tmpdir()
        origin = os.path.join(tmp, "origin.git")
        sh("git", "init", "-q", "--bare", "-b", "main", origin)
        self.ws = os.path.join(tmp, "demo_ws")
        os.makedirs(self.ws)
        self.src = os.path.join(self.ws, "src")
        sh("git", "clone", "-q", origin, self.src)
        with open(os.path.join(self.src, "README.md"), "w") as f:
            f.write("x\n")
        git(self.src, "checkout", "-q", "-b", "main")
        git(self.src, "add", "README.md")
        git(self.src, "commit", "-q", "-m", "init")
        git(self.src, "push", "-q", "origin", "main")
        sh("git", "-C", self.src, "remote", "set-head", "origin", "main")

    def state(self):
        return (git(self.src, "rev-parse", "main"), git(self.src, "branch", "--format=%(refname:short)"),
                git(self.src, "worktree", "list"))

    def test_dry_run_lists_every_skill_file_and_writes_nothing(self):
        before = self.state()
        plan = init_skills.run(self.src)
        self.assertEqual(before, self.state())
        self.assertFalse(plan["applied"])
        self.assertFalse(plan["sf"])
        self.assertEqual(skill_files(), sorted(f["path"] for f in plan["files"]))
        self.assertTrue(all(f["status"] == "missing" for f in plan["files"]))
        self.assertEqual("missing", plan["link"])
        self.assertFalse(os.path.exists(os.path.join(self.src, ".claude")))
        self.assertFalse(os.path.exists(os.path.join(self.src, ".agents")))
        self.assertFalse(os.path.exists(os.path.join(self.ws, "worktree")))

    def test_apply_writes_into_new_worktree_branch_without_commit(self):
        tip = git(self.src, "rev-parse", "main")
        plan = init_skills.run(self.src, apply=True)
        wt = plan["worktree"]
        self.assertEqual(os.path.join(self.ws, "worktree", "init", "herdr-tracks-skills"), wt)
        self.assertEqual(init_skills.DEFAULT_BRANCH_NAME, plan["branch"])
        self.assertEqual(tip, git(self.src, "rev-parse", "main"))           # 預設分支不動
        self.assertEqual(tip, git(wt, "rev-parse", "HEAD"))                 # 不 commit
        self.assertFalse(os.path.exists(os.path.join(self.src, ".agents")))
        for rel in skill_files():
            dest = os.path.join(wt, ".agents", "skills", rel)
            with open(dest, "rb") as a, open(os.path.join(SKILLS_SRC, rel), "rb") as b:
                self.assertEqual(b.read(), a.read(), rel)
        self.assertTrue(all(f["status"] == "created" for f in plan["files"]))
        lnk = os.path.join(wt, ".claude", "skills")
        self.assertTrue(os.path.islink(lnk))
        self.assertEqual(os.path.join("..", ".agents", "skills"), os.readlink(lnk))
        self.assertEqual("created", plan["link"])
        self.assertEqual([], skill_links.check_repo_links(wt))
        self.assertIn("PR", plan["next_steps"])

    def test_apply_keeps_executable_bit(self):
        wt = init_skills.run(self.src, apply=True)["worktree"]
        hook = os.path.join(wt, ".agents", "skills", "tdd-workflow", "templates", "commit-msg.sh")
        self.assertTrue(os.stat(hook).st_mode & stat.S_IXUSR)

    def test_existing_differing_file_is_not_overwritten(self):
        git(self.src, "checkout", "-q", "-b", "chore/x")
        dest = os.path.join(self.src, ".agents", "skills", "tdd-workflow", "SKILL.md")
        os.makedirs(os.path.dirname(dest))
        with open(dest, "w") as f:
            f.write("mine\n")
        plan = init_skills.run(self.src, apply=True)       # 已在工作分支：就地寫入
        self.assertEqual(self.src, plan["worktree"])
        with open(dest) as f:
            self.assertEqual("mine\n", f.read())
        st = {f["path"]: f["status"] for f in plan["files"]}
        self.assertEqual("differs", st["tdd-workflow/SKILL.md"])

    def test_existing_claude_skills_directory_is_left_alone(self):
        git(self.src, "checkout", "-q", "-b", "chore/y")
        own = os.path.join(self.src, ".claude", "skills", "my-skill")
        os.makedirs(own)
        plan = init_skills.run(self.src, apply=True)
        self.assertEqual("conflict", plan["link"])
        self.assertFalse(os.path.islink(os.path.join(self.src, ".claude", "skills")))
        self.assertTrue(os.path.isdir(own))

    def test_branch_equal_to_default_is_refused(self):
        with self.assertRaises(init_skills.InitError):
            init_skills.run(self.src, apply=True, branch="main")
        self.assertFalse(os.path.exists(os.path.join(self.src, ".agents")))

    def test_sf_target_writes_nothing_and_checks_links(self):
        os.makedirs(os.path.join(self.src, "herdr-tracks"))
        with open(os.path.join(self.src, "herdr-tracks", "VERSION"), "w") as f:
            f.write("0.0.0\n")
        before = self.state()
        plan = init_skills.run(self.src, apply=True)
        self.assertEqual(before, self.state())
        self.assertTrue(plan["sf"])
        self.assertFalse(plan["applied"])
        self.assertEqual(3, len(plan["problems"]))          # 兩個 source 與 .claude/skills 連結都缺
        self.assertFalse(os.path.exists(os.path.join(self.src, ".claude")))
        self.assertFalse(os.path.exists(os.path.join(self.src, ".agents")))

    def test_cli_dry_run_exit_zero(self):
        p = subprocess.run([sys.executable, "-I", TOOL, "--target", self.src], capture_output=True, text=True)
        self.assertEqual(0, p.returncode, p.stderr)
        self.assertIn("tdd-workflow/SKILL.md", p.stdout)
        self.assertIn("--apply", p.stdout)

    def test_cli_not_a_repo_exit_two(self):
        p = subprocess.run([sys.executable, "-I", TOOL, "--target", self.ws], capture_output=True, text=True)
        self.assertEqual(2, p.returncode)


if __name__ == "__main__":
    unittest.main()
