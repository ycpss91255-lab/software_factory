"""repo 內不寫死家目錄或全域設定路徑（#391，上層 #382）。

強制方式：本測試。原始碼掃描 herdr-tracks 的程式目錄（tests/ 與 .md 文件除外），找出寫死的 `~/.claude`、`~/.codex`、
`~/.gemini`、`/home/<名稱>`、`expanduser("~")`；確實需要的用法列在 tests/home_paths_allow.toml，每條以「檔案 + 該行文字」
對應一處，並註明理由。
抓不到：執行期才組出的路徑（例如由環境變數、設定值或變數拼出）。"""
import os
import re
import tomllib
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, ".."))
ALLOW_FILE = os.path.join(HERE, "home_paths_allow.toml")
SKIP_DIRS = {"tests", "__pycache__", ".git"}
SKIP_EXT = (".md", ".pyc")
PATTERNS = (
    (re.compile(r"(?:~|\$HOME|\$\{HOME\})/\.(?:claude|codex|gemini)\b"), "寫死全域設定路徑"),
    (re.compile(r"/home/[A-Za-z0-9_.-]+"), "寫死 /home/<名稱>"),
    (re.compile(r"""expanduser\(\s*(['"])~\1\s*\)"""), '寫死 expanduser("~")'),
    (re.compile(r"\bPath\.home\(\s*\)"), "寫死 Path.home()"),
)


def match_text(value):
    """回傳 value 命中的原因清單。"""
    return [why for rx, why in PATTERNS if rx.search(value)]


def scan_source(text, path="<snippet>"):
    """回傳 [(行號, 原因)]：逐行文字比對寫死的家目錄與全域設定路徑。"""
    out = []
    for n, line in enumerate(text.splitlines(), 1):
        for why in match_text(line):
            out.append((n, why))
    return out


def scan_tree(root=ROOT):
    """回傳 [(相對路徑, 行號, 去掉前後空白的行文字, 原因)]。"""
    hits = []
    for base, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for f in sorted(files):
            if f.endswith(SKIP_EXT):
                continue
            p = os.path.join(base, f)
            with open(p, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
            lines = text.splitlines()
            for n, why in scan_source(text, p):
                hits.append((os.path.relpath(p, root).replace(os.sep, "/"), n, lines[n - 1].strip(), why))
    return hits


def load_allow(text):
    """解析允許清單：[[allow]] 的 path、line、reason。"""
    return list(tomllib.loads(text).get("allow", []))


def read_allow(path=ALLOW_FILE):
    if not os.path.isfile(path):
        return []
    with open(path, encoding="utf-8") as f:
        return load_allow(f.read())


def verify(hits, allow):
    """回傳問題清單：沒有允許項目對應的命中。每個允許項目只抵一處命中。"""
    pool = [(a.get("path"), a.get("line")) for a in allow]
    problems = []
    for rel, n, line, why in hits:
        key = (rel, line)
        if key in pool:
            pool.remove(key)
        else:
            problems.append(f"{rel}:{n} {why}：{line[:80]}")
    return problems


def check_tree(root=ROOT, allow_path=ALLOW_FILE):
    return verify(scan_tree(root), read_allow(allow_path))


HOME_SAMPLE = "/ho" + "me/alice"   # 拆開寫，避免隱私掃描命中


class TreeTest(unittest.TestCase):
    def test_tree_has_no_unexplained_home_paths(self):
        self.assertEqual(check_tree(), [])


class ScanTest(unittest.TestCase):
    def test_literal_home_paths_are_flagged(self):
        for snippet in ("p = '~/.claude/settings.json'\n", "p = '~/.codex/config.toml'\n",
                        "p = '~/.gemini/antigravity-cli'\n", "cat $HOME/.claude/x\n",
                        f"p = '{HOME_SAMPLE}/x'\n", "import os\nh = os.path.expanduser('~')\n",
                        'h = os.path.expanduser("~")\n', "from pathlib import Path\nh = Path.home()\n"):
            with self.subTest(snippet=snippet):
                self.assertTrue(scan_source(snippet), snippet)

    def test_concatenated_home_paths_are_flagged(self):
        for snippet in ("p = '~/' + '.claude'\n", "p = '/ho' + 'me/alice/x'\n",
                        "import os\np = os.path.join('~', '.codex', 'config.toml')\n",
                        "p = f\"~/.{'gemini'}/x\"\n", "import os\nh = os.path.expanduser('~' + '')\n"):
            with self.subTest(snippet=snippet):
                self.assertTrue(scan_source(snippet), snippet)

    def test_relative_and_runtime_paths_are_not_flagged(self):
        self.assertEqual(scan_source("import os\np = os.path.join(home, '.claude.json')\nq = '.claude/skills'\n"
                                     "r = os.path.expanduser(path)\ns = os.environ.get('HOME')\n"), [])


class AllowTest(unittest.TestCase):
    def test_new_line_in_allowed_file_is_still_flagged(self):
        hits = [("a.py", 3, 'h = os.path.expanduser("~")', "x"), ("a.py", 9, "p = '~/.claude'", "y")]
        allow = [{"path": "a.py", "line": 'h = os.path.expanduser("~")', "reason": "CLI 預設值"}]
        self.assertEqual(len(verify(hits, allow)), 1)
        self.assertIn("a.py:9", verify(hits, allow)[0])

    def test_each_allow_entry_covers_one_hit(self):
        hits = [("a.py", 3, "h = x", "x"), ("a.py", 7, "h = x", "x")]
        allow = [{"path": "a.py", "line": "h = x", "reason": "r"}]
        self.assertEqual(len(verify(hits, allow)), 1)


if __name__ == "__main__":
    unittest.main()
