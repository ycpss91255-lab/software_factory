"""驗收輪的 tester、reviewer-spec、reviewer-standards 同時派出（#317）。

假 herdr_drive：`--poll-s 0` 只交派就回 running（結束碼 5），完整輪詢才回結果。
抓得到：前一位還沒做完就不派下一位（依序等待）、前一位仍在跑時後面的根本沒交派。
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import _paths  # noqa: F401
import lead_run  # noqa: E402
import test_lead_run as tlr  # noqa: E402

AXES = ("review-spec", "review-standards", "tester")


class PollDrive(tlr.FakeDrive):
    """reviewer／tester：poll 0 → running；完整輪詢 → 結果（still_running 裡的名稱完整輪詢也回 running）。"""

    def __init__(self, still_running=()):
        super().__init__()
        self.still_running = set(still_running)
        self.on("builder", tlr.ok(tlr.GOOD_BUILD))

    def __call__(self, argv):
        name = argv[argv.index("--name") + 1]
        poll = argv[argv.index("--poll-s") + 1]
        if "builder" in name:
            return super().__call__(argv)
        self.calls.append(list(argv))
        axis = next(a for a in AXES if a in name)
        if poll == "0" or axis in self.still_running:
            return 5, '{"status": "running", "agent_status": "working"}'
        return 0, tlr.json.dumps(tlr.ok(tlr.finding(axis.replace("review-", "")))[1], ensure_ascii=False)


def events(d):
    out = []
    for c in d.calls:
        name = c[c.index("--name") + 1]
        if "builder" not in name:
            out.append((next(a for a in AXES if a in name), c[c.index("--poll-s") + 1]))
    return out


class ParallelRoundTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def test_all_three_are_dispatched_before_any_wait(self):
        d = PollDrive()
        r, d, _ = tlr.make(self.tmp, drive=d)
        res = r.verify(7)
        self.assertEqual(res["review"], "pass", res)
        ev = events(d)
        kicks = [i for i, (_, p) in enumerate(ev) if p == "0"]
        waits = [i for i, (_, p) in enumerate(ev) if p != "0"]
        self.assertEqual(sorted(a for a, p in ev if p == "0"), sorted(AXES), ev)
        self.assertLess(max(kicks), min(waits), f"必須三位都交派後才開始等待：{ev}")

    def test_first_still_running_does_not_hold_back_the_others(self):
        d = PollDrive(still_running={"review-spec"})
        r, d, _ = tlr.make(self.tmp, drive=d)
        with self.assertRaises(lead_run.Waiting) as cm:
            r.verify(7)
        self.assertEqual(cm.exception.reason, "running")
        self.assertEqual({a for a, p in events(d) if p == "0"}, set(AXES), "前一位仍在跑，後面兩位也必須已交派")


if __name__ == "__main__":
    unittest.main()
