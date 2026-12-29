import os
import re
import shutil
import tempfile
import unittest

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
MAX_LINES = 120
SOURCE = re.compile(r"#\d+")
REQUIRED = (
    ("紅綠分開 commit", "紅綠分開 commit", ("#226", "取代 #82 規則 4")),
    ("src 追整合分支", "`src` 追進行中的整合分支", ("#46",)),
    ("閘門範圍", "閘門範圍", ("#48",)),
    ("CODEOWNERS 鎖定", "以 CODEOWNERS", ("實際對本 repo 生效的 hook", "#48")),
)
RULES_MD = os.path.join(REPO, "skills", "tdd-workflow", "references", "rules.md")


def problems(root):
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


def required_problems(root):
    try:
        with open(os.path.join(root, "AGENTS.md"), encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        return ["AGENTS.md 無法讀取"]
    bullets = [ln for ln in lines if ln.lstrip().startswith("- ")]
    out = []
    for name, key, sources in REQUIRED:
        hits = [ln for ln in bullets if key in ln]
        if not hits:
            out.append(f"AGENTS.md 缺少原則：{name}")
        elif not any(all(src in ln for src in sources) for ln in hits):
            out.append(f"AGENTS.md 的原則「{name}」缺來源：{'、'.join(sources)}")
    return out


class RepoAgentsMdTest(unittest.TestCase):
    def test_repo_agents_md_structure(self):
        self.assertEqual(problems(REPO), [])

    def test_repo_agents_md_required_items(self):
        self.assertEqual(required_problems(REPO), [])

    def test_repo_agents_md_has_no_legacy_worktree_dir(self):
        with open(os.path.join(REPO, "AGENTS.md"), encoding="utf-8") as f:
            lines = f.read().splitlines()
        self.assertEqual([n for n, ln in enumerate(lines, 1) if ".worktree" in ln], [])

    def test_repo_agents_md_states_issue_worktree_layout(self):
        with open(os.path.join(REPO, "AGENTS.md"), encoding="utf-8") as f:
            lines = f.read().splitlines()
        hits = [ln for ln in lines if ln.startswith("- ") and "worktree/<issue" in ln
                and "<slug>" in ln and "#238" in ln]
        self.assertTrue(hits, "AGENTS.md 沒有引用 #238 的 worktree/<issue>/<slug> 條文")


class RequiredBypassTest(unittest.TestCase):
    ITEMS = (
        "- 紅綠分開 commit：先紅後綠，取代 #82 規則 4（#226）\n",
        "- `src` 追進行中的整合分支：目前為 `agent`（#46）\n",
        "- 閘門範圍：`.github/` 屬閘門（#48）\n",
        "- 以 CODEOWNERS 鎖定實際對本 repo 生效的 hook 設定（#48）\n",
    )

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="agents-md-req-")
        self.addCleanup(shutil.rmtree, self.root, True)

    def check(self, items):
        with open(os.path.join(self.root, "AGENTS.md"), "w", encoding="utf-8") as f:
            f.write("# 原則\n\n" + "".join(items))
        return required_problems(self.root)

    def test_all_items_with_sources_pass(self):
        self.assertEqual(self.check(self.ITEMS), [])

    def test_bypass_missing_item_fails(self):
        for i, (name, _, _) in enumerate(REQUIRED):
            items = [x for j, x in enumerate(self.ITEMS) if j != i]
            self.assertEqual(self.check(items), [f"AGENTS.md 缺少原則：{name}"])

    def test_bypass_missing_source_fails(self):
        for i, (name, _, sources) in enumerate(REQUIRED):
            for src in sources:
                items = list(self.ITEMS)
                items[i] = items[i].replace(src, "")
                probs = self.check(items)
                self.assertEqual(len(probs), 1, probs)
                self.assertIn(f"「{name}」缺來源", probs[0])

    def test_bypass_item_outside_bullet_fails(self):
        items = [x[2:] for x in self.ITEMS]
        self.assertEqual(len(self.check(items)), len(REQUIRED))

    def test_missing_file_fails(self):
        self.assertEqual(required_problems(self.root), ["AGENTS.md 無法讀取"])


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


class RulesMdRedGreenTest(unittest.TestCase):
    def test_rules_md_states_decided_rule(self):
        with open(RULES_MD, encoding="utf-8") as f:
            text = f.read()
        self.assertNotIn("是否正式列為例外由 org 規劃決定", text)
        self.assertTrue(any("#226" in ln and "取代 #82 規則 4" in ln for ln in text.splitlines()))


if __name__ == "__main__":
    unittest.main()
