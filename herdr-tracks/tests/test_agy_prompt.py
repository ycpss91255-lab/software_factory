import json
import unittest
from pathlib import Path

import _paths
import approvals
import policy
from test_approvals import CTX, CWD, FakeHerdr

REASON = "the auto-run safety check did not reach a decision"
COMMAND = f"python3 -I {CTX['ws']}/.herdr-tracks/app/use/merge_base.py --worktree\n{CWD}"
PROMPT = f"""Command
Reason: {REASON}
Requesting permission for:
   {{command}}
Run this command?
> 1. Yes, run command
  2. Yes, and always allow in this conversation for commands that start with …
  3. Yes, and always allow for commands that start with … (Persist to settings.json)
  4. No, cancel
"""


class ReflowPane(FakeHerdr):
    def __init__(self, prompt, command, wide_command=None):
        self.narrow = prompt.format(command=command)
        self.wide = prompt.replace("─" * 202, "─" * 260).format(
            command=command.replace("\n", " ") if wide_command is None else wide_command)
        self.widened = False
        super().__init__(self.narrow)

    def __call__(self, *args):
        result = super().__call__(*args)
        if args[:2] == ("pane", "neighbor"):
            return {"result": {"neighbor": {"neighbor_pane_id": "p8"}}}
        if args[:2] == ("pane", "resize") and args[args.index("--direction") + 1] in ("left", "right"):
            self.widened = args[args.index("--pane") + 1] == "p9"
            self.screen = self.wide if self.widened else self.narrow
        if args[:2] in (("pane", "layout"), ("pane", "resize")):
            ratio = 0.6 if self.widened else 0.5
            return {"result": {"layout": {"zoomed": False, "splits": [{"id": 1, "ratio": ratio}]}}}
        return result


class AgyPolicyTest(unittest.TestCase):
    def check_prompt(self, command, action):
        pane = ReflowPane(PROMPT, command)
        audit = Path(_paths.tmpdir()) / "audit.jsonl"
        result = approvals.handle(policy.load(), "builder", "agy", "i7-codex-builder",
                                  CTX, CWD, pane, str(audit))
        self.assertEqual(result["action"], action)
        entries = [json.loads(line) for line in audit.read_text().splitlines()]
        self.assertEqual([(e["action"], e["role"], e["type"]) for e in entries],
                         [(action, "builder", "command")])
        if command:
            self.assertEqual(entries[0]["target"], command.replace("\n", " "))
        return pane.keys(), result

    def test_wrapped_entry_approved_once(self):
        keys, _ = self.check_prompt(COMMAND, "approved")
        self.assertEqual(keys, [("p9", "1")])

    def test_policy_denial_cancels(self):
        keys, _ = self.check_prompt("git push origin agent", "rejected")
        self.assertEqual(keys, [("p9", "esc")])

    def test_escalation_includes_context_without_keys(self):
        keys, result = self.check_prompt("sudo ls", "escalate")
        self.assertEqual(keys, [])
        for detail in ("sudo ls", REASON, "p9"):
            self.assertIn(detail, json.dumps(result))

    def test_missing_command_never_sends_keys(self):
        keys, _ = self.check_prompt("", "escalate")
        self.assertEqual(keys, [])
