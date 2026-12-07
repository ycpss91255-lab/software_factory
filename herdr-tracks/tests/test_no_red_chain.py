import json
import unittest

import _paths  # noqa: F401
import lead_run  # noqa: E402
from test_lead_run import GOOD_BODY, FakeIO, finding, make, ok  # noqa: E402
from test_red_by_tester_chain import CHAIN, built_snap, chain_drive, names  # noqa: E402

DOC_SNAP = {"title": "t", "body": GOOD_BODY, "comments": [], "diff": "",
            "files": [{"path": "docs/research/a.md", "additions": 3, "deletions": 0}],
            "commits": [{"sha": "c" * 40, "subject": "docs(research): 研究結論（#7）", "body": "",
                         "author_email": "8+bld@users.noreply.github.com",
                         "files": [{"path": "docs/research/a.md", "additions": 3, "deletions": 0}]}]}
NO_RERUN = [{"id": i, "pass": True, "reason": "ok"} for i in ("requirements_met", "single_event", "evidence_verified")]


def doc_drive():
    d = chain_drive()
    d.on("review-spec", ok(finding("spec", checks=NO_RERUN)))
    return d


class LabelIO(FakeIO):
    def __init__(self, labels=("research",), **kw):
        super().__init__(**kw)
        self.labels = set(labels)
        self.asked = []

    def has_label(self, issue, label):
        self.asked.append((issue, label))
        return label in self.labels


class NoBehaviorChainTest(unittest.TestCase):
    def setUp(self):
        self.tmp = _paths.tmpdir()

    def run_doc(self, body="只改文件", **kw):
        r, d, _ = make(self.tmp, drive=doc_drive(), resolved=CHAIN, io=FakeIO(body=body, snap=DOC_SNAP), **kw)
        return r, d, r.verify(7)

    def test_no_behavior_plan_has_no_test_writer_and_no_red(self):
        r, _, _ = make(self.tmp, resolved=CHAIN, no_behavior=True)
        plan = lead_run.plan(r, "lead-acct")
        self.assertFalse(plan["red_by_test_writer"])
        self.assertFalse([s for s in plan["steps"] if "test-writer" in s["name"]])
        self.assertIn("i7-claude-tester", [s["name"] for s in plan["steps"]])

    def test_no_behavior_dispatches_the_builder_first_and_passes_without_red(self):
        _, d, res = self.run_doc(no_behavior=True)
        self.assertEqual(res["review"], "pass", res)
        self.assertFalse([n for n in names(d) if "test-writer" in n])
        self.assertEqual(names(d)[0], "i7-codex-builder")
        self.assertNotIn("不得修改紅燈 commit 的測試檔", d.tasks["i7-codex-builder"][0])

    def test_bypass_a_behavior_issue_still_dispatches_writers_and_requires_red(self):
        r, _, _ = make(self.tmp, resolved=CHAIN)
        plan = lead_run.plan(r, "lead-acct")
        self.assertTrue(plan["red_by_test_writer"])
        self.assertEqual(plan["steps"][0]["name"], "i7-codex-test-writer")
        _, d, res = self.run_doc(body=None)
        self.assertEqual(names(d)[0], "i7-codex-test-writer")
        self.assertFalse(res["gates_ok"])
        self.assertIn("commit_chain", res["feedback"])
        r, _, _ = make(self.tmp, drive=chain_drive(), resolved=CHAIN, io=FakeIO(snap=built_snap("bld")))
        self.assertIn("red_by_test_writer", r.verify(7)["feedback"])


class ResearchLabelChainTest(unittest.TestCase):
    def setUp(self):
        self.tmp = _paths.tmpdir()

    def test_research_label_plan_has_no_test_writer_and_no_red(self):
        r, _, _ = make(self.tmp, resolved=CHAIN, io=LabelIO())
        plan = lead_run.plan(r, "lead-acct")
        self.assertFalse(plan["red_by_test_writer"])
        self.assertFalse([s for s in plan["steps"] if "test-writer" in s["name"]])
        self.assertIn("i7-claude-tester", [s["name"] for s in plan["steps"]])

    def test_research_label_without_flag_dispatches_the_builder_first_and_passes_without_red(self):
        io = LabelIO(body="只研究", snap=DOC_SNAP)
        r, d, _ = make(self.tmp, drive=doc_drive(), resolved=CHAIN, io=io, skip_issue_lint=True)
        res = r.verify(7)
        self.assertEqual(res["review"], "pass", res)
        self.assertEqual(names(d)[0], "i7-codex-builder")
        self.assertFalse([n for n in names(d) if "test-writer" in n])

    def test_research_label_is_checked_even_when_the_seam_block_is_skipped(self):
        io = LabelIO(body="只研究", snap=DOC_SNAP)
        r, d, _ = make(self.tmp, drive=doc_drive(), resolved=CHAIN, io=io, issue_lint_since=100)
        res = r.verify(7)
        self.assertIn((7, "research"), io.asked)
        self.assertEqual(res["review"], "pass", res)
        self.assertEqual(names(d)[0], "i7-codex-builder")

    def test_bypass_other_labels_still_dispatch_writers(self):
        r, _, _ = make(self.tmp, resolved=CHAIN, io=LabelIO(labels=("bug",)))
        plan = lead_run.plan(r, "lead-acct")
        self.assertTrue(plan["red_by_test_writer"])
        self.assertEqual(plan["steps"][0]["name"], "i7-codex-test-writer")


if __name__ == "__main__":
    unittest.main()
