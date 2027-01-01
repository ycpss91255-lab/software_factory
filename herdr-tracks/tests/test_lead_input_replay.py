import json
import subprocess
import sys
import unittest
from pathlib import Path

import _paths
from test_accept_replay import DISCOVER, ReplayRepo, red_message
from test_lead_input_expected import ASSERTION, FILE, PREMISE, SOURCE


class PremiseDecision(unittest.TestCase):
    def test_failed_replay_identifies_pair_and_passed_count(self):
        self.pair()
        repo = self.repo
        repo.write("sub/" + FILE, SOURCE, repo.wt)
        red = repo.commit(red_message("cd sub && " + DISCOVER, "FAIL: test_add"), repo.wt)
        self.prior = repo.green(red, body="def add(a, b):\n    return a - b\n", rel="sub/calc.py")
        self.strengthen()
        code, output = repo.replay()
        self.assertEqual(code, 1, output)
        self.assertIn("1／2 組不通過", output)
        allowed, failed = self.decide()
        self.assertIs(allowed, False)
        self.assertIn(red[:7], failed)
        counts = failed.replace(red[:7], "").replace(self.prior[:7], "")
        for count in ("2", "1"):
            self.assertRegex(counts, rf"(?<![0-9a-f]){count}(?![0-9a-f])")

    def test_dirty_worktree_identifies_changed_files(self):
        self.pair()
        self.strengthen()
        self.repo.write("calc.py", "def add(a, b): return b + a\n", self.repo.wt)
        self.repo.write("pending.txt", "pending\n", self.repo.wt)
        allowed, failed = self.decide()
        self.assertIs(allowed, False)
        for path in ("calc.py", "pending.txt"):
            self.assertIn(path, failed)

    def test_worktree_changed_during_check_identifies_changed_file(self):
        replay = "os.path.basename(os.path.dirname(os.getcwd())).startswith('replay.')"
        for stage, condition in (("replay", replay), ("verify", f"not {replay}")):
            with self.subTest(stage=stage):
                self.repo = ReplayRepo(self)
                self.repo.box = Path(self.repo.box) / "replay.outer"
                self.repo.box.mkdir()
                stray = str(Path(self.repo.wt) / "stray.txt")
                source = SOURCE.replace(ASSERTION, f"        if {condition}:\n"
                                                   f"            open({stray!r}, 'w').close()\n" + ASSERTION)
                self.pair(source)
                self.repo.write(FILE, source + "        self.assertEqual(calc.add(0, 1), 1)\n", self.repo.wt)
                self.repo.commit(PREMISE, self.repo.wt)
                self.assertEqual(self.repo.git("status", "--porcelain", cwd=self.repo.wt), "")
                allowed, failed = self.decide()
                self.assertTrue(Path(stray).exists())
                self.assertIs(allowed, False)
                self.assertIn("stray.txt", failed)
                self.assertNotIn("數量不符", failed)

    def strengthen(self):
        self.repo.write(FILE, SOURCE + "        self.assertEqual(calc.add(0, 1), 1)\n", self.repo.wt)
        self.repo.commit(PREMISE, self.repo.wt)

    def test_successful_replay_with_withdrawn_pair_allows_strengthening(self):
        repo = self.repo
        repo.write(FILE, SOURCE.replace("test_add", "test_old"), repo.wt)
        withdrawn = repo.commit(red_message(DISCOVER, "FAIL: test_old"), repo.wt)
        repo.write(FILE, "", repo.wt)
        repo.commit(PREMISE, repo.wt)
        repo.write(FILE, SOURCE, repo.wt)
        active = repo.commit(red_message(DISCOVER, "FAIL: test_add"), repo.wt)
        self.prior = repo.green(withdrawn, active)
        self.strengthen()
        code, output = repo.replay()
        self.assertEqual(code, 0, output)
        self.assertIn("已由 premise 撤回", output)
        self.assertIn("紅綠重跑通過（1 組）", output)
        allowed, failed = self.decide()
        self.assertIs(allowed, True, failed)

    def setUp(self):
        self.repo = ReplayRepo(self)

    def pair(self, source=SOURCE):
        self.repo.write(FILE, source, self.repo.wt)
        self.red = self.repo.commit(red_message(DISCOVER, "FAIL: test_add"), self.repo.wt)
        self.prior = self.repo.green(self.red)

    def decide(self):
        result = subprocess.run([sys.executable, "-I", str(Path(_paths._ROOT) / "use/lead_decision.py"),
                                 "--category", "strengthen_tests", "--worktree", self.repo.wt,
                                 "--branch", "topic", "--base", "base", "--box", self.repo.box,
                                 "--prior", self.prior], capture_output=True, text=True)
        self.assertTrue(result.stdout.strip(), result.stderr)
        report = json.loads(result.stdout)
        failed = "\n".join(item["result"] for item in report["checks"].values() if not item["passed"])
        return report["allowed"], failed

    def test_changed_argument_to_returned_callable_is_denied_and_located(self):
        source = SOURCE.replace("calc.add(1, 2)", "self.make()(1)") + (
            "\n    def make(self):\n"
            "        return lambda x: calc.add(x, 3 - x)\n")
        self.pair(source)
        self.repo.write(FILE, source.replace("make()(1)", "make()(2)"), self.repo.wt)
        head = self.repo.commit(PREMISE, self.repo.wt)
        allowed, failed = self.decide()
        self.assertIs(allowed, False)
        for part in (head[:7], FILE, "test_add"):
            self.assertIn(part, failed)
        self.assertRegex(failed, "引數|參數|呼叫|輸入|判讀|判定|辨識|斷言|預期")
