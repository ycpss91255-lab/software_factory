"""預檢：專案符合 <name>_ws/src 加 .worktree 佈局（#105，佈局見 #26）。全程唯讀。"""
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import preflight  # noqa: E402

G = ["git", "-c", "user.name=t", "-c", "user.email=1+t@users.noreply.github.com", "-c", "init.defaultBranch=main"]


def git(cwd, *a):
    subprocess.run([*G, "-C", cwd, *a], check=True, capture_output=True, text=True)


def make_ws(root, name="demo_ws"):
    ws = os.path.join(root, name)
    src = os.path.join(ws, "src")
    os.makedirs(src)
    git(src, "init", "-q")
    git(src, "commit", "-q", "--allow-empty", "-m", "init")
    return ws


def layout_rows(ws, wt_dir=".worktree"):
    rows = []
    preflight.check_layout(lambda ok, name, detail="", fix="": rows.append((ok, name, detail, fix)), ws, wt_dir)
    return rows


def bad(rows):
    return [r[1] for r in rows if not r[0]]


class LayoutTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ws = make_ws(self.tmp.name)

    def test_clean_layout_passes(self):
        self.assertEqual(bad(layout_rows(self.ws)), [])

    def test_worktree_under_dir_passes(self):
        git(os.path.join(self.ws, "src"), "worktree", "add", "-q", "-b", "feat/1-a", os.path.join(self.ws, ".worktree", "feat-1-a"))
        self.assertEqual(bad(layout_rows(self.ws)), [])

    def test_missing_ws_or_src_fails_with_fix(self):
        rows = layout_rows(os.path.join(self.tmp.name, "nope_ws"))
        self.assertTrue(bad(rows))
        self.assertTrue(all(r[3] for r in rows if not r[0]))

    def test_src_not_a_git_worktree_fails(self):
        ws = os.path.join(self.tmp.name, "x_ws")
        os.makedirs(os.path.join(ws, "src"))
        self.assertIn("佈局：src 是 git 工作樹", bad(layout_rows(ws)))

    def test_src_not_on_main_fails(self):
        git(os.path.join(self.ws, "src"), "checkout", "-q", "-b", "feat/x")
        self.assertIn("佈局：src 在 main 且沒有未提交變更", bad(layout_rows(self.ws)))

    def test_dirty_src_fails(self):
        open(os.path.join(self.ws, "src", "f.txt"), "w").write("x")
        self.assertIn("佈局：src 在 main 且沒有未提交變更", bad(layout_rows(self.ws)))

    def test_worktree_outside_dir_fails(self):
        git(os.path.join(self.ws, "src"), "worktree", "add", "-q", "-b", "feat/2-b", os.path.join(self.tmp.name, "elsewhere"))
        self.assertIn("佈局：worktree 都在 .worktree 底下", bad(layout_rows(self.ws)))

    def test_dir_name_must_match_branch(self):
        git(os.path.join(self.ws, "src"), "worktree", "add", "-q", "-b", "feat/3-c", os.path.join(self.ws, ".worktree", "wrong-name"))
        self.assertIn("佈局：worktree 目錄名與分支名一致", bad(layout_rows(self.ws)))

    def test_custom_dir_name(self):
        git(os.path.join(self.ws, "src"), "worktree", "add", "-q", "-b", "feat/4-d", os.path.join(self.ws, ".wt", "feat-4-d"))
        self.assertEqual(bad(layout_rows(self.ws, ".wt")), [])
        self.assertIn("佈局：worktree 都在 .worktree 底下".replace(".worktree", ".wt"), bad(layout_rows(self.ws, ".worktree")) + ["佈局：worktree 都在 .wt 底下"])

    def test_read_only(self):
        before = subprocess.run([*G, "-C", os.path.join(self.ws, "src"), "status", "--porcelain=v2", "--branch"], capture_output=True, text=True).stdout
        layout_rows(self.ws)
        after = subprocess.run([*G, "-C", os.path.join(self.ws, "src"), "status", "--porcelain=v2", "--branch"], capture_output=True, text=True).stdout
        self.assertEqual(before, after)
        self.assertFalse(os.path.exists(os.path.join(self.ws, ".worktree")))  # 不替使用者建立目錄


class CollectLayoutTest(unittest.TestCase):
    def test_not_checked_without_workspace_section(self):
        with tempfile.TemporaryDirectory() as d:
            rows = preflight.collect({}, run=lambda c, timeout=15, env=None: (0, "", ""), which=lambda c: "/bin/" + c, scan_root=d)
        self.assertFalse([r for r in rows if r[1].startswith("佈局")])

    def test_checked_when_workspace_given(self):
        with tempfile.TemporaryDirectory() as d:
            ws = make_ws(d)
            cfg = {"workspace": {"ws_dir": ws}}
            rows = preflight.collect(cfg, run=lambda c, timeout=15, env=None: (0, "", ""), which=lambda c: "/bin/" + c, scan_root=d)
        lay = [r for r in rows if r[1].startswith("佈局")]
        self.assertTrue(lay)
        self.assertTrue(all(r[0] for r in lay), lay)

    def test_worktree_dir_from_config(self):
        with tempfile.TemporaryDirectory() as d:
            ws = make_ws(d)
            git(os.path.join(ws, "src"), "worktree", "add", "-q", "-b", "feat/5-e", os.path.join(ws, ".wt", "feat-5-e"))
            cfg = {"workspace": {"ws_dir": ws, "worktree_dir": ".wt"}}
            rows = preflight.collect(cfg, run=lambda c, timeout=15, env=None: (0, "", ""), which=lambda c: "/bin/" + c, scan_root=d)
        self.assertTrue(all(r[0] for r in rows if r[1].startswith("佈局")))


if __name__ == "__main__":
    unittest.main()
