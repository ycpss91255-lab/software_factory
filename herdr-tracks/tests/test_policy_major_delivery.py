import json
import os
from pathlib import Path
import subprocess
import sys

import test_approve_in_process as fixtures
from test_policy_major_output import AuditDriver

GUARD = Path(__file__).resolve().parents[1] / "hooks/policy_guard.py"


class MajorDeliveryTest(fixtures.ApprovalCase):
    def test_lead_receives_the_record_written_by_the_hook(self):
        tmp = self.scenario({})
        ws = Path(tmp, "p_ws").resolve()
        wt = ws / "worktree/7/demo"
        for path in (wt, self.audit.parent):
            path.mkdir(parents=True)
        env = dict(PATH=os.defpath, HERDR_TRACKS_AGENT="1", HERDR_TRACKS_ROLE="builder",
                   HERDR_TRACKS_WS=str(ws), HERDR_TRACKS_WORKTREE=str(wt), HERDR_TRACKS_ISSUE="7",
                   HERDR_TRACKS_BOX=str(self.audit.parent.resolve()), HERDR_TRACKS_REPO="o/r")
        for command, code in (("git status", 0), ("git commit -m skip", 2), ("sudo ls", 2)):
            payload = dict(hook_event_name="PreToolUse", tool_name="Bash", cwd=str(wt),
                           tool_input={"command": command})
            hook = subprocess.run([sys.executable, "-I", str(GUARD)], input=json.dumps(payload), text=True,
                                  capture_output=True, cwd=wt, env=env)
            self.assertEqual(hook.returncode, code, hook.stdout + hook.stderr)
        wt.rmdir()
        self.screen = AuditDriver(self.audit)
        rc, result = self.cli(tmp)
        self.assertEqual(rc, 0, self.screen.comments[-1:])
        self.assertFalse(self.screen.reads)
        self.assertTrue(self.screen.reviewed)
        self.assertEqual([step for step, _ in self.screen.launches], [1])
        output = self.screen.launches[0][1]
        self.assertEqual(output.count("sudo ls"), 1)
        self.assertNotIn("git status", output)
        self.assertNotIn("git commit -m skip", output)
        self.assertIn("sudo ls", output)
        self.assertRegex(output, "系統權限|提權|提升權限|管理員")
        entries = [json.loads(line) for line in self.audit.read_text().splitlines()]
        options = [option for e in entries if e["target"] == "sudo ls" for option in e["options"]]
        self.assertGreaterEqual(len(options), 2)
        for option in options:
            self.assertIn(option, output)
