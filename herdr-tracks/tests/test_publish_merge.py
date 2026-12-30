from pathlib import Path
import unittest

import _paths
from test_lead_run import FakeIO, SNAP, make


PUBLISH = ".github/workflows/publish-image.yml"
HEAD = "a" * 40


class PublishMergeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = _paths.tmpdir()
        self.config = Path(self.tmp) / "config.toml"
        self.config.write_text(f'[merge]\npublish_paths = ["{PUBLISH}"]\n')
        self.io = FakeIO(snap=dict(SNAP, head_sha=HEAD, comments=[], files=[
            dict(path="docs/readme.md", additions=1, deletions=0),
            dict(path=PUBLISH, additions=1, deletions=0),
        ]))

    def guard(self, pr=12):
        runner, drive, commands = make(self.tmp, io=self.io, config=str(self.config))
        head = self.io.snap["head_sha"]
        runner.ctx.update(pr=pr, head=head, round=1)
        reason = runner.merge_guard(7, dict(pr=pr, head_sha=head))
        self.assertEqual(drive.calls, [])
        self.assertFalse(any("full_suite.py" in str(cmd) for cmd in commands))
        return reason

    def test_only_publish_changes_hold_after_suite(self):
        publish = self.io.snap["files"].pop()
        self.assertIsNone(self.guard())
        self.io.snap["files"].append(publish)
        reason = self.guard()
        self.assertIsNotNone(reason)
        self.assertIn(PUBLISH, reason)
        self.assertIn("發布", reason)
        self.assertRegex(reason, "同意|核准|確認")

    def test_publish_consent_only_resumes_same_pr_and_head(self):
        consent = dict(author="bld", body=f"/approve-publish 12 {HEAD}")
        self.io.snap["comments"].append(consent)
        with self.subTest(author="builder"):
            self.assertIsNotNone(self.guard())
        self.io.snap["comments"].append(dict(consent, author="adm"))
        self.assertIsNone(self.guard())
        for pr, head in [(12, "b" * 40), (13, HEAD)]:
            with self.subTest(pr=pr):
                self.io.snap["head_sha"] = head
                reason = self.guard(pr)
                self.assertIsNotNone(reason)
                self.assertIn(PUBLISH, reason)
                self.assertRegex(reason, "同意|核准|確認")
