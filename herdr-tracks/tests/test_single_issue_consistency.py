import sys
import tempfile
import unittest
from pathlib import Path

import _paths  # noqa: F401
from single_issue_hook import TOKEN, fake_gh, pull, verdict

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "gates"))
import pr_gates  # noqa: E402

ADMIN = {"HERDR_TRACKS_AGENT": "1", "HERDR_TRACKS_ROLE": "admin", "HERDR_TRACKS_ISSUE": "7", "HERDR_TRACKS_REPO": "o/r"}
CASES = (
    ([7], "Merge branch 'agent' into fix/7-demo", False),
    ([7], "Merge remote-tracking branch 'origin/agent' into fix/7-demo", False),
    ([7], "Merge branch 'fix/8-other' into fix/7-demo", True),
    ([7], "Merge remote-tracking branch 'origin/fix/8-other' into fix/7-demo", True),
    ([], "demo", True),
)


class ConsistencyTest(unittest.TestCase):
    def test_gate(self):
        for refs, subject, denied in CASES:
            with self.subTest(refs=refs, subject=subject):
                snapshot = pull(refs)
                parents = ["a" * 40, "b" * 40] if subject.startswith("Merge") else ["a" * 40]
                snapshot["commits"] = [{"sha": "c" * 40, "subject": subject, "body": "", "parents": parents, "files": []}]
                rows = {row["name"]: row["status"] for row in pr_gates.evaluate(snapshot)}
                self.assertEqual(rows["closes_exactly_one"], "fail" if denied else "pass")

    def test_hook(self):
        with tempfile.TemporaryDirectory() as cwd:
            fake_gh(cwd)
            for refs, subject, denied in CASES:
                with self.subTest(refs=refs, subject=subject):
                    got, reason = verdict(TOKEN + "gh pr merge 12 --merge", cwd, reply=pull(refs, (subject, "")), **ADMIN)
                    self.assertEqual(got, denied, reason)
