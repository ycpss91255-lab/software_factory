"""暫存（box）不得放在 git 工作樹（src 與 worktree）之內（#211）；預檢提示舊的 src/.cache/agents。"""
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import herdr_drive  # noqa: E402
import preflight  # noqa: E402

G = ["git", "-c", "user.name=t", "-c", "user.email=1+t@users.noreply.github.com", "-c", "init.defaultBranch=main"]


def git(cwd, *a):
    subprocess.run([*G, "-C", cwd, *a], check=True, capture_output=True, text=True)


def make_ws(root):
    ws = os.path.join(root, "demo_ws")
    src = os.path.join(ws, "src")
    os.makedirs(src)
    git(src, "init", "-q")
    git(src, "commit", "-q", "--allow-empty", "-m", "init")
    return ws, src


class DefaultBoxTest(unittest.TestCase):
    def test_default_box_under_ws_not_src(self):
        self.assertEqual(herdr_drive.default_box("/w/demo_ws"), os.path.join("/w/demo_ws", ".box"))

    def test_default_box_without_ws_uses_home_cache(self):
        self.assertEqual(herdr_drive.default_box(None), herdr_drive.BOX_DEFAULT)
        self.assertEqual(herdr_drive.default_box(""), herdr_drive.BOX_DEFAULT)


class BoxInWorktreeTest(unittest.TestCase):
    def test_box_inside_src_detected_even_if_missing(self):
        with tempfile.TemporaryDirectory() as t:
            ws, src = make_ws(t)
            self.assertTrue(herdr_drive.box_in_worktree(os.path.join(src, ".cache", "agents")))

    def test_box_inside_linked_worktree_detected(self):
        with tempfile.TemporaryDirectory() as t:
            ws, src = make_ws(t)
            wt = os.path.join(ws, ".worktree", "feat-x")
            git(src, "worktree", "add", "-q", "-b", "feat/x", wt)
            self.assertTrue(herdr_drive.box_in_worktree(os.path.join(wt, ".box")))

    def test_box_beside_src_is_fine(self):
        with tempfile.TemporaryDirectory() as t:
            ws, src = make_ws(t)
            self.assertFalse(herdr_drive.box_in_worktree(os.path.join(ws, ".box")))

    def test_box_in_plain_dir_is_fine(self):
        with tempfile.TemporaryDirectory() as t:
            self.assertFalse(herdr_drive.box_in_worktree(os.path.join(t, "x", "y")))


class LegacyBoxTest(unittest.TestCase):
    def test_legacy_box_detected_and_not_deleted(self):
        with tempfile.TemporaryDirectory() as t:
            ws, src = make_ws(t)
            legacy = os.path.join(src, ".cache", "agents")
            os.makedirs(legacy)
            self.assertEqual(herdr_drive.legacy_box(ws), legacy)
            self.assertTrue(os.path.isdir(legacy))

    def test_no_legacy_box(self):
        with tempfile.TemporaryDirectory() as t:
            ws, src = make_ws(t)
            self.assertIsNone(herdr_drive.legacy_box(ws))


class PreflightSrcCleanTest(unittest.TestCase):
    def rows(self, ws):
        rows = []
        preflight.check_layout(lambda ok, name, detail="", fix="": rows.append((ok, name, detail, fix)), ws, ".worktree", "main")
        return rows

    def test_clean_src_passes(self):
        with tempfile.TemporaryDirectory() as t:
            ws, src = make_ws(t)
            r = [x for x in self.rows(ws) if "沒有未提交變更" in x[1]]
            self.assertTrue(r and r[0][0])

    def test_legacy_cache_in_src_flagged_with_hint(self):
        with tempfile.TemporaryDirectory() as t:
            ws, src = make_ws(t)
            os.makedirs(os.path.join(src, ".cache", "agents"))
            open(os.path.join(src, ".cache", "agents", "a.task.md"), "w").write("x")
            r = [x for x in self.rows(ws) if "沒有未提交變更" in x[1]][0]
            self.assertFalse(r[0])
            text = r[2] + r[3]
            self.assertIn(".cache/agents", text)
            self.assertIn(".box", text)          # 提示新位置
            self.assertIn("不會自動刪除", text)
            self.assertTrue(os.path.isdir(os.path.join(src, ".cache", "agents")))   # 唯讀：沒有刪

    def test_other_dirty_not_blamed_on_cache(self):
        with tempfile.TemporaryDirectory() as t:
            ws, src = make_ws(t)
            open(os.path.join(src, "x.txt"), "w").write("x")
            r = [x for x in self.rows(ws) if "沒有未提交變更" in x[1]][0]
            self.assertFalse(r[0])
            self.assertNotIn(".cache/agents", r[2] + r[3])


if __name__ == "__main__":
    unittest.main()
