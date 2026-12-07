import json
import unittest

import _paths  # noqa: F401
import approvals  # noqa: E402
import policy  # noqa: E402

AGENT = "i403-codex-review-spec-r3"
HASH = "9d2cc744dbbbe63b"
COMMENT = f"/ws/.box/{AGENT}.{HASH}.comment.md"
RESULT = f"/ws/.box/{AGENT}.{HASH}.result.json"
CWD = "/ws/src"
CTX = {"box": "/ws/.box", "ws": "/ws", "agent": AGENT, "result_hash": HASH}
PILOT_AUDIT = ('{"ts": "2026-12-07T20:34:16Z", "role": "reviewer", "type": "edit", "action": "rejected", '
               '"verdict": "deny", "class": "contract", "rule": "role", '
               '"target": "/ws/.box/i403-codex-review-spec-r3.9d2cc744dbbbe63b.comment.mdDestination: '
               '/ws/.box/i403-codex-review-...", "basis": "角色 reviewer 不可寫檔（#346）：檔案編輯已拒絕"}')

PROMPT = """• Added {a} (+12 -0)
    1 +## Spec review
• Added {b} (+23 -0)
    1 +{{
  Would you like to make the following edits?

  Description: Apply proposed file edits
{dest}

› 1. Yes, proceed (y)
  2. Yes, and don't ask again for these files (a)
  3. No, and tell Codex what to do differently (esc)

  Press enter to confirm or esc to cancel
"""


def screen(dest, a=COMMENT, b=RESULT):
    return PROMPT.format(a=a, b=b, dest="\n".join(dest))


def wrap(path, width):
    return [path[i:i + width] for i in range(0, len(path), width)]


INLINE = [f"  Destination: {COMMENT}", f"  Destination: {RESULT}"]
NEXT_LINE = ["  Destination:", f"  {COMMENT}", "  Destination:", f"  {RESULT}"]
WRAPPED = (["  Destination:"] + ["  " + x for x in wrap(COMMENT, 40)]
           + ["  Destination:"] + ["  " + x for x in wrap(RESULT, 40)])


class MultiDestinationTest(unittest.TestCase):
    def setUp(self):
        self.pol = policy.load()

    def parse(self, dest, **kw):
        p = approvals.parse_prompt(screen(dest, **kw))
        self.assertEqual(p["type"], "edit")
        return p

    def test_pilot_fixture_glued_second_destination(self):
        target = json.loads(PILOT_AUDIT)["target"]
        self.assertIn(".comment.mdDestination: ", target)

    def test_each_destination_line_is_a_separate_path(self):
        for dest in (INLINE, NEXT_LINE, WRAPPED):
            self.assertEqual(self.parse(dest)["paths"], [COMMENT, RESULT], dest)

    def test_reviewer_own_comment_and_result_in_one_patch_approved(self):
        for dest in (INLINE, NEXT_LINE, WRAPPED):
            v = approvals.classify_prompt(self.pol, "reviewer", self.parse(dest), CTX, CWD)
            self.assertEqual(v[0], "approve", (dest, v))

    def test_bypass_second_destination_outside_own_files_rejected(self):
        other = "/ws/src/herdr-tracks/use/approvals.py"
        for dest in ([f"  Destination: {COMMENT}", f"  Destination: {other}"],
                     ["  Destination:", f"  {COMMENT}", "  Destination:", f"  {other}"]):
            p = self.parse(dest, b=other)
            self.assertEqual(p["paths"], [COMMENT, other], dest)
            v = approvals.classify_prompt(self.pol, "reviewer", p, CTX, CWD)
            self.assertEqual((v[0], v[3]), ("reject", "role"), (dest, v))


if __name__ == "__main__":
    unittest.main()
