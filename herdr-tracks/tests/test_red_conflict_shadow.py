import test_red_conflict as red
from test_merge_base import Repo


class RedConflictShadowTest(Repo):
    path = red.RedConflictTest.path
    common = ("import unittest\n\n\nclass CommonTest(unittest.TestCase):\n"
              "    def test_common(self):\n        self.assertEqual(1, 1)\n")
    ours = ("\n\nclass FeatureTest(unittest.TestCase):\n"
            "    def test_feature(self):\n        self.assertEqual(2, 2)\n")
    theirs = ("\n\nclass FeatureTest(unittest.TestCase):\n"
              "    def test_base(self):\n        self.assertEqual(4, 4)\n")
    start = red.RedConflictTest.start
    stage = red.RedConflictTest.stage
    handoff = red.RedConflictTest.handoff

    def test_writer_cannot_shadow_a_test_class_with_the_other_side(self):
        self.start()
        self.stage(self.path, self.common + self.ours + self.theirs)
        rc, res, text = self.main()
        self.assertEqual(rc, 2, text)
        self.assertEqual(res["status"], "refused")
        self.assertEqual(self.head(), self.before)

    def test_writer_cannot_shadow_a_method_inside_one_class(self):
        self.common = self.common.replace("CommonTest", "SharedTest")
        self.ours = "\n    def test_value(self):\n        self.assertEqual(2, 2)\n"
        self.theirs = "\n    def test_value(self):\n        self.assertEqual(4, 4)\n"
        self.start()
        self.stage(self.path, self.common + self.ours + self.theirs)
        rc, res, text = self.main()
        self.assertEqual(rc, 2, text)
        self.assertEqual(res["status"], "refused")
        self.assertEqual(self.head(), self.before)

    def test_writer_can_keep_one_method_name_in_two_classes(self):
        self.theirs = self.theirs.replace("FeatureTest", "BaseTest").replace("test_base", "test_feature")
        self.both = self.common + self.ours + self.theirs
        self.start()
        self.handoff()
        rc, res, text = self.main()
        self.assertEqual(rc, 0, text)
        self.assertEqual(res["status"], "merged")
        self.assertEqual(self.parents(), [self.before, self.target])
        self.assertEqual(self.git(self.wt, "show", "HEAD:" + self.path), self.both.strip())
