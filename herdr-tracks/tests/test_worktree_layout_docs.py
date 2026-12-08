import glob
import os
import re
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
HT = os.path.abspath(os.path.join(HERE, ".."))
WT_TOOLS = os.path.abspath(os.path.join(HERE, "..", "..", "worktree-tools"))


def read(*parts):
    with open(os.path.join(HT, *parts), encoding="utf-8") as f:
        return f.read()


def doc_files():
    out = glob.glob(os.path.join(HT, "**", "*.md"), recursive=True) + glob.glob(os.path.join(HT, "*.toml"))
    out += glob.glob(os.path.join(HT, "..", "skills", "**", "*.md"), recursive=True)
    out += [os.path.join(WT_TOOLS, "README.md")]
    return [p for p in out if os.path.relpath(p, HT).split(os.sep)[0] != "tests"]


class WorktreeLayoutDocsTest(unittest.TestCase):
    def test_doc_scan_covers_the_skill_sources(self):
        skills = os.path.realpath(os.path.join(HT, "..", "skills"))
        self.assertTrue(any(os.path.realpath(p).startswith(skills + os.sep) for p in doc_files()), skills)

    def test_worktree_doc_describes_the_two_level_layout_and_enforcement(self):
        doc = read("..", "skills", "tdd-workflow", "references", "worktree.md")
        for needle in ("worktree/<issue>/<slug>", "agent_harness", "第二層", "fix/1073-review", "worktree/1073/review", "--check-path",
                       "--issue", "整組", "過渡", "worktree-prune.sh", "<name>_ws/.box", "#238"):
            self.assertIn(needle, doc, needle)

    def test_legacy_mentions_are_marked_as_transition(self):
        bad = []
        for p in doc_files():
            with open(p, encoding="utf-8") as f:
                for n, line in enumerate(f, 1):
                    if re.search(r"\.worktree(?!s)", line) and not re.search(r"舊|過渡|legacy", line):
                        bad.append(f"{os.path.relpath(p, HT)}:{n}")
        self.assertEqual(bad, [])

    def test_dir_name_overrides_are_gone_from_docs(self):
        for p in doc_files():
            with open(p, encoding="utf-8") as f:
                for n, line in enumerate(f, 1):
                    where = f"{os.path.relpath(p, HT)}:{n}"
                    if "WT_DIR_NAME" in line:
                        self.assertRegex(line, r"舊|不再|拒絕|不支援", where)
                    if re.search(r"worktree_dir", line):
                        self.assertRegex(line, r"不再|忽略|舊", where)
                    if "wtDir" in line:
                        self.assertRegex(line, r"固定", where)

    def test_config_example_has_no_worktree_dir_setting(self):
        self.assertNotRegex(read("config.example.toml"), r"(?m)^#?\s*worktree_dir\s*=")
        self.assertIn("worktree/<issue>/<slug>", read("config.example.toml"))

    def test_boundaries_doc_shows_the_two_level_trust_rule(self):
        doc = read("..", "skills", "tdd-workflow", "references", "boundaries.md")
        self.assertIn('lead = ["{ws}/worktree/*/*"]', doc)
        self.assertIn("[trust_remove]", doc)
        self.assertNotIn("{worktree_dir}", doc)

    def test_other_docs_use_the_new_layout(self):
        for rel, needle in ((("..", "skills", "tdd-workflow", "SKILL.md"), "worktree/<issue>/<slug>"),
                            (("..", "skills", "tdd-workflow", "references", "cleanup.md"), "--issue"),
                            (("..", "skills", "tdd-workflow", "references", "preflight.md"), "worktree/<issue>/<slug>"),
                            (("..", "skills", "tdd-workflow-init", "references", "init-settings.md"), "worktree/<issue>/<slug>"),
                            (("..", "skills", "tdd-workflow-init", "references", "install.md"), "worktree/init/"),
                            (("..", "skills", "tdd-workflow", "references", "rules.md"), "worktree/<issue>/<slug>"),
                            (("..", "skills", "tdd-workflow", "references", "boundaries.md"), "worktree/<issue>/<slug>")):
            self.assertIn(needle, read(*rel), "/".join(rel))

    def test_worktree_tools_readme_documents_add_and_prune_changes(self):
        with open(os.path.join(WT_TOOLS, "README.md"), encoding="utf-8") as f:
            doc = f.read()
        for needle in ("worktree/<issue>/<slug>", "--issue", "--check-path", "結束碼 4", "rmdir", "過渡"):
            self.assertIn(needle, doc, needle)


if __name__ == "__main__":
    unittest.main()
