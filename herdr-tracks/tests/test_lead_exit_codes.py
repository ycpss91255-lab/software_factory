import os
import re
import unittest

import _paths  # noqa: F401
import lead  # noqa: E402

REF = os.path.join(os.path.dirname(__file__), "..", "..", ".agents", "skills", "tdd-workflow", "references")
CMD = "python3 -I /t/lead_run.py --config /c.toml --issue 7 --slug demo"


def read(name):
    with open(os.path.join(REF, name), encoding="utf-8") as f:
        return f.read()


def exit_rows(doc):
    return {m.group(1): m.group(0) for m in re.finditer(r"(?m)^\| (\d) \|.*$", doc)}


class PromptExitCodeTest(unittest.TestCase):
    def setUp(self):
        self.p = lead.prompt(7, "/c.toml", cmd=CMD)

    def test_prompt_explains_use_preflight_exit_6(self):
        self.assertRegex(self.p, r"6 = use 預檢未過")
        self.assertIn("init", self.p)

    def test_prompt_explains_sandbox_exit_7_and_relays_report(self):
        self.assertRegex(self.p, r"7 = 沙箱預檢擋下")
        tail = self.p[self.p.index("7 = 沙箱預檢擋下"):]
        self.assertIn("report", tail)
        self.assertIn("coordinator", tail)


class LeadMdExitTableTest(unittest.TestCase):
    def test_table_lists_6_and_7(self):
        rows = exit_rows(read("lead.md"))
        self.assertIn("6", rows)
        self.assertIn("7", rows)
        self.assertIn("report", rows["7"])
        self.assertIn("coordinator", rows["7"])


if __name__ == "__main__":
    unittest.main()
