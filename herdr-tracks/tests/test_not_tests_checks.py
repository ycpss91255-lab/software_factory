import contextlib
import io
import os
import sys
from pathlib import Path
import unittest
from unittest.mock import patch

import _paths  # noqa: F401
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "gates"))
import pr_gates  # noqa: E402
import refactor_check
from test_accept_replay import ReplayRepo

SCRIPT = "script/test/test.sh"


class PathChecks(unittest.TestCase):
    def setUp(self):
        self.repo = ReplayRepo(self)
        config = Path(self.repo.root, "config.toml")
        config.write_text('[test]\nnot_tests = ["script/test/"]\n', encoding="utf-8")
        env = patch.dict(os.environ, HERDR_TRACKS_CONFIG=str(config))
        env.start()
        self.addCleanup(env.stop)

    def test_gates_assign_runner_to_builder(self):
        cfg = {"test_writer_accounts": ["writer"], "test": {"not_tests": ["script/test/"]}}
        red = {"sha": "a" * 40, "subject": "test(x): red — 加法（#1）",
               "files": [{"path": "tests/test_calc.py"}]}
        file = {"path": SCRIPT, "status": "modified", "mode": "100755"}
        green = {"sha": "b" * 40, "subject": "fix(x): 加法（#1）", "files": [file]}
        pr = {"commits": [red, green], "files": [file]}
        with self.subTest(role="builder"):
            gate = pr_gates.gate_builder_tests(pr, cfg)
            self.assertEqual(gate["status"], "pass", gate)
        red["files"].append(file)
        gate = pr_gates.gate_red_tests_only(pr, cfg)
        self.assertEqual(gate["status"], "fail", gate)
        self.assertIn(SCRIPT, gate["detail"])

    def test_refactor_allows_runner(self):
        self.repo.write(SCRIPT, "exit 0", self.repo.wt)
        self.repo.commit("refactor(x): 整理（REFACTOR）（#1）", self.repo.wt)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            rc = refactor_check.main(["--repo", self.repo.wt, "base..HEAD"])
        self.assertEqual(rc, 0, out.getvalue())

    def test_replay_runs_pair_with_runner_change(self):
        red = self.repo.red()
        self.repo.write(SCRIPT, "exit 0", self.repo.wt)
        self.repo.green(red)
        rc, out = self.repo.replay()
        self.assertEqual(rc, 0, out)

    def test_replay_rejects_runner_in_premise(self):
        self.repo.write(SCRIPT, "exit 0", self.repo.wt)
        config = Path(os.environ["HERDR_TRACKS_CONFIG"])
        with config.open("a", encoding="utf-8") as stream:
            stream.write('command = ["python3"]\n')
        self.repo.commit("test(x): premise — 調整執行程式（#1）\n\n原因：調整輸出。", self.repo.wt)
        rc, out = self.repo.replay()
        self.assertNotEqual(rc, 0, out)
        self.assertIn("測試", out)
