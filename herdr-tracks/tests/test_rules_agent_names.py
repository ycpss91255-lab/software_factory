import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _paths  # noqa: F401
from team_layout import role_of_agent  # noqa: E402


RULES = Path(__file__).resolve().parents[2] / "skills/tdd-workflow/references/rules.md"


def agent_examples(markdown):
    return re.findall(r"(?<![\w-])(?:[\w]+-)?i[0-9]+-[\w-]+", markdown, re.ASCII)


class RulesAgentNames(unittest.TestCase):
    def test_rules_use_current_agent_names(self):
        old = "i35-claude-supervisor"
        for sample in (f"| lead | {old} |", f"```\n{old}\n```", f"例如`{old}`"):
            self.assertEqual(agent_examples(sample), [old])
            self.assertIsNone(role_of_agent(agent_examples(sample)[0]))

        markdown = RULES.read_text(encoding="utf-8")
        names = agent_examples(markdown)
        self.assertTrue(names, "rules.md 缺少具體的 issue agent 名稱例子")
        self.assertEqual([name for name in names if role_of_agent(name) is None], [])
        aliases = [number for number, line in enumerate(markdown.splitlines(), 1)
                   if "supervisor" in line.lower()]
        self.assertEqual(aliases, [], "rules.md 仍使用舊別名 supervisor 的行號")
