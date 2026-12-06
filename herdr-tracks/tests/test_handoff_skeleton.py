import json
import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
import _paths  # noqa: F401,E402
sys.path.insert(0, HERE)
import handoff  # noqa: E402
import test_lead_run as tlr  # noqa: E402

_JSON = re.compile(r"```json\s*\n(.*?)\n\s*```", re.S)


def skeleton_block(task):
    found = _JSON.findall(task)
    if not found:
        raise AssertionError("任務文字沒有交接 JSON 骨架")
    return json.loads(found[-1])


class SkeletonTest(unittest.TestCase):
    def test_skeleton_is_a_valid_block_with_exactly_the_protocol_keys(self):
        text = handoff.skeleton("test", "tester", 157, 349, "66aac5b", "0123456789abcdef")
        block = json.loads(_JSON.findall(text)[-1])
        self.assertEqual(handoff.validate(block), [])
        self.assertEqual(list(block), list(handoff.KEYS))
        self.assertEqual(block["task_hash"], "0123456789abcdef")

    def test_skeleton_without_task_hash_is_refused(self):
        for bad in ("", None):
            with self.assertRaises(ValueError):
                handoff.skeleton("test", "tester", 157, 349, "", bad)

    def test_copying_the_skeleton_with_an_identity_field_fails_validation(self):
        block = json.loads(_JSON.findall(handoff.skeleton("test", "tester", 157, 349, "", "h1"))[-1])
        block["id"] = "tester-r3"
        self.assertIn("未知欄位 id", handoff.validate(block))


class TaskSkeletonTest(unittest.TestCase):
    def setUp(self):
        self.tmp = _paths.tmpdir()
        self.r, _, _ = tlr.make(self.tmp)
        self.r.ctx.update(pr=12, round=3, head="66aac5bba55c4e74697f0b5d0176f73bbdead719", patch_id="p1")

    def test_tester_task_carries_the_skeleton_with_this_tasks_hash(self):
        t = self.r.review_task("tester", 12)
        b = skeleton_block(t)
        self.assertEqual(handoff.validate(b), [])
        self.assertEqual((b["phase"], b["role"], b["issue"], b["pr"]), ("test", "tester", 7, 12))
        self.assertEqual(b["head_sha"], "66aac5bba55c4e74697f0b5d0176f73bbdead719")
        self.assertRegex(b["task_hash"], r"^[0-9a-f]{16}$")
        self.assertIn(b["task_hash"], t.replace(json.dumps(b["task_hash"]), ""))
        self.assertIn("tester-r3", t)
        self.assertIn("不得新增", t)

    def test_reviewer_tasks_carry_the_reviewer_skeleton(self):
        for axis in ("spec", "standards"):
            b = skeleton_block(self.r.review_task(axis, 12))
            self.assertEqual(handoff.validate(b), [])
            self.assertEqual((b["phase"], b["role"]), ("review", "reviewer"))

    def test_builder_task_carries_the_skeleton(self):
        b = skeleton_block(self.r.build_task())
        self.assertEqual(handoff.validate(b), [])
        self.assertEqual((b["phase"], b["role"], b["issue"]), ("build", "builder", 7))
        fb = skeleton_block(self.r.build_task("1. [major] a.py: 壞了"))
        self.assertEqual((fb["phase"], fb["role"]), ("fix", "builder"))
        self.assertNotEqual(b["task_hash"], fb["task_hash"])

    def test_task_hash_is_stable_across_rebuilds_and_differs_per_axis(self):
        self.assertEqual(self.r.review_task("tester", 12), self.r.review_task("tester", 12))
        hashes = {skeleton_block(self.r.review_task(a, 12))["task_hash"] for a in ("spec", "standards", "tester")}
        self.assertEqual(len(hashes), 3)


if __name__ == "__main__":
    unittest.main()
