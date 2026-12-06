"""init 互動模式的文件與提示（#275）：互動模式與非互動旗標的差異、agent 為何不能代答、限制（偽 TTY）、
use 預檢的 hint 不再叫 agent 帶 --apply --yes。用詞「issue team」。"""
import os
import sys
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..")
import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import use_check  # noqa: E402


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class DocsTest(unittest.TestCase):
    def test_init_settings_has_the_interactive_section(self):
        doc = read("..", ".agents", "skills", "tdd-workflow-init", "references", "init-settings.md")
        self.assertIn("## init 互動模式（#275）", doc)
        sec = doc.split("## init 互動模式（#275）", 1)[1]
        for needle in ("互動模式", "y／n／跳過", "預覽", "非互動腳本", "--apply --yes", "HERDR_TRACKS_AGENT", "AgentRefused",
                       "結束碼 3", "偽 TTY", "docker", "#154", "policy.default.toml", "issue team", "縮寫", "管線",
                       "agent 不能代答", "missing"):
            self.assertIn(needle, sec, needle)

    def test_install_and_skill_explain_the_two_ways(self):
        for parts in (("..", ".agents", "skills", "tdd-workflow-init", "references", "install.md"), ("..", ".agents", "skills", "tdd-workflow-init", "SKILL.md")):
            doc = read(*parts)
            for needle in ("互動模式", "非互動腳本", "終端機"):
                self.assertIn(needle, doc, f"{parts[-1]}: {needle}")
        self.assertIn("agent", read("..", ".agents", "skills", "tdd-workflow-init", "references", "install.md"))

    def test_boundaries_lists_the_policy_deny(self):
        doc = read("..", ".agents", "skills", "tdd-workflow", "references", "boundaries.md")
        self.assertIn("init.py", doc)
        self.assertIn("--apply", doc)

    def test_preflight_hint_text_points_to_the_interactive_mode(self):
        doc = read("..", ".agents", "skills", "tdd-workflow", "references", "preflight.md")
        self.assertIn("互動模式", doc)


class HintTest(unittest.TestCase):
    def test_use_check_hint_tells_the_user_to_run_the_interactive_mode_and_never_suggests_flags_to_the_agent(self):
        r = use_check._result("/w/demo_ws", True, ["x"], [], ["trust"])
        hint = r["hint"]
        self.assertIn("interactive mode", hint)
        self.assertIn("terminal", hint)
        self.assertIn("init.py --ws /w/demo_ws", hint)
        self.assertNotIn("--apply", hint)
        self.assertNotIn("--yes", hint)


if __name__ == "__main__":
    unittest.main()
