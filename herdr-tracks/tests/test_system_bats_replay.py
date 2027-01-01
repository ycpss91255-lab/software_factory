import json
import os
from pathlib import Path
import sys
import unittest
from unittest import mock

from test_accept_replay import ReplayRepo, red_message

UNIT = "test/bats/unit/template_spec.bats"
SYSTEM = "test/bats/system/runtime_test_smoke_spec.bats"


class SystemReplay(unittest.TestCase):
    def run_files(self, paths, broken=None):
        repo = ReplayRepo(self)
        root = Path(repo.root)
        for path in paths:
            repo.write(path, f'@test "{Path(path).stem}" {{ true; }}\n', repo.wt)
        summary = "\n  ".join(f"not ok 1 {Path(path).stem}" for path in paths)
        if len(paths) == 1:
            message = red_message("just test system", summary) + f"\n測試檔：{SYSTEM}\n"
        else:
            message = red_message(
                f"just test bats-path {UNIT}\n  bats {SYSTEM} --tap --print-output-on-failure", summary)
        red = repo.commit(message, repo.wt)
        repo.green(red, rel="fixed", body="done\n")
        runner = root / "runner.py"
        runner.write_text(
            "from pathlib import Path\nimport sys\n"
            "path, = sys.argv[1:]\n"
            "green = Path('fixed').exists()\n"
            "with Path(__file__).with_name('runs').open('a') as log:\n"
            "    print(path, green, file=log)\n"
            f"passed = green and path != {broken!r}\n"
            "print('ok' if passed else 'not ok', 1, Path(path).stem)\n"
            "sys.exit(0 if passed else 1)\n")
        config = root / "config.toml"
        command = [sys.executable, "-I", str(runner)]
        config.write_text(f"[test]\ncommand = {json.dumps(command)}\n")
        with mock.patch.dict(os.environ, {"HERDR_TRACKS_CONFIG": str(config)}):
            status, output = repo.replay()
        self.assertEqual(status, int(broken is not None), output)
        log = root / "runs"
        self.assertTrue(log.exists(), output)
        self.assertCountEqual(log.read_text().splitlines(),
                              [f"{path} {green}" for path in paths for green in (False, True)])

    def test_system_file_routed_to_command(self):
        self.run_files([SYSTEM])

    def test_mixed_legacy_commands_require_both_files(self):
        for broken in (None, UNIT, SYSTEM):
            with self.subTest(broken=broken):
                self.run_files([UNIT, SYSTEM], broken)
