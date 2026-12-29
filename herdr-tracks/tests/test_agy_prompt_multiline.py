import unittest
from pathlib import Path

import _paths
import approvals
import policy
from test_agy_prompt import PROMPT
from test_approvals import CTX, CWD, FakeHerdr

WS, BOX = CTX["ws"], CTX["box"]
OPEN_PR = (f"python3 -I {WS}/.herdr-tracks/app/use/open_pr.py --config\n"
           f"{WS}/sf.toml --worktree {CWD} --title-file\n"
           f"{BOX}/i946-pr-title.txt --body-file {BOX}/i946-pr-body.md")


class AgyMultilineEntryTest(unittest.TestCase):
    def test_open_pr_wrapped_over_three_lines_is_approved_once(self):
        pane = FakeHerdr(PROMPT.format(command=OPEN_PR))
        audit = Path(_paths.tmpdir()) / "audit.jsonl"
        result = approvals.handle(policy.load(), "builder", "agy", "i7-codex-builder",
                                  CTX, CWD, pane, str(audit))
        self.assertEqual(result["action"], "approved")
        self.assertIn(pane.keys(), [[("p9", "1")], [("p9", "enter")]])
        self.assertEqual(len(audit.read_text().splitlines()), 1)


if __name__ == "__main__":
    unittest.main()
