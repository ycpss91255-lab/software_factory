import os
import sys
import unittest

import _paths  # noqa: F401
import tool_paths  # noqa: E402
import ws_harness  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "init"))
sys.path.insert(0, os.path.join(HERE, "..", "use"))
REPO = os.path.realpath(os.path.join(HERE, "..", ".."))
SOURCE = os.path.join(REPO, "skills")


class SkillSourceDirTest(unittest.TestCase):
    def test_skill_sources_are_real_directories_under_skills(self):
        for n in ws_harness.SKILLS:
            d = os.path.join(SOURCE, n)
            self.assertTrue(os.path.isdir(d) and not os.path.islink(d), d)
            self.assertTrue(os.path.isfile(os.path.join(d, "SKILL.md")), d)

    def test_repo_no_longer_has_agents_skills(self):
        self.assertFalse(os.path.lexists(os.path.join(REPO, ".agents", "skills")))

    def test_repo_has_no_claude_harness(self):
        for rel in ((".claude", "settings.json"), (".claude", "skills")):
            self.assertFalse(os.path.lexists(os.path.join(REPO, *rel)), rel)

    def test_checkout_skills_dir_is_the_source_dir(self):
        self.assertEqual(os.path.realpath(tool_paths.skills_dir()), SOURCE)

    def test_init_installs_from_the_source_dir(self):
        self.assertEqual(os.path.realpath(ws_harness.SKILLS_SRC), SOURCE)
        self.assertTrue(os.path.realpath(ws_harness.AGENTS_TEMPLATE).startswith(SOURCE + os.sep))

    def test_install_destination_in_the_ws_is_unchanged(self):
        dests = {rel for rel, kind, _ in ws_harness.entries("/demo_ws")}
        for n in ws_harness.SKILLS:
            self.assertIn(os.path.join(".agents", "skills", n, "SKILL.md"), dests)

    def test_template_and_scan_defaults_follow_the_source_dir(self):
        import ghscan
        import init_templates
        self.assertTrue(os.path.realpath(init_templates.DEFAULT_TEMPLATES).startswith(SOURCE + os.sep))
        self.assertIn(SOURCE, [os.path.realpath(r) for r in ghscan.default_roots()])


if __name__ == "__main__":
    unittest.main()
