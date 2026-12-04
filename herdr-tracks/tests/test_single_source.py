"""流程規則單一來源（#316）：JS 流程腳本已移除，規則與交接驗證只在 Python 核心各有一份。

掃描（強制方式）：
- herdr-tracks/ 底下不得有 JS／TS 腳本（規則文字不得再有第二份）；
- 文件、程式、設定不得再引用 codex-herdr-tracks.js 或 workflow_harness（已不是入口）；
- 交接區塊的欄位與狀態列舉只定義在 use/handoff.py（其他檔一律呼叫 handoff.validate）。
抓不到：repo 外仍有人手動保留或呼叫舊的 JS 副本。
"""
import os
import re
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))   # repo 根目錄

SCAN_EXT = (".py", ".md", ".toml", ".sh", ".txt", ".yml", ".yaml", ".json")
SKIP_DIRS = {".git", "__pycache__", "node_modules"}
SELF = os.path.basename(__file__)
# 以片段組合，避免本檔自己命中
STALE_REFS = ("codex-herdr-tracks" + ".js", "workflow" + "_harness")
HANDOFF_OWNER = os.path.join("herdr-tracks", "use", "handoff.py")
# 交接欄位 tuple（"phase", "role", "issue", "pr", "head_sha" … 依序）或狀態列舉（"ok", "blocked", "failed"）的定義
HANDOFF_DEF = re.compile(
    r"""["']phase["']\s*,\s*["']role["']\s*,\s*["']issue["']\s*,\s*["']pr["']\s*,"""
    r"""|\(\s*["']ok["']\s*,\s*["']blocked["']\s*,\s*["']failed["']\s*\)""")


def _files(root):
    for d, dirs, files in os.walk(root):
        dirs[:] = sorted(x for x in dirs if x not in SKIP_DIRS)
        for f in sorted(files):
            if f == SELF or not f.endswith(SCAN_EXT + (".js",)):
                continue
            p = os.path.join(d, f)
            with open(p, encoding="utf-8", errors="replace") as fh:
                yield os.path.relpath(p, root), fh.read()


def scan_js(root):
    """JS 流程腳本與其引用：回傳違規清單 [(相對路徑, 原因)]；空清單表示沒有第二份規則。"""
    out = []
    top = os.path.join(root, "herdr-tracks")
    for d, dirs, files in os.walk(top):
        dirs[:] = sorted(x for x in dirs if x not in SKIP_DIRS)
        for f in sorted(files):
            if f.endswith((".js", ".mjs", ".cjs", ".ts")):
                out.append((os.path.relpath(os.path.join(d, f), root), "JS 流程腳本（規則第二份）"))
    for rel, text in _files(root):
        for ref in STALE_REFS:
            if ref in text:
                out.append((rel, f"引用已移除的 {ref}"))
    return out


def scan_handoff(root):
    """交接欄位與狀態列舉只定義在 use/handoff.py：回傳違規清單 [(相對路徑, 原因)]。"""
    return [(rel, "另行定義交接欄位或狀態（應呼叫 use/handoff.py）") for rel, text in _files(root)
            if rel.endswith(".py") and rel != HANDOFF_OWNER and HANDOFF_DEF.search(text)]


def _write(root, rel, text):
    p = os.path.join(root, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)


class SingleSourceTest(unittest.TestCase):
    def test_repo_has_no_js_entry(self):
        self.assertEqual(scan_js(ROOT), [])

    def test_repo_defines_handoff_once(self):
        self.assertEqual(scan_handoff(ROOT), [])

    def test_bypass_rule_text_added_in_js_is_caught(self):
        with tempfile.TemporaryDirectory() as d:
            _write(d, "herdr-tracks/workflow/x.js", "const RULES = `合併規則：只允許 merge commit`\n")
            self.assertIn(("herdr-tracks/workflow/x.js", "JS 流程腳本（規則第二份）"), scan_js(d))

    def test_bypass_js_outside_workflow_dir_is_caught(self):
        with tempfile.TemporaryDirectory() as d:
            _write(d, "herdr-tracks/use/flow.mjs", "export const RULES = '不 squash、不 rebase'\n")
            _write(d, "herdr-tracks/tests/harness.ts", "// 假流程\n")
            got = {rel for rel, why in scan_js(d) if why == "JS 流程腳本（規則第二份）"}
            self.assertEqual(got, {"herdr-tracks/use/flow.mjs", "herdr-tracks/tests/harness.ts"})

    def test_bypass_reference_to_js_entry_is_caught(self):
        with tempfile.TemporaryDirectory() as d:
            _write(d, "herdr-tracks/skills/a.md", "以 Workflow 工具執行 workflow/" + STALE_REFS[0] + "\n")
            _write(d, "herdr-tracks/tests/t.py", "HARNESS = '" + STALE_REFS[1] + ".js'\n")
            got = {rel for rel, _ in scan_js(d)}
            self.assertEqual(got, {"herdr-tracks/skills/a.md", "herdr-tracks/tests/t.py"})

    def test_bypass_second_handoff_validator_is_caught(self):
        with tempfile.TemporaryDirectory() as d:
            _write(d, "herdr-tracks/gates/g.py", 'KEYS = ("phase", "role", "issue", "pr", "head_sha")\n')
            _write(d, "herdr-tracks/gates/h.py", 'STATUS = ("ok", "blocked", "failed")\n')
            _write(d, HANDOFF_OWNER, 'KEYS = ("phase", "role", "issue", "pr", "head_sha")\n'
                                     'STATUSES = ("ok", "blocked", "failed")\n')
            got = {rel for rel, _ in scan_handoff(d)}
            self.assertEqual(got, {"herdr-tracks/gates/g.py", "herdr-tracks/gates/h.py"})


if __name__ == "__main__":
    unittest.main()
