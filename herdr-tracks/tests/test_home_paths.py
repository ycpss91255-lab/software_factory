import sys
import tomllib
import unittest
from collections import Counter
from importlib import import_module
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
ALLOW = Path(__file__).with_name("home_paths_allow.toml")
sys.path.insert(0, str(ROOT / "gates"))


def allowances(source):
    entries = Counter()
    for entry in tomllib.loads(source).get("allow", []):
        reason = entry.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError(f"允許清單項目缺理由：{entry.get('path')}")
        entries[entry["path"], entry["line"]] += 1
    return entries


class HomePathTest(unittest.TestCase):
    def scan(self, source, suffix):
        try:
            scanner = import_module("home_paths")
        except ModuleNotFoundError as error:
            if error.name != "home_paths":
                raise
            self.fail("缺少產品掃描器 gates/home_paths.py")
        return scanner.matching_lines(source, suffix)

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
            for number in self.scan(source, path.suffix):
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
                self.assertEqual(self.scan(source, ".py"), [1])

    def test_percent_formatting(self):
        source = 'p = "%s/%s" % ("~", ".codex")\nq = "%s/%s" % (config.home, ".codex")'
        self.assertEqual(self.scan(source, ".py"), [1])

    def test_str_format(self):
        source = 'p = "{home}/{}".format(".gemini", home="~")\nq = "{}/{}".format(config.home, ".gemini")'
        self.assertEqual(self.scan(source, ".py"), [1])

    def test_adjacent_string_literals(self):
        source = 'p = "~/" ".claude"\nq = ("/ho"\n     "me/example")'
        self.assertEqual(self.scan(source, ".py"), [1, 2])

    def test_path_division(self):
        source = 'p = Path("~") / ".claude"\nq = Path(config.home) / ".claude"'
        self.assertEqual(self.scan(source, ".py"), [1])

    def test_non_python_sources(self):
        cases = (
            (".toml", 'a = "~/.gemini/settings.json"\nb = "{home}/.gemini"\nc = "~/.codex"'),
            ("", 'x=1\ncat ~/.claude/settings.json\ncat "$HOME/.claude/settings.json"\nls /ho' + 'me/example/.codex'),
        )
        expected = {".toml": [1, 3], "": [2, 4]}
        for suffix, source in cases:
            with self.subTest(suffix=suffix):
                self.assertEqual(self.scan(source, suffix), expected[suffix])

    def test_runtime_paths_are_outside_the_source_scan(self):
        source = 'p = os.path.join(os.environ["HOME"], ".claude")\nq = os.path.expanduser(config.home)'
        self.assertEqual(self.scan(source, ".py"), [])

    def test_allowance_requires_nonblank_reason(self):
        entry = '[[allow]]\npath = "example.py"\nline = "p = x"\n'
        for reason in ("", 'reason = ""', 'reason = "  "', "reason = 1"):
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, "缺理由"):
                allowances(entry + reason)

    def test_string_join(self):
        source = 'p = "".join(["~/", ".claude"])\nq = "".join([config.home, "/.claude"])'
        self.assertEqual(self.scan(source, ".py"), [1])

    def test_shell_adjacent_fragments(self):
        source = 'cat ~/".claude"/x\ncat "/ho"me/x\ncat "$HOME"/".claude"/x'
        self.assertEqual(self.scan(source, ""), [1, 2])

    def test_dockerfile_shell_adjacent_fragments(self):
        source = 'RUN cat ~/".claude"/x\nRUN cat "/ho"me/x\nRUN cat "$HOME"/".claude"/x'
        self.assertEqual(self.scan(source, ".agent"), [1, 2])

    def test_scan_continues_after_format_attribute_error(self):
        source = 'p = "{0.x}".format("a")\nq = "~/" + ".claude"'
        self.assertEqual(self.scan(source, ".py"), [2])

    def test_scan_continues_after_format_index_type_error(self):
        source = 'p = "{0[x]}".format("a")\nq = "~/" + ".codex"'
        self.assertEqual(self.scan(source, ".py"), [2])

    def test_pathlib_expanduser_of_home(self):
        source = 'p = Path("~").expanduser()\nq = Path(config.home).expanduser()\nr = pathlib.Path("~" + "").expanduser()'
        self.assertEqual(self.scan(source, ".py"), [1, 3])

    def test_fstring_str_conversion(self):
        source = 'p = f"{\'~/\'!s}.claude"\nq = f"{\'~\'!s}/{\'.codex\'!s}"\nr = f"{config.home!s}/.claude"'
        self.assertEqual(self.scan(source, ".py"), [1, 2])

    def test_shell_literal_quote_inside_other_quotes(self):
        source = '''echo "/ho'me/x"\necho '/ho"me/x'\ncat ~/".claude"/x\ncat ~/'.claude'/x\ncat "/ho"'me'/x'''
        for suffix in ("", ".agent"):
            with self.subTest(suffix=suffix):
                self.assertEqual(self.scan(source, suffix), [3, 4, 5])

    def test_join_on_constant_separator_expression(self):
        source = ('p = ("" + "").join(["~/", ".claude"])\nq = (\'\' + \'\' + \'\').join((\'~/\', \'.gemini\'))\n'
                  'r = ("" + "").join([config.home, "/.claude"])')
        self.assertEqual(self.scan(source, ".py"), [1, 2])

    def test_percent_named_formatting_with_literal_dict(self):
        source = ('p = "%(h)s/.codex" % {"h": "~"}\nq = \'%(h)s/%(d)s\' % {\'d\': \'.claude\', \'h\': \'~\'}\n'
                  'r = "%(h)s/.codex" % {"h": config.home}\ns = "%(h)s/.codex" % {**config.dirs}')
        self.assertEqual(self.scan(source, ".py"), [1, 2])

    def test_expanduser_path_keyword(self):
        source = ('p = os.path.expanduser(path="~")\nq = expanduser(path=\'~\' + \'\')\n'
                  'r = os.path.expanduser(path=config.home)\ns = os.path.expanduser(**config.kw)')
        self.assertEqual(self.scan(source, ".py"), [1, 2])
