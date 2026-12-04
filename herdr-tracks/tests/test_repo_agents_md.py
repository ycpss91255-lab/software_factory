"""SF 本身的 AGENTS.md 結構檢查（#339）：repo 根目錄有非空的一般檔案 AGENTS.md（不超過 120 行），
每條原則（以「- 」開頭的清單項目）都附來源 issue 編號，CLAUDE.md 是指向 AGENTS.md 的相對符號連結。
只檢查結構，抓不到原則內容是否完整。"""
import os
import re
import shutil
import tempfile
import unittest

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
MAX_LINES = 120
SOURCE = re.compile(r"#\d+")


def problems(root):
    """回傳結構問題清單；空清單代表符合。"""
    out = []
    path = os.path.join(root, "AGENTS.md")
    if os.path.islink(path) or not os.path.isfile(path):
        return ["AGENTS.md 不存在或不是一般檔案"]
    with open(path, encoding="utf-8") as f:
        text = f.read()
    if not text.strip():
        out.append("AGENTS.md 是空的")
    lines = text.splitlines()
    if len(lines) > MAX_LINES:
        out.append(f"AGENTS.md 有 {len(lines)} 行，超過 {MAX_LINES} 行")
    bullets = [ln for ln in lines if ln.lstrip().startswith("- ")]
    if not bullets:
        out.append("AGENTS.md 沒有任何原則（「- 」清單項目）")
    for n, ln in enumerate(lines, 1):
        if ln.lstrip().startswith("- ") and not SOURCE.search(ln):
            out.append(f"AGENTS.md 第 {n} 行的原則沒有來源 issue：{ln.strip()}")
    link = os.path.join(root, "CLAUDE.md")
    if not os.path.islink(link):
        out.append("CLAUDE.md 不是符號連結")
    elif os.readlink(link) != "AGENTS.md":
        out.append(f"CLAUDE.md 指向 {os.readlink(link)}，不是相對路徑 AGENTS.md")
    return out


class RepoAgentsMdTest(unittest.TestCase):
    def test_repo_agents_md_structure(self):
        self.assertEqual(problems(REPO), [])


class BypassTest(unittest.TestCase):
    GOOD = "# 原則\n\n說明文字不算原則。\n\n- 只用 merge commit（#8）\n"

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="agents-md-")
        self.addCleanup(shutil.rmtree, self.root, True)

    def write(self, text):
        with open(os.path.join(self.root, "AGENTS.md"), "w", encoding="utf-8") as f:
            f.write(text)

    def test_good_fixture_passes(self):
        self.write(self.GOOD)
        os.symlink("AGENTS.md", os.path.join(self.root, "CLAUDE.md"))
        self.assertEqual(problems(self.root), [])

    def test_bypass_claude_md_regular_file_fails(self):
        self.write(self.GOOD)
        shutil.copy(os.path.join(self.root, "AGENTS.md"), os.path.join(self.root, "CLAUDE.md"))
        self.assertIn("CLAUDE.md 不是符號連結", problems(self.root))

    def test_bypass_principle_without_source_fails(self):
        self.write(self.GOOD + "- 沒有來源的原則\n")
        os.symlink("AGENTS.md", os.path.join(self.root, "CLAUDE.md"))
        self.assertTrue(any("沒有來源 issue" in p for p in problems(self.root)))

    def test_bypass_absolute_or_wrong_link_fails(self):
        self.write(self.GOOD)
        os.symlink(os.path.join(self.root, "AGENTS.md"), os.path.join(self.root, "CLAUDE.md"))
        self.assertTrue(any("不是相對路徑" in p for p in problems(self.root)))

    def test_bypass_missing_empty_or_too_long_fails(self):
        self.assertEqual(problems(self.root), ["AGENTS.md 不存在或不是一般檔案"])
        self.write("  \n")
        os.symlink("AGENTS.md", os.path.join(self.root, "CLAUDE.md"))
        self.assertIn("AGENTS.md 是空的", problems(self.root))
        self.write(self.GOOD + "說明\n" * MAX_LINES)
        self.assertTrue(any("超過" in p for p in problems(self.root)))

    def test_bypass_agents_md_symlink_fails(self):
        other = os.path.join(self.root, "real.md")
        with open(other, "w", encoding="utf-8") as f:
            f.write(self.GOOD)
        os.symlink("real.md", os.path.join(self.root, "AGENTS.md"))
        self.assertEqual(problems(self.root), ["AGENTS.md 不存在或不是一般檔案"])


if __name__ == "__main__":
    unittest.main()
