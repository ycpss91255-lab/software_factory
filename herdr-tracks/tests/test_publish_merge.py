import json
from pathlib import Path
import unittest

import _paths
import lead
import lead_run
from _snapshot_gh import snapshot_reply
from test_lead import FakeIO as LeadIO
from test_lead_run import FakeIO, SNAP, make
from test_review_handoff_gate import GOOD, cmt
from test_two_stage_review import TWO, called, two_stage


PUBLISH = ".github/workflows/publish-image.yml"
SITE = "site/README.md"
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

    def test_renaming_publish_workflow_requires_consent_for_old_path(self):
        new = ".github/workflows/build.yml"
        renamed = dict(filename=new, previous_filename=PUBLISH, status="renamed",
                       additions=0, deletions=0)

        class GitHub:
            def gh(self, *args):
                if args[:2] in (("pr", "view"), ("api", "graphql")):
                    file = dict(path=new, additions=0, deletions=0)
                    if "changeType" in " ".join(args):
                        file["changeType"] = "RENAMED"
                    return snapshot_reply(args, dict(commits=[dict(oid=HEAD)], files=[file]))
                if args[:2] == ("pr", "diff"):
                    return (f"diff --git a/{PUBLISH} b/{new}\nsimilarity index 100%\n"
                            f"rename from {PUBLISH}\nrename to {new}\n")
                if f"repos/o/r/commits/{HEAD}" in args:
                    return json.dumps(dict(commit=dict(message="改名"), files=[renamed]))
                if any("pulls/12/files" in arg for arg in args):
                    return json.dumps([[renamed]] if "--slurp" in args else [renamed])
                raise AssertionError(args)

        self.io.snap = lead_run.fetch_snapshot(GitHub(), "o/r", 12)
        reason = self.guard()
        self.assertIsNotNone(reason)
        self.assertIn(PUBLISH, reason)
        self.assertRegex(reason, "同意|核准|確認")
        self.io.snap["comments"].append(dict(author="adm", body=f"/approve-publish 12 {HEAD}"))
        self.assertIsNone(self.guard())

    def test_rename_holds_only_for_listed_paths_changed_by_pr(self):
        self.config.write_text(f'[merge]\npublish_paths = ["{PUBLISH}", "{SITE}"]\n')

        def rename(old, new):
            return dict(filename=new, previous_filename=old, status="renamed", additions=0, deletions=0)

        class GitHub:
            def __init__(self, changed, from_base):
                self.changed, self.from_base = changed, from_base

            def gh(self, *args):
                old, new = self.changed["previous_filename"], self.changed["filename"]
                if args[:2] in (("pr", "view"), ("api", "graphql")):
                    file = dict(path=new, additions=0, deletions=0)
                    if "changeType" in " ".join(args):
                        file["changeType"] = "RENAMED"
                    return snapshot_reply(args, dict(commits=[dict(oid="c" * 40), dict(oid=HEAD)], files=[file]))
                if args[:2] == ("pr", "diff"):
                    return (f"diff --git a/{old} b/{new}\nsimilarity index 100%\n"
                            f"rename from {old}\nrename to {new}\n")
                if f"repos/o/r/commits/{'c' * 40}" in args:
                    return json.dumps(dict(commit=dict(message="改名"), files=[self.changed]))
                if f"repos/o/r/commits/{HEAD}" in args:
                    return json.dumps(dict(commit=dict(message="合併 agent"), files=[self.from_base],
                                           parents=[dict(sha="c" * 40), dict(sha="d" * 40)]))
                if any("/compare/" in arg for arg in args):
                    return json.dumps(dict(files=[self.from_base]))
                if any("pulls/12/files" in arg for arg in args):
                    return json.dumps([[self.changed]] if "--slurp" in args else [self.changed])
                raise AssertionError(args)

        from_base = rename(PUBLISH, ".github/workflows/build.yml")
        self.io.snap = lead_run.fetch_snapshot(GitHub(rename("docs/a.md", "docs/b.md"), from_base), "o/r", 12)
        self.assertIsNone(self.guard())
        from_base = rename("docs/a.md", "docs/b.md")
        self.io.snap = lead_run.fetch_snapshot(GitHub(rename(PUBLISH, SITE), from_base), "o/r", 12)
        reason = self.guard()
        self.assertIsNotNone(reason)
        self.assertIn(SITE, reason)
        self.assertIn(PUBLISH, reason)

    def test_lead_cannot_consent_to_publish(self):
        self.io.snap["comments"].append(dict(author="lead-acct", body=f"/approve-publish 12 {HEAD}"))
        reason = self.guard()
        self.assertIsNotNone(reason)
        self.assertIn(PUBLISH, reason)


class PublishResumeTest(unittest.TestCase):
    def setUp(self):
        self.s = two_stage()
        self.config = Path(self.s.tmp) / "config.toml"
        self.config.write_text(f'[merge]\npublish_paths = ["{SITE}"]\n')
        self.suites = []
        self.s.io.pr_binding = lambda pr: dict(repo="o/r", pr=pr, base="agent", head_sha=HEAD, head_ref="feat/7-demo")
        self.s.io.gh = lambda *args: json.dumps([self.suites[-1:]])
        self.s.io.snap = dict(self.s.io.snap, head_sha=HEAD, comments=[], files=[
            dict(path="README.md", additions=1, deletions=0)])
        self.s.drive.after_start = self.started

    def started(self, name):
        if "review-final" in name:
            self.s.io.snap["comments"].append(
                cmt(dict(GOOD, head_sha=HEAD), author="fin-acct", prose="## final-r1 最後把關"))

    def run_suite(self):
        self.suites.append(dict(context="full-suite", state="success", creator=dict(login="fin-acct"),
                                description="test --all (exit 0) tests=1"))
        return 0, "test --all (exit 0) tests=1"

    def run_issue(self):
        runner, _, _ = make(self.s.tmp, drive=self.s.drive, io=self.s.io, herdr_run=self.s.fh, resolved=TWO,
                            config=str(self.config), clock=lambda: 100.0, patch_id_fn=lambda: "p1")
        shell = runner.sh
        runner.sh = lambda argv, **kw: (self.run_suite() if any(str(arg).endswith("full_suite.py") for arg in argv)
                                        else shell(argv, **kw))
        if self.suites:
            runner.ctx.update(pr=12, built=True)
        io = LeadIO([])
        io.verify = runner.verify
        io.merge_guard = runner.merge_guard
        io.merge = lambda issue, binding: LeadIO.merge(io, issue)
        result = lead.run_issue(7, io)
        return result["status"], io.log, "\n".join(io.comments)

    def test_consent_resumes_merge_without_repeating_review_or_suite(self):
        self.s.io.snap["files"].append(dict(path=SITE, additions=1, deletions=0))
        status, log, comments = self.run_issue()
        self.assertEqual(len(self.suites), 1, comments)
        self.assertNotIn("merge", log)
        self.assertNotEqual(status, "done")
        self.assertIn(SITE, comments)
        agents = called(self.s)
        self.s.io.snap["comments"].append(dict(author="adm", body=f"/approve-publish 12 {HEAD}"))
        status, log, comments = self.run_issue()
        self.assertEqual(status, "done", comments)
        self.assertIn("merge", log)
        self.assertEqual(called(self.s), agents)
        self.assertEqual(len(self.suites), 1)
