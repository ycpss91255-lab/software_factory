"""Spec 審查的重跑須附產物（#315）：evidence_verified 通過時要有紅、綠各一次重跑的指令、退出碼與輸出摘要，缺則不算通過。
全部用假的 reviewer 輸出與假 PR 快照，不連 GitHub 與 herdr。"""
import copy
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import _paths  # noqa: F401,E402
import lead_run  # noqa: E402
import test_gates  # noqa: E402
from test_lead_run import PASS_CHECKS, FakeDrive, FakeIO, GOOD_BUILD, finding, make  # noqa: E402

RERUN = {"red": {"command": "python3 -I -m unittest tests.test_a", "exit_code": 1, "output": "FAILED (failures=1)"},
         "green": {"command": "python3 -I -m unittest tests.test_a", "exit_code": 0, "output": "OK"}}


def spec(rerun="keep", passed=True):
    checks = copy.deepcopy(PASS_CHECKS["spec"])
    for c in checks:
        if c["id"] == "evidence_verified":
            c["pass"] = passed
            c.pop("rerun", None)
            if rerun is not None:
                c["rerun"] = copy.deepcopy(RERUN) if rerun == "keep" else rerun
    return finding("spec", checks=checks)


def with_field(side, key, value):
    r = copy.deepcopy(RERUN)
    if value is KeyError:
        r[side].pop(key)
    else:
        r[side][key] = value
    return r


def ok(obj):
    return 0, {"status": "ok", "result": obj, "cached": False}


class RerunArtifactTest(unittest.TestCase):
    def check(self, s, need=True):
        return lead_run.review_result([s, finding("standards")], need_rerun=need)

    def test_full_artifact_passes(self):
        ok_, fb = self.check(spec())
        self.assertTrue(ok_, fb)

    def test_missing_rerun_fails(self):
        ok_, fb = self.check(spec(rerun=None))
        self.assertFalse(ok_)
        self.assertIn("evidence_verified", fb)

    def test_default_requires_rerun(self):
        ok_, _ = lead_run.review_result([spec(rerun=None), finding("standards")])
        self.assertFalse(ok_)

    def test_bypass_conclusion_only(self):
        for bad in ("重跑過了，紅失敗綠通過", {}, {"red": {}, "green": {}}, [RERUN["red"], RERUN["green"]]):
            with self.subTest(rerun=bad):
                self.assertFalse(self.check(spec(rerun=bad))[0])

    def test_each_field_required(self):
        for side in ("red", "green"):
            for key, value in (("command", ""), ("command", "  "), ("command", KeyError), ("exit_code", KeyError),
                               ("exit_code", "1"), ("exit_code", True), ("exit_code", None),
                               ("output", ""), ("output", KeyError)):
                with self.subTest(side=side, key=key, value=value):
                    ok_, fb = self.check(spec(rerun=with_field(side, key, value)))
                    self.assertFalse(ok_)
                    self.assertIn(side, fb)

    def test_one_side_missing(self):
        for side in ("red", "green"):
            r = copy.deepcopy(RERUN)
            r.pop(side)
            with self.subTest(missing=side):
                self.assertFalse(self.check(spec(rerun=r))[0])

    def test_red_must_fail_and_green_must_pass(self):
        self.assertFalse(self.check(spec(rerun=with_field("red", "exit_code", 0)))[0])
        self.assertFalse(self.check(spec(rerun=with_field("green", "exit_code", 1)))[0])

    def test_docs_only_needs_no_rerun(self):
        ok_, fb = self.check(spec(rerun=None), need=False)
        self.assertTrue(ok_, fb)

    def test_failed_check_still_reported_once(self):
        ok_, fb = self.check(spec(rerun=None, passed=False))
        self.assertFalse(ok_)
        self.assertEqual(fb.count("evidence_verified"), 1)

    def test_schema_allows_optional_rerun(self):
        item = lead_run.FIND_SCHEMA["properties"]["checks"]["items"]
        self.assertIn("rerun", item["properties"])
        self.assertNotIn("rerun", item["required"])

    def test_spec_task_asks_for_artifact(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        r, _, _ = make(tmp)
        task = r.review_task("spec", 12)
        for word in ("rerun", "指令", "退出碼", "輸出摘要"):
            self.assertIn(word, task)


class VerifyRerunTest(unittest.TestCase):
    """verify 依 PR 快照判定是否改到行為：改到行為才要求重跑產物，純文件 PR 不要求。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def run_verify(self, snap, spec_result):
        d = FakeDrive()
        d.on("builder", ok(GOOD_BUILD))
        d.on("review-spec", ok(spec_result))
        d.on("review-standards", ok(finding("standards")))
        d.on("tester", ok(finding("tester")))
        r, _, _ = make(self.tmp, drive=d, io=FakeIO(snap=snap))
        return r.verify(7)

    def test_behavior_pr_without_rerun_returns(self):
        res = self.run_verify(test_gates.pr(), spec(rerun=None))
        self.assertTrue(res["gates_ok"])
        self.assertEqual(res["review"], "return")
        self.assertIn("evidence_verified", res["feedback"])

    def test_behavior_pr_with_rerun_passes(self):
        res = self.run_verify(test_gates.pr(), spec())
        self.assertEqual(res["review"], "pass", res.get("feedback"))

    def test_docs_only_pr_without_rerun_passes(self):
        res = self.run_verify(FakeIO().snap, spec(rerun=None))
        self.assertEqual(res["review"], "pass", res.get("feedback"))


if __name__ == "__main__":
    unittest.main()
