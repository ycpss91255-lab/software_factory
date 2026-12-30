import unittest

from test_accept_replay import DISCOVER, TEST_CALC, ReplayRepo, red_message


class LateGreenTest(unittest.TestCase):
    def test_missing_file_completed_by_later_green(self):
        r = ReplayRepo(self)
        red = r.red()
        first = r.green(red, body="from addition import add\n")
        last = r.green(red, rel="addition.py")

        status, out = r.replay()

        self.assertEqual(status, 0, out)
        self.assertIn(f"紅 {red[:12]} 綠 {last[:12]}：通過", out)
        self.assertIn(first[:12], out)
        self.assertIn("已由後面的提交補齊", out)

    def test_short_reference_after_merge_replaces_full_reference(self):
        r = ReplayRepo(self)
        red = r.red()
        first = r.green(red, body="def add(a, b): return -1\n")
        r.write("notes", "base update\n")
        r.commit("docs: 更新說明（#1）")
        r.git("merge", "--no-edit", "base", cwd=r.wt)
        last = r.green(red[:9])

        status, out = r.replay()

        self.assertEqual(status, 0, out)
        self.assertIn(first[:12], out)
        self.assertIn(f"紅 {red[:12]} 綠 {last[:12]}：通過", out)
        self.assertIn("已由後面的提交補齊", out)

    def test_whitespace_only_last_green_cannot_fall_back_to_pass(self):
        r = ReplayRepo(self)
        red = r.red()
        first = r.green(red)
        broken = "def add(a, b): return -1\n"
        middle = r.green(red, body=broken)
        last = r.green(red, body=broken + "\n")

        status, out = r.replay()

        self.assertEqual(status, 1, out)
        self.assertIn(f"紅 {red[:12]} 綠 {last[:12]}：不通過", out)
        self.assertIn(first[:12], out)
        self.assertIn(middle[:12], out)
        self.assertIn("1／1 組不通過", out)

    def test_failing_last_green_lists_earlier_pass_as_replaced(self):
        r = ReplayRepo(self)
        red = r.red()
        first = r.green(red)
        last = r.green(red, body="def add(a, b): return -1\n")

        status, out = r.replay()

        self.assertEqual(status, 1, out)
        self.assertIn(f"紅 {red[:12]} 綠 {last[:12]}：不通過", out)
        self.assertNotIn(f"綠 {first[:12]}：通過", out)
        self.assertIn(first[:12], out)
        self.assertIn("已由後面的提交補齊", out)

    def test_shared_green_remains_active_for_other_red(self):
        r = ReplayRepo(self)
        one = r.red()
        two = r.red(a=2, b=2, want=4)
        shared = r.green(one, two, body="def add(a, b): return -1\n")
        last = r.green(one)

        status, out = r.replay()

        self.assertEqual(status, 1, out)
        self.assertIn(f"紅 {two[:12]} 綠 {shared[:12]}：不通過", out)
        self.assertIn(f"紅 {one[:12]} 綠 {last[:12]}：通過", out)
        self.assertIn("1／2 組不通過", out)

    def test_last_green_still_requires_matching_red_failure(self):
        r = ReplayRepo(self)
        r.write("tests/test_calc.py", TEST_CALC.format(a=1, b=2, want=3), r.wt)
        red = r.commit(red_message(DISCOVER, "FAIL: test_subtract"), r.wt)
        r.green(red, body="def add(a, b): return -1\n")
        last = r.green(red)

        status, out = r.replay()

        self.assertEqual(status, 1, out)
        self.assertIn(f"紅 {red[:12]} 綠 {last[:12]}：不通過", out)
        self.assertRegex(out, r"紅燈原因：不符.*test_subtract")
        self.assertIn("1／1 組不通過", out)
