"""repo 內不寫死家目錄或全域設定路徑（#391，上層 #382）。

強制方式：本測試。原始碼掃描 herdr-tracks 的程式目錄（tests/ 與 .md 文件除外），找出寫死的 `~/.claude`、`~/.codex`、
`~/.gemini`、`/home/<名稱>`、`expanduser("~")`；確實需要的用法列在 tests/home_paths_allow.toml，每條以「檔案 + 該行文字」
對應一處，並註明理由。
抓不到：執行期才組出的路徑（例如由環境變數、設定值或變數拼出）。"""
import ast
import os
import posixpath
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


def _fold(node):
    """把只由字串常數組成的運算式折成字串（+、f-string、os.path.join）；含變數或其他運算時回傳 None。"""
    if isinstance(node, ast.Constant):
        return node.value if isinstance(node.value, str) else None
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _fold(node.left), _fold(node.right)
        return None if left is None or right is None else left + right
    if isinstance(node, ast.JoinedStr):
        parts = []
        for v in node.values:
            if isinstance(v, ast.FormattedValue):
                if v.conversion != -1 or v.format_spec is not None:
                    return None
                v = v.value
            s = _fold(v)
            if s is None:
                return None
            parts.append(s)
        return "".join(parts)
    if isinstance(node, ast.Call) and _name(node.func) == "join" and node.args and not node.keywords:
        parts = [_fold(a) for a in node.args]
        return None if None in parts else posixpath.join(*parts)
    return None


def _name(func):
    if isinstance(func, ast.Attribute):
        return func.attr
    if isinstance(func, ast.Name):
        return func.id
    return None


def _scan_ast(text, path):
    """拼接組出的常數：折疊後再比對；expanduser 的參數折疊後是 "~" 也算。"""
    out = []
    try:
        tree = ast.parse(text, path)
    except SyntaxError:
        return out
    for node in ast.walk(tree):
        if isinstance(node, (ast.BinOp, ast.JoinedStr, ast.Call)):
            value = _fold(node)
            if value is not None:
                out += [(node.lineno, why) for why in match_text(value)]
        if isinstance(node, ast.Call) and _name(node.func) == "expanduser" and node.args and _fold(node.args[0]) == "~":
            out.append((node.lineno, '寫死 expanduser("~")'))
    return out


def scan_source(text, path="<snippet>"):
    """回傳 [(行號, 原因)]：逐行文字比對寫死的家目錄與全域設定路徑；.py 另以 AST 抓拼接組出的路徑。"""
    out = []
    for n, line in enumerate(text.splitlines(), 1):
        for why in match_text(line):
            out.append((n, why))
    if path == "<snippet>" or path.endswith(".py"):
        out += _scan_ast(text, path)
    return sorted(set(out))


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
    """解析允許清單：[[allow]] 的 path、line、reason；任何一條沒有理由就拋 ValueError。"""
    entries = list(tomllib.loads(text).get("allow", []))
    for a in entries:
        if not str(a.get("reason", "")).strip():
            raise ValueError(f"允許清單項目缺理由：{a.get('path')}：{str(a.get('line'))[:80]}")
    return entries


def read_allow(path=ALLOW_FILE):
    if not os.path.isfile(path):
        return []
    with open(path, encoding="utf-8") as f:
        return load_allow(f.read())


def verify(hits, allow):
    """回傳問題清單：沒有允許項目對應的命中，以及對不到任何命中的過期允許項目。每個允許項目只抵一處命中。"""
    pool = [(a.get("path"), a.get("line")) for a in allow]
    problems = []
    for rel, n, line, why in hits:
        key = (rel, line)
        if key in pool:
            pool.remove(key)
        else:
            problems.append(f"{rel}:{n} {why}：{line[:80]}")
    problems += [f"允許清單項目對不到命中（過期）：{rel}：{str(line)[:80]}" for rel, line in pool]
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

    def test_allow_entry_without_reason_is_rejected(self):
        for body in ('[[allow]]\npath = "a.py"\nline = "x"\n',
                     '[[allow]]\npath = "a.py"\nline = "x"\nreason = ""\n',
                     '[[allow]]\npath = "a.py"\nline = "x"\nreason = "  "\n'):
            with self.subTest(body=body), self.assertRaises(ValueError):
                load_allow(body)

    def test_real_allowlist_entries_all_have_reason(self):
        entries = read_allow()
        self.assertTrue(entries)
        for a in entries:
            self.assertTrue(str(a.get("reason", "")).strip(), a)

    def test_unused_allow_entry_is_reported(self):
        hits = [("a.py", 3, "h = x", "x")]
        allow = [{"path": "a.py", "line": "h = x", "reason": "r"}, {"path": "a.py", "line": "gone", "reason": "r"}]
        problems = verify(hits, allow)
        self.assertEqual(len(problems), 1)
        self.assertIn("gone", problems[0])

    def test_each_allow_entry_covers_one_hit(self):
        hits = [("a.py", 3, "h = x", "x"), ("a.py", 7, "h = x", "x")]
        allow = [{"path": "a.py", "line": "h = x", "reason": "r"}]
        self.assertEqual(len(verify(hits, allow)), 1)


if __name__ == "__main__":
    unittest.main()
