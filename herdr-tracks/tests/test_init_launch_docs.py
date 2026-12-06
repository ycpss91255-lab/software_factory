import os
import re
import unittest

import _paths  # noqa: F401
import use_check  # noqa: E402

SKILL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".agents", "skills", "tdd-workflow-init")


def read(*parts):
    with open(os.path.join(SKILL, *parts), encoding="utf-8") as f:
        return f.read()


class DocsTest(unittest.TestCase):
    def test_skill_md_describes_the_a_flow(self):
        doc = read("SKILL.md")
        for needle in ("init_launch.py", "`init` tab", "dry-run", "Enter", "use/use_check.py", "不代", "issue team"):
            self.assertIn(needle, doc, needle)

    def test_references_describe_the_launcher(self):
        for name in ("install.md", "init-settings.md"):
            doc = read("references", name)
            for needle in ("init_launch.py", "`init` tab", "Enter", "--print", "--herdr"):
                self.assertIn(needle, doc, f"{name}: {needle}")

    def test_docs_never_tell_the_agent_to_press_enter_or_pass_consent_flags_to_the_launcher(self):
        for doc in (read("SKILL.md"), read("references", "install.md"), read("references", "init-settings.md")):
            self.assertIsNone(re.search(r"init_launch\.py[^`\n]*--(?:apply|yes)\b", doc))

    def test_use_preflight_hint_points_at_the_launcher_and_still_leaves_consent_to_the_user(self):
        hint = use_check.check("/w/does-not-exist", "warn")["hint"]
        self.assertIn("init_launch.py", hint)
        self.assertIn("interactive mode", hint)
        self.assertNotIn("--apply", hint)
        self.assertNotIn("--yes", hint)


if __name__ == "__main__":
    unittest.main()
