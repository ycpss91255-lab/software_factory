"""A 流程的文件與提示（#292）：agent 先 dry-run 念出計畫，再執行 init_launch.py 把指令放進 `init` tab 的輸入列，
請使用者切過去按 Enter；完成後 agent 以 use/use_check.py 驗證。同意仍只來自使用者的終端機輸入。用詞「issue team」。"""
import os
import unittest

import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import use_check  # noqa: E402

SKILL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "skills", "tdd-workflow-init")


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
            for line in doc.splitlines():
                if "init_launch.py" in line:
                    self.assertNotIn("--apply", line)
                    self.assertNotIn("--yes", line)

    def test_use_preflight_hint_points_at_the_launcher_and_still_leaves_consent_to_the_user(self):
        hint = use_check.check("/w/does-not-exist", "warn")["hint"]
        self.assertIn("init_launch.py", hint)
        self.assertIn("interactive mode", hint)
        self.assertNotIn("--apply", hint)
        self.assertNotIn("--yes", hint)


if __name__ == "__main__":
    unittest.main()
