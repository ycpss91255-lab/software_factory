import os
import re
import shutil
import tempfile
import unittest

from test_ws_tool_paths import install

try:
    from skill_prose_paths import prose_arguments
except ModuleNotFoundError as exc:
    if exc.name != "skill_prose_paths":
        raise

    def prose_arguments(text):
        return []

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
SKILLS = os.path.join(REPO, "skills")
COMMAND = re.compile(r"\bpython3?(?:\.\d+)?(?:[\s\\]+-[A-Za-z]+)*[\s\\]+[\"']?([^\s\"'`|（）]+\.py)\b")


def commands(text):
    scripts = [(text.count("\n", 0, m.start()) + 1, m.group(1)) for m in COMMAND.finditer(text)]
    return scripts + prose_arguments(text)


def unresolved(text, ws):
    out = []
    for line, script in commands(text):
        path = script.replace("\\", "/")
        for name, root in (("<ws>/", ws), ("<clone>/", REPO)):
            if path.startswith(name):
                path = os.path.join(root, path[len(name):])
        if not os.path.isfile(os.path.join(ws, path)):
            out.append((line, script))
    return out


class SkillCommandPathsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.ws = os.path.join(self.tmp, "demo_ws")
        os.makedirs(self.ws)
        install(self.ws)

    def test_every_script_in_skill_commands_exists_from_ws(self):
        found, bad = 0, []
        for folder, _, names in os.walk(SKILLS):
            for name in sorted(names):
                path = os.path.join(folder, name)
                with open(path, encoding="utf-8") as f:
                    text = f.read()
                found += len(commands(text))
                bad += [f"{os.path.relpath(path, REPO)}:{line} {script}" for line, script in unresolved(text, self.ws)]
        self.assertTrue(found, "沒有掃描到任何指令")
        self.assertFalse(bad, "從 <ws> 執行找不到檔案：\n" + "\n".join(bad))

    def test_unresolved_path_is_found_in_every_markdown_form(self):
        samples = {
            "表格": "| 預檢 | python3 -I use/preflight.py a.toml |",
            "表格內的行內程式碼": "| 預檢 | `python3 -I use/preflight.py` |",
            "程式碼區塊": "```bash\npython3 -I use/preflight.py a.toml\n```",
            "行內程式碼": "先跑 `python3 -I use/preflight.py a.toml`。",
            "沒有 -I": "`python3 use/preflight.py`",
            "環境變數前綴": "`GH_TOKEN=x python3 -I use/preflight.py`",
            "換行接續": "```\npython3 -I \\\n  use/preflight.py\n```",
            "引號": 'python3 -I "use/preflight.py"',
        }
        for form, text in samples.items():
            with self.subTest(form=form):
                self.assertEqual([script for _, script in unresolved(text, self.ws)], ["use/preflight.py"])

    def test_prose_flags_report_only_unresolved_arguments(self):
        trust = "herdr-tracks/shared/trust.py"
        samples = {
            "lead.md 行內程式碼": (
                "- 清理時 `cleanup.py` 帶 `--trust-script herdr-tracks/shared/trust.py`"
                "（以 trust 模組的實際位置解析，#373），移除該 worktree 的信任記錄；沒給 `--config` 就不帶。",
                trust,
            ),
            "表格": ("| 清理 | --trust-script herdr-tracks/shared/trust.py |", trust),
            "行內參數": ("預檢時帶 --script herdr-tracks/use/preflight.py。", "herdr-tracks/use/preflight.py"),
        }
        for form, (text, script) in samples.items():
            with self.subTest(form=form):
                source = f"原始碼位於 `{script}`。"
                installed = text.replace("herdr-tracks/", ".herdr-tracks/app/")
                self.assertEqual(unresolved("\n".join((source, text, installed)), self.ws), [(2, script)])

    def test_prose_flags_in_code_block_and_equals_form_are_found(self):
        script = "herdr-tracks/shared/trust.py"
        samples = {
            "程式碼區塊": f"```\ncleanup.py --trust-script {script}\n```",
            "等號": f"清理時帶 `--trust-script={script}`。",
            "表格內的行內程式碼": f"| 清理 | `--trust-script {script}` |",
        }
        for form, text in samples.items():
            with self.subTest(form=form):
                found = [s for _, s in unresolved(text, self.ws)]
                self.assertEqual(found, [script])

    def test_paths_outside_use_and_missing_files_are_found(self):
        for script in ("shared/policy.py", "herdr-tracks/use/preflight.py", "herdr-tracks\\shared\\trust.py",
                       "<ws>/.herdr-tracks/app/use/no_such.py", "<clone>/herdr-tracks/init/no_such.py", "<x>/use/preflight.py"):
            with self.subTest(script=script):
                self.assertEqual(unresolved(f"`python3 -I {script}`", self.ws), [(1, script)])

    def test_resolvable_paths_and_plain_mentions_are_accepted(self):
        for text in ("`python3 -I .herdr-tracks/app/use/preflight.py a.toml`",
                     "`python3 -I <ws>/.herdr-tracks/app/use/preflight.py`",
                     "`python3 -I <clone>/herdr-tracks/init/init.py --ws <ws>`",
                     "唯一入口是 `use/coordinator.py dispatch`",
                     "`python3 -I -m unittest discover -s tests -p test_x.py`"):
            with self.subTest(text=text):
                self.assertEqual(unresolved(text, self.ws), [])


if __name__ == "__main__":
    unittest.main()
