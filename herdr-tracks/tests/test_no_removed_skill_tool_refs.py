import os
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.realpath(os.path.join(HERE, "..", ".."))
TOKEN = "init" + "_skills"
SKIP_DIRS = {".git", "__pycache__"}
TEXT_EXT = {".py", ".md", ".toml", ".yml", ".yaml", ".json", ".txt", ".sh", ".cfg", ".ini", ""}


def offenders(root):
    out = []
    for d, dirs, names in os.walk(root):
        dirs[:] = [x for x in dirs if x not in SKIP_DIRS]
        for n in names:
            p = os.path.join(d, n)
            if os.path.islink(p) or os.path.splitext(n)[1] not in TEXT_EXT:
                continue
            rel = os.path.relpath(p, root)
            if TOKEN in n:
                out.append(rel)
                continue
            try:
                with open(p, encoding="utf-8") as f:
                    if TOKEN in f.read():
                        out.append(rel)
            except (UnicodeDecodeError, OSError):
                continue
    return sorted(out)


class NoRemovedSkillToolRefsTest(unittest.TestCase):
    def test_scan_covers_skill_docs_templates_and_code(self):
        for rel in ("skills/tdd-workflow-init/SKILL.md", "skills/tdd-workflow-init/templates", "herdr-tracks/init"):
            self.assertTrue(os.path.exists(os.path.join(REPO, rel)), rel)

    def test_scan_catches_doc_skill_and_template_refs(self):
        with tempfile.TemporaryDirectory() as t:
            for rel in ("docs/a.md", "skills/x/SKILL.md", "skills/x/templates/b.yml", "init/c.toml"):
                os.makedirs(os.path.dirname(os.path.join(t, rel)), exist_ok=True)
                with open(os.path.join(t, rel), "w", encoding="utf-8") as f:
                    f.write(f"run {TOKEN}.py\n")
            self.assertEqual(len(offenders(t)), 4)

    def test_repo_has_no_reference_to_the_removed_tool(self):
        self.assertEqual(offenders(REPO), [])


if __name__ == "__main__":
    unittest.main()
