"""執行期暫存一律放在工作區內（#390，上層 #382）：不用系統暫存區（tempfile 預設位置、/tmp），也不用 ~/.cache。

強制方式：本測試。原始碼掃描 herdr-tracks 的程式目錄，tempfile 建立暫存卻沒指定 dir、取系統暫存目錄、寫死 /tmp 或 ~/.cache
都算違規；另以行為測試確認 box 沒有家目錄備援、lead 留言不落地成暫存檔、清理留言暫存在 <ws>/.box/tmp 並由 cleanup 清除。
抓不到：dir 參數本身指到工作區外（例如變數值來自外部）、外部 CLI 自己寫的暫存。"""
import ast
import os
import tempfile
import unittest
from unittest import mock

import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import cleanup  # noqa: E402
import herdr_drive  # noqa: E402
import lead_io  # noqa: E402
import lead_run  # noqa: E402

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
CODE_DIRS = ("use", "shared", "init", "hooks", "gates", "tools")
TEMP_MAKERS = {"mkstemp": 2, "mkdtemp": 2, "NamedTemporaryFile": 7, "TemporaryFile": 7,
               "SpooledTemporaryFile": 8, "TemporaryDirectory": 2}   # 名稱 -> dir 的位置參數索引
SYSTEM_TEMP = ("gettempdir", "gettempdirb")
BAD_PREFIXES = ("/tmp", "~/.cache", "$HOME/.cache", "${HOME}/.cache", "XDG_CACHE_HOME")


def _name(func):
    if isinstance(func, ast.Attribute):
        return func.attr
    if isinstance(func, ast.Name):
        return func.id
    return None


def _dir_given(call, pos):
    for k in call.keywords:
        if k.arg == "dir":
            return not (isinstance(k.value, ast.Constant) and k.value.value is None)
    return len(call.args) > pos


def scan_source(text, path="<snippet>"):
    """回傳 [(行號, 原因)]：暫存沒指定 dir、取系統暫存目錄、字串常數以 /tmp 或 ~/.cache 開頭。"""
    out = []
    for node in ast.walk(ast.parse(text, path)):
        if isinstance(node, ast.Call):
            n = _name(node.func)
            if n in TEMP_MAKERS and not _dir_given(node, TEMP_MAKERS[n]):
                out.append((node.lineno, f"{n} 沒指定 dir（會落到系統暫存區）"))
            elif n in SYSTEM_TEMP:
                out.append((node.lineno, f"{n} 取系統暫存目錄"))
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            v = node.value.strip()
            if v == "/tmp" or v.startswith("/tmp/") or any(v.startswith(p) for p in BAD_PREFIXES[1:]):
                out.append((node.lineno, f"寫死工作區外的暫存位置 {v[:40]!r}"))
    return out


def scan_tree(root=ROOT):
    found = []
    for d in CODE_DIRS:
        for base, _, files in os.walk(os.path.join(root, d)):
            for f in sorted(files):
                if f.endswith(".py"):
                    p = os.path.join(base, f)
                    with open(p, encoding="utf-8") as fh:
                        for line, why in scan_source(fh.read(), p):
                            found.append(f"{os.path.relpath(p, root)}:{line} {why}")
    return found


class ScanTest(unittest.TestCase):
    def test_runtime_code_keeps_temp_inside_ws(self):
        self.assertEqual(scan_tree(), [])

    def test_bypass_tempfile_default_location_is_flagged(self):
        for snippet in ("import tempfile\nfd, p = tempfile.mkstemp(suffix='.md')\n",
                        "import tempfile\nd = tempfile.mkdtemp(prefix='x-')\n",
                        "import tempfile\nf = tempfile.NamedTemporaryFile('w')\n",
                        "import tempfile\nwith tempfile.TemporaryDirectory() as d:\n    pass\n",
                        "from tempfile import mkstemp\nmkstemp(dir=None)\n",
                        "import tempfile\nbase = tempfile.gettempdir()\n",
                        "open('/tmp/x.md', 'w')\n"):
            with self.subTest(snippet=snippet):
                self.assertTrue(scan_source(snippet), snippet)

    def test_bypass_home_cache_is_flagged(self):
        for snippet in ("import os\nBOX = os.path.expanduser('~/.cache/herdr-tracks/agents')\n",
                        "import os\nd = os.environ.get('XDG_CACHE_HOME')\n",
                        "p = '$HOME/.cache/x'\n"):
            with self.subTest(snippet=snippet):
                self.assertTrue(scan_source(snippet), snippet)

    def test_temp_with_dir_inside_ws_is_allowed(self):
        self.assertEqual(scan_source("import tempfile\nfd, p = tempfile.mkstemp(dir=box, prefix='i7-')\n"
                                     "d = tempfile.mkdtemp('', 'x', box)\nmsg = '不寫 /tmp 等其他位置'\n"), [])


class BoxTest(unittest.TestCase):
    def test_no_home_cache_fallback(self):
        self.assertFalse(hasattr(herdr_drive, "BOX_DEFAULT"))
        for ws in (None, ""):
            with self.subTest(ws=ws), self.assertRaises(ValueError):
                herdr_drive.default_box(ws)

    def test_tmp_dir_is_inside_box(self):
        self.assertEqual(herdr_drive.tmp_dir("/w/demo_ws/.box"), os.path.join("/w/demo_ws/.box", "tmp"))


class CommentNoTempFileTest(unittest.TestCase):
    def test_comment_body_goes_through_stdin_not_a_temp_file(self):
        calls = []

        def run(cmd, env=None, stdin=None):
            calls.append((list(cmd), stdin))
            if cmd[:3] == ["gh", "auth", "token"]:
                return 0, "tok"
            if cmd[:3] == ["gh", "api", "user"]:
                return 0, "lead-acct"
            return 0, "https://example.invalid/o/r/issues/7#issuecomment-1"
        io = lead_io.LeadIO("o/r", "lead-acct", run=run)
        boom = mock.Mock(side_effect=AssertionError("不得建立暫存檔"))
        with mock.patch.object(tempfile, "mkstemp", boom), mock.patch.object(tempfile, "NamedTemporaryFile", boom):
            url = io.comment(7, "內容")
        self.assertTrue(url.endswith("#issuecomment-1"))
        cmd, stdin = [c for c in calls if c[0][:3] == ["gh", "issue", "comment"]][0]
        self.assertEqual(cmd[cmd.index("--body-file") + 1], "-")
        self.assertEqual(stdin, "內容")


class CleanupCommentTempTest(unittest.TestCase):
    def test_cleanup_comment_temp_lives_in_box_tmp_and_is_removed(self):
        tmp = _paths.tmpdir()
        box = os.path.join(tmp, "p_ws", ".box")
        seen = []

        class IO:
            def comment(self, issue, body):
                seen.append(body)

        r = lead_run.Runner.__new__(lead_run.Runner)
        r.box, r.io, r.agents_closed = box, IO(), False

        def run_cleanup(phase, comment_out=None):
            seen.append(comment_out)
            with open(comment_out, "w", encoding="utf-8") as f:
                f.write("清理留言")
            return 0, ""
        r._run_cleanup = run_cleanup
        r._agents_result = lambda: os.path.join(box, "none.json")
        r.cleanup(7)
        out = seen[0]
        self.assertEqual(os.path.dirname(out), os.path.join(box, "tmp"))
        self.assertTrue(os.path.basename(out).startswith("i7-"))
        self.assertEqual(seen[1], "清理留言")
        self.assertFalse(os.path.exists(out))

    def test_cleanup_script_removes_issue_temp_leftovers_but_not_the_live_comment_file(self):
        p = cleanup.plan(7, "MERGED", [], [], "/w", "feat/7-x", "/t/prune.sh", box="/w/.box",
                         tmp_files=["i7-cleanup-a.md", "i8-cleanup-b.md", "i7-cleanup-live.md"],
                         comment_out="/w/.box/tmp/i7-cleanup-live.md", isdir=lambda p: False)
        items = [i for i in p["items"] if i["kind"] == "local_files"]
        self.assertEqual([i["paths"] for i in items], [["/w/.box/tmp/i7-cleanup-a.md"]])


if __name__ == "__main__":
    unittest.main()
