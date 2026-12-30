import sys
import tempfile
import unittest
from pathlib import Path

import _paths  # noqa: F401
from single_issue_hook import TOKEN, pull, verdict

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "gates"))
import pr_gates  # noqa: E402


class NonDefaultTest(unittest.TestCase):
    def test_lead_premerge(self):
        with tempfile.TemporaryDirectory() as cwd:
            gh = Path(cwd, "gh")
            gh.write_text("""#!/bin/sh
case "$1 $2" in
    "repo view") case "$*" in
        *--jq*|*" -q "*) echo agent ;;
        *) echo '{"defaultBranchRef":{"name":"agent"}}' ;;
    esac ;;
    "auth token") echo demo ;;
    "pr view") echo "$REPLY" ;;
    *) exit 1 ;;
esac
""")
            gh.chmod(0o755)
            for base, body, denied in (("milestone/v1.0.0", "Closes #7", False),
                                       ("milestone/v1.0.0", "Closes #7, Fixes #8", True),
                                       ("agent", "Closes #7", True)):
                pr = dict(pull([]), baseRefName=base, body=body)
                with self.subTest(base=base, body=body, seam="gate"):
                    snapshot = dict(pr, defaultBranchRef={"name": "agent"})
                    self.assertEqual(pr_gates.gate_closes(snapshot)["status"], "fail" if denied else "pass")
                with self.subTest(base=base, body=body, seam="hook"):
                    got, reason = verdict(TOKEN + "gh pr merge 12 --merge", cwd, reply=pr,
                                          HERDR_TRACKS_AGENT="1", HERDR_TRACKS_ROLE="admin",
                                          HERDR_TRACKS_ISSUE="7", HERDR_TRACKS_REPO="o/r")
                    self.assertEqual(got, denied, reason)
