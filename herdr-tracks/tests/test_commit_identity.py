"""builder 的 commit 身分與提交方式（#222）：builder 只用單純的 git add <paths> 與 git commit；
身分由 pane 環境預設為該帳號的 noreply 信箱；不得用 git -c user.*，也不得用 .box 下自製腳本批次建 commit。
全部以假 drive、假 io 測試，不連 GitHub 與 herdr。"""
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(__file__)
import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
sys.path.insert(0, HERE)
import herdr_drive as hd  # noqa: E402
import test_lead_run as tlr  # noqa: E402

ROOT = os.path.join(HERE, "..")


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class PaneIdentityTest(unittest.TestCase):
    ID = ("bld", "123+bld@users.noreply.github.com")

    def test_default_unchanged(self):
        self.assertNotIn("GIT_AUTHOR", hd.pane_init_cmd("acct", "<workdir>"))

    def test_bash_exports_identity(self):
        c = hd.pane_init_cmd("acct", "<workdir>", git_identity=self.ID)
        for k in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL"):
            self.assertIn(k + "=", c)
        self.assertIn("123+bld@users.noreply.github.com", c)

    def test_powershell_sets_identity(self):
        c = hd.pane_init_cmd("acct", "<workdir>", remote=True, git_identity=self.ID)
        self.assertIn("$env:GIT_AUTHOR_EMAIL=", c)
        self.assertIn("$env:GIT_COMMITTER_NAME=", c)


class BuilderWiringTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))

    def run_builder(self, io=None):
        kw = {"io": io} if io else {}
        r, drive, _ = tlr.make(self.tmp, **kw)
        os.makedirs(r.wt_path, exist_ok=True)
        drive.on("builder", tlr.ok(tlr.GOOD_BUILD))
        r._builder()
        return r, drive

    def val(self, argv, flag):
        return argv[argv.index(flag) + 1]

    def test_builder_gets_noreply_identity_from_io(self):
        class IO(tlr.FakeIO):
            def git_identity(self, login):
                return login, f"42+{login}@users.noreply.github.com"
        _, drive = self.run_builder(IO())
        argv = drive.calls[0]
        self.assertEqual(self.val(argv, "--git-name"), "bld")
        self.assertEqual(self.val(argv, "--git-email"), "42+bld@users.noreply.github.com")

    def test_identity_falls_back_to_login_noreply(self):
        _, drive = self.run_builder()
        self.assertEqual(self.val(drive.calls[0], "--git-email"), "bld@users.noreply.github.com")

    def test_reviewer_has_no_identity(self):
        r, drive, _ = tlr.make(self.tmp)
        drive.on("review", tlr.ok(tlr.finding("spec")))
        r._step(r.reviewer_name("spec"), "claude", "rev", "review", "t", tlr.lead_run.FIND_SCHEMA)
        self.assertNotIn("--git-email", drive.calls[0])

    def test_driver_cli_accepts_identity_flags(self):
        src = read("use", "herdr_drive.py")
        self.assertIn('"--git-name"', src)
        self.assertIn('"--git-email"', src)

    def test_task_text_forbids_scripts_and_dash_c(self):
        r, _, _ = tlr.make(self.tmp)
        t = r.build_task()
        self.assertIn(".box", t)
        self.assertIn("git add", t)
        self.assertIn("git -c user", t)

    def test_boundaries_doc_forbids_box_scripts(self):
        doc = read("..", ".agents", "skills", "tdd-workflow", "references", "boundaries.md")
        self.assertIn(".box", doc)
        self.assertIn("批次", doc)
        self.assertIn("git -c user", doc)


if __name__ == "__main__":
    unittest.main()


class IdentityRecordWiringTest(unittest.TestCase):
    """lead_run 啟動 builder 前寫身分記錄（#408）：codex 互動模式的指令可能看不到 pane 的 GIT_AUTHOR_*，
    commit_tdd 改以 builder 不能寫的 <ws>/.herdr-tracks/identity/i<issue>-builder.json 為準。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        self.cfg = os.path.join(self.tmp, "cfg.toml")
        with open(self.cfg, "w", encoding="utf-8") as f:
            f.write('[forge.accounts]\nbuilder = "bld"\n')

    def run_builder(self, **kw):
        class IO(tlr.FakeIO):
            def git_identity(self, login):
                return login, f"42+{login}@users.noreply.github.com"
        r, drive, _ = tlr.make(self.tmp, io=IO(), **kw)
        os.makedirs(r.wt_path, exist_ok=True)
        drive.on("builder", tlr.ok(tlr.GOOD_BUILD))
        r._builder()
        return r

    def test_record_written_and_accepted_by_commit_tdd(self):
        import commit_tdd
        r = self.run_builder(config=self.cfg)
        path = os.path.join(r.ws, ".herdr-tracks", "identity", "i7-builder.json")
        with open(path, encoding="utf-8") as f:
            rec = __import__("json").load(f)
        self.assertEqual(rec, {"login": "bld", "name": "bld", "email": "42+bld@users.noreply.github.com",
                               "config": os.path.abspath(self.cfg)})
        self.assertEqual(commit_tdd.recorded_identity(r.ws, r.wt_path), ("bld", "42+bld@users.noreply.github.com"))

    def test_no_config_no_record(self):
        r = self.run_builder()
        self.assertFalse(os.path.exists(os.path.join(r.ws, ".herdr-tracks", "identity")))
