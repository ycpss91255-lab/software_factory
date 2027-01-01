import json
import os
from pathlib import Path
import sys
import unittest
from unittest import mock

from test_accept_replay import ReplayRepo, red_message

UNIT = "test/bats/unit/template_spec.bats"
SYSTEM = "test/bats/system/runtime_test_smoke_spec.bats"


class SystemReplayVerdict(unittest.TestCase):
    def replay(self, command, paths, passing_at_red=None):
        repo = ReplayRepo(self)
        root = Path(repo.root)
        for path in paths:
            repo.write(path, f'@test "{Path(path).stem}" {{ true; }}\n', repo.wt)
        summary = "\n  ".join(f"not ok 1 {Path(path).stem}" for path in paths)
        repo.green(repo.commit(red_message(command, summary), repo.wt), rel="fixed", body="done\n")
        log = root / "runs"
        log.touch()
        runner = root / "runner.py"
        runner.write_text(
            "from pathlib import Path\nimport sys\n"
            "path, = sys.argv[1:]\n"
            "side = 'green' if Path('fixed').exists() else 'red'\n"
            f"with open({str(log)!r}, 'a') as log:\n"
            "    print(path, side, file=log)\n"
            f"passed = side == 'green' or path == {passing_at_red!r}\n"
            "print('ok' if passed else 'not ok', 1, Path(path).stem)\n"
            "sys.exit(0 if passed else 1)\n")
        config = root / "config.toml"
        config.write_text(f"[test]\ncommand = {json.dumps([sys.executable, '-I', str(runner)])}\n")
        with mock.patch.dict(os.environ, {"HERDR_TRACKS_CONFIG": str(config)}):
            status, output = repo.replay()
        return status, output, log.read_text().splitlines()

    def test_mixed_red_requires_each_file_to_fail(self):
        command = f"just test bats-path {UNIT}\n  bats {SYSTEM} --tap --print-output-on-failure"
        for passing in (UNIT, SYSTEM):
            with self.subTest(passing=passing):
                status, output, runs = self.replay(command, [UNIT, SYSTEM], passing)
                self.assertIn(f"{UNIT} red", runs, output)
                self.assertIn(f"{SYSTEM} red", runs, output)
                self.assertEqual(status, 1, output)

    def test_legacy_system_command_alone_runs_its_file(self):
        status, output, runs = self.replay(f"bats {SYSTEM} --tap --print-output-on-failure", [SYSTEM])
        self.assertEqual(status, 0, output)
        self.assertEqual(runs, [f"{SYSTEM} red", f"{SYSTEM} green"])

    def test_refusal_names_the_missing_file_or_option(self):
        for command, reason in (
            ("just test system", "測試檔|檔案|路徑"),
            ("bats --tap --print-output-on-failure", "測試檔|檔案|路徑"),
            (f"bats {SYSTEM} --tap --filter opens", "filter|參數|選項"),
        ):
            with self.subTest(command=command):
                status, output, runs = self.replay(command, [SYSTEM])
                self.assertEqual(status, 1, output)
                self.assertEqual(runs, [], output)
                self.assertRegex(output, rf"無法重跑：.*(?:{reason})")
