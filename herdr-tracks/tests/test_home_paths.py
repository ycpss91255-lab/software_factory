import ast
import posixpath
import re
import tomllib
import unittest
from collections import Counter
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
ALLOW = Path(__file__).with_name("home_paths_allow.toml")
HOME_PATH = re.compile(r"(?:~|\$HOME|\$\{HOME\})/\.(?:claude|codex|gemini)\b|/home/[\w.-]+")
EXPAND_HOME = re.compile(r"""\bexpanduser\(\s*(['"])~\1\s*\)""")


def constant_text(node):
    match node:
        case ast.Constant(value=str() as value):
            return value
        case ast.BinOp(left=left, op=ast.Add(), right=right):
            parts = [constant_text(left), constant_text(right)]
        case ast.JoinedStr(values=values):
            parts = [constant_text(value) for value in values]
        case ast.FormattedValue(value=value, conversion=-1, format_spec=None):
            return constant_text(value)
        case ast.Call(func=ast.Attribute(attr="join"), args=args, keywords=[]) if args:
            parts = [constant_text(arg) for arg in args]
            return posixpath.join(*parts) if None not in parts else None
        case _:
            return None
    return "".join(parts) if None not in parts else None


def matching_lines(source, suffix):
    numbers = {
        number for number, line in enumerate(source.splitlines(), 1)
        if HOME_PATH.search(line) or EXPAND_HOME.search(line)
    }
    if suffix == ".py":
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, (ast.BinOp, ast.JoinedStr, ast.Call)):
                value = constant_text(node)
                if value is not None and HOME_PATH.search(value):
                    numbers.add(node.lineno)
            if isinstance(node, ast.Call) and node.args:
                name = getattr(node.func, "attr", getattr(node.func, "id", None))
                if name == "expanduser" and constant_text(node.args[0]) == "~":
                    numbers.add(node.lineno)
    return sorted(numbers)


def allowances(source):
    entries = Counter()
    for entry in tomllib.loads(source).get("allow", []):
        reason = entry.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError(f"允許清單項目缺理由：{entry.get('path')}")
        entries[entry["path"], entry["line"]] += 1
    return entries


class HomePathTest(unittest.TestCase):
    def test_tree_has_no_unexplained_home_paths(self):
        allowed = allowances(ALLOW.read_text(encoding="utf-8")) if ALLOW.is_file() else Counter()
        violations = []
        for path in sorted(ROOT.rglob("*")):
            relative = path.relative_to(ROOT)
            if relative.parts[0] == "tests" or "__pycache__" in relative.parts:
                continue
            if not path.is_file() or path.suffix in {".md", ".pyc"}:
                continue
            source = path.read_text(encoding="utf-8")
            lines = source.splitlines()
            for number in matching_lines(source, path.suffix):
                key = (relative.as_posix(), lines[number - 1].strip())
                if allowed[key]:
                    allowed[key] -= 1
                else:
                    violations.append(f"{relative}:{number} 有未註明理由的家目錄路徑")
        self.assertFalse(violations, "\n" + "\n".join(violations))

    def test_source_patterns(self):
        samples = (
            'p = "~/.claude/settings.json"',
            'p = "~/.codex/config.toml"',
            'p = "~/.gemini/settings.json"',
            'p = "' + "/ho" + 'me/example/config"',
            'p = os.path.expanduser("~")',
            'p = "~/" + ".claude"',
            'p = os.path.join("~", ".codex")',
            'p = f"~/.{\'gemini\'}"',
            'p = os.path.expanduser("~" + "")',
        )
        for source in samples:
            with self.subTest(source=source):
                self.assertEqual(matching_lines(source, ".py"), [1])

    def test_percent_formatting(self):
        source = 'p = "%s/%s" % ("~", ".codex")\nq = "%s/%s" % (config.home, ".codex")'
        self.assertEqual(matching_lines(source, ".py"), [1])

    def test_str_format(self):
        source = 'p = "{home}/{}".format(".gemini", home="~")\nq = "{}/{}".format(config.home, ".gemini")'
        self.assertEqual(matching_lines(source, ".py"), [1])

    def test_adjacent_string_literals(self):
        source = 'p = "~/" ".claude"\nq = ("/ho"\n     "me/example")'
        self.assertEqual(matching_lines(source, ".py"), [1, 2])

    def test_path_division(self):
        source = 'p = Path("~") / ".claude"\nq = Path(config.home) / ".claude"'
        self.assertEqual(matching_lines(source, ".py"), [1])

    def test_runtime_paths_are_outside_the_source_scan(self):
        source = 'p = os.path.join(os.environ["HOME"], ".claude")\nq = os.path.expanduser(config.home)'
        self.assertEqual(matching_lines(source, ".py"), [])

    def test_allowance_requires_nonblank_reason(self):
        entry = '[[allow]]\npath = "example.py"\nline = "p = x"\n'
        for reason in ("", 'reason = ""', 'reason = "  "', "reason = 1"):
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, "缺理由"):
                allowances(entry + reason)
