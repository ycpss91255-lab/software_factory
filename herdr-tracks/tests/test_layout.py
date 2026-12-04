"""預檢：專案符合 <name>_ws/src 加 worktree/<issue>/<slug> 佈局（#105、#238）。全程唯讀。"""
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


def layout_rows(ws):
    rows = []
    preflight.check_layout(lambda ok, name, detail="", fix="": rows.append((ok, name, detail, fix)), ws)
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
        git(os.path.join(self.ws, "src"), "worktree", "add", "-q", "-b", "feat/1-a", os.path.join(self.ws, "worktree", "1", "a"))
        self.assertEqual(bad(layout_rows(self.ws)), [])

    def test_purpose_name_folder_passes(self):
        git(os.path.join(self.ws, "src"), "worktree", "add", "-q", "-b", "chore/draft", os.path.join(self.ws, "worktree", "adr-0010", "draft"))
        self.assertEqual(bad(layout_rows(self.ws)), [])

    def test_one_level_and_three_level_worktrees_fail(self):
        for rel in (("worktree", "feat-1-a"), ("worktree", "1", "a", "b")):
            with self.subTest(rel=rel):
                ws = make_ws(tempfile.mkdtemp(dir=self.tmp.name))
                git(os.path.join(ws, "src"), "worktree", "add", "-q", "-b", "feat/1-a", os.path.join(ws, *rel))
                self.assertIn("佈局：worktree 都在 worktree/<issue>/<slug> 底下", bad(layout_rows(ws)))

    def test_legacy_worktree_is_tolerated_but_reported(self):
        git(os.path.join(self.ws, "src"), "worktree", "add", "-q", "-b", "feat/1-a", os.path.join(self.ws, ".worktree", "feat-1-a"))
        rows = layout_rows(self.ws)
        self.assertEqual(bad(rows), [])
        legacy = [r for r in rows if "舊結構" in r[1]]
        self.assertEqual(len(legacy), 1)
        self.assertIn("feat-1-a", legacy[0][2])
        self.assertIn("worktree-prune.sh", legacy[0][3])

    def test_no_legacy_row_without_legacy_worktrees(self):
        self.assertFalse([r for r in layout_rows(self.ws) if "舊結構" in r[1]])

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
        self.assertIn("佈局：worktree 都在 worktree/<issue>/<slug> 底下", bad(layout_rows(self.ws)))

    def test_issue_folder_must_match_branch_number(self):
        git(os.path.join(self.ws, "src"), "worktree", "add", "-q", "-b", "feat/3-c", os.path.join(self.ws, "worktree", "9", "c"))
        self.assertIn("佈局：worktree 第一層與分支的 issue 編號一致", bad(layout_rows(self.ws)))

    def test_custom_dir_name_is_not_a_valid_layout(self):
        git(os.path.join(self.ws, "src"), "worktree", "add", "-q", "-b", "feat/4-d", os.path.join(self.ws, ".wt", "4", "d"))
        self.assertIn("佈局：worktree 都在 worktree/<issue>/<slug> 底下", bad(layout_rows(self.ws)))

    def test_read_only(self):
        before = subprocess.run([*G, "-C", os.path.join(self.ws, "src"), "status", "--porcelain=v2", "--branch"], capture_output=True, text=True).stdout
        layout_rows(self.ws)
        after = subprocess.run([*G, "-C", os.path.join(self.ws, "src"), "status", "--porcelain=v2", "--branch"], capture_output=True, text=True).stdout
        self.assertEqual(before, after)
        self.assertFalse(os.path.exists(os.path.join(self.ws, "worktree")))  # 不替使用者建立目錄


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

    def test_worktree_dir_setting_is_ignored(self):
        with tempfile.TemporaryDirectory() as d:
            ws = make_ws(d)
            git(os.path.join(ws, "src"), "worktree", "add", "-q", "-b", "feat/5-e", os.path.join(ws, "worktree", "5", "e"))
            cfg = {"workspace": {"ws_dir": ws, "worktree_dir": ".wt"}}
            rows = preflight.collect(cfg, run=lambda c, timeout=15, env=None: (0, "", ""), which=lambda c: "/bin/" + c, scan_root=d)
        self.assertTrue(all(r[0] for r in rows if r[1].startswith("佈局")))


def fake_run(default="agent", token_ok=True, view_ok=True, calls=None):
    def run(c, timeout=15, env=None):
        if calls is not None:
            calls.append((list(c), dict(env or {})))
        if c[:3] == ["gh", "auth", "token"]:
            return (0, "tok-adm", "") if token_ok else (1, "", "no login")
        if c[:3] == ["gh", "repo", "view"] and "defaultBranchRef" in c:
            return (0, default, "") if view_ok else (1, "", "boom")
        return 0, "", ""
    return run


class DefaultBranchTest(unittest.TestCase):
    """#165：預設分支以設定檔 default_branch 優先，否則以 admin 帳號查 gh repo view；查不到回 None。"""

    def test_config_wins_and_no_gh_call(self):
        calls = []
        r = preflight.resolve_default_branch({"workspace": {"default_branch": "agent"}}, fake_run("main", calls=calls))
        self.assertEqual(r, "agent")
        self.assertEqual(calls, [])

    def test_queries_gh_with_admin_token_in_env_only(self):
        calls = []
        cfg = {"forge": {"repo": "o/r", "accounts": {"admin": "adm"}}}
        self.assertEqual(preflight.resolve_default_branch(cfg, fake_run("agent", calls=calls)), "agent")
        view = [c for c in calls if c[0][:3] == ["gh", "repo", "view"]][0]
        self.assertEqual(view[1].get("GH_TOKEN"), "tok-adm")
        self.assertNotIn("tok-adm", " ".join(view[0]))

    def test_none_when_no_repo(self):
        self.assertIsNone(preflight.resolve_default_branch({}, fake_run()))

    def test_none_when_token_missing(self):
        cfg = {"forge": {"repo": "o/r", "accounts": {"admin": "adm"}}}
        self.assertIsNone(preflight.resolve_default_branch(cfg, fake_run(token_ok=False)))

    def test_none_when_view_fails_or_empty(self):
        cfg = {"forge": {"repo": "o/r", "accounts": {"admin": "adm"}}}
        self.assertIsNone(preflight.resolve_default_branch(cfg, fake_run(view_ok=False)))
        self.assertIsNone(preflight.resolve_default_branch(cfg, fake_run(default="")))


class LayoutBaseTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ws = make_ws(self.tmp.name)
        self.src = os.path.join(self.ws, "src")

    def rows(self, base):
        rows = []
        preflight.check_layout(lambda ok, name, detail="", fix="": rows.append((ok, name, detail, fix)), self.ws, base)
        return rows

    def test_src_on_default_branch_agent_passes(self):
        git(self.src, "checkout", "-q", "-b", "agent")
        rows = self.rows("agent")
        self.assertEqual(bad(rows), [])
        self.assertIn("佈局：src 在 agent 且沒有未提交變更", [r[1] for r in rows])

    def test_src_on_main_fails_when_default_is_agent(self):
        self.assertIn("佈局：src 在 agent 且沒有未提交變更", bad(self.rows("agent")))

    def test_unknown_base_is_not_a_failure_but_says_so(self):
        git(self.src, "checkout", "-q", "-b", "feat/x")
        rows = self.rows(None)
        self.assertEqual(bad(rows), [])
        unk = [r for r in rows if "無法判定" in r[2]]
        self.assertTrue(unk)

    def test_unknown_base_still_flags_dirty_src(self):
        open(os.path.join(self.src, "f.txt"), "w").write("x")
        self.assertTrue(bad(self.rows(None)))

    def test_unknown_base_still_checks_other_rows(self):
        git(self.src, "worktree", "add", "-q", "-b", "feat/2-b", os.path.join(self.tmp.name, "elsewhere"))
        self.assertIn("佈局：worktree 都在 worktree/<issue>/<slug> 底下", bad(self.rows(None)))


class CollectDefaultBranchTest(unittest.TestCase):
    def collect(self, cfg, run):
        with tempfile.TemporaryDirectory() as d:
            return preflight.collect(cfg, run=run, which=lambda c: "/bin/" + c, scan_root=d)

    def lay(self, rows):
        return [r for r in rows if r[1].startswith("佈局")]

    def test_agent_default_from_config_passes_when_src_on_agent(self):
        with tempfile.TemporaryDirectory() as d:
            ws = make_ws(d)
            git(os.path.join(ws, "src"), "checkout", "-q", "-b", "agent")
            rows = self.collect({"workspace": {"ws_dir": ws, "default_branch": "agent"}}, fake_run())
        self.assertTrue(all(r[0] for r in self.lay(rows)), self.lay(rows))

    def test_default_from_gh_when_not_configured(self):
        with tempfile.TemporaryDirectory() as d:
            ws = make_ws(d)
            git(os.path.join(ws, "src"), "checkout", "-q", "-b", "agent")
            cfg = {"workspace": {"ws_dir": ws}, "forge": {"repo": "o/r", "accounts": {"admin": "adm"}}}
            rows = self.collect(cfg, fake_run("agent"))
        self.assertTrue(all(r[0] for r in self.lay(rows)), self.lay(rows))

    def test_src_on_main_fails_when_gh_says_agent(self):
        with tempfile.TemporaryDirectory() as d:
            ws = make_ws(d)
            cfg = {"workspace": {"ws_dir": ws}, "forge": {"repo": "o/r", "accounts": {"admin": "adm"}}}
            rows = self.collect(cfg, fake_run("agent"))
        self.assertIn("佈局：src 在 agent 且沒有未提交變更", [r[1] for r in self.lay(rows) if not r[0]])

    def test_undeterminable_when_no_config_and_no_repo(self):
        with tempfile.TemporaryDirectory() as d:
            ws = make_ws(d)
            rows = self.collect({"workspace": {"ws_dir": ws}}, fake_run())
        lay = self.lay(rows)
        self.assertTrue(all(r[0] for r in lay))
        self.assertTrue([r for r in lay if "無法判定" in r[2]])


if __name__ == "__main__":
    unittest.main()
