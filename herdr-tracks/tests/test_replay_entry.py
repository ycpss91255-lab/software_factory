import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

from test_accept_replay import DISCOVER, TEST_CALC, ReplayRepo, red_message
from test_lead_run import make


class ReplayEntryTest(unittest.TestCase):
    def setUp(self):
        repo = ReplayRepo(self)
        root = Path(repo.root)
        self.local = root / "local"
        self.log = root / "runs"
        self.config = root / "settings.toml"
        runner = root / "runner.py"
        runner.write_text(
            "import sys\nfrom pathlib import Path\n"
            "red = 'return 0' in Path('calc.py').read_text()\n"
            f"with Path({str(self.log)!r}).open('a') as log:\n"
            "    print(sys.argv[1], 'red' if red else 'green', file=log)\n"
            "if red: print('FAIL: test_add (test_calc.CalcTest.test_add)')\n"
            "sys.exit(int(red))\n"
        )
        self.settings = "[test]\ncommand = " + json.dumps([sys.executable, "-I", str(runner)])
        repo.git("update-ref", "refs/remotes/origin/base", "base")
        repo.write("tests/test_calc.py",
                   f"from pathlib import Path\nPath({str(self.local)!r}).touch()\n"
                   + TEST_CALC.format(a=1, b=2, want=3), repo.wt)
        repo.green(repo.commit(red_message(DISCOVER), repo.wt))
        self.repo = repo

    def command(self):
        lead, _, _ = make(self.repo.root, config=str(self.config), base="base")
        lead.wt_path = self.repo.wt
        lead.branch = "topic"
        return lead._replay().splitlines()[0].split("：", 1)[1]

    def execute(self, command):
        env = os.environ.copy()
        env.pop("HERDR_TRACKS_CONFIG", None)
        return subprocess.run(command, shell=True, cwd=self.repo.wt, env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=30)

    def test_replay_selects_runner_from_config(self):
        self.config.write_text("")
        local = self.execute(self.command())
        self.assertEqual(local.returncode, 0, local.stdout)
        self.assertTrue(self.local.exists(), local.stdout)
        self.assertFalse(self.log.exists())
        self.local.unlink()

        self.config.write_text(self.settings)
        result = self.execute(self.command())
        self.assertFalse(self.local.exists(), result.stdout)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertTrue(self.log.exists(), result.stdout)
        self.assertEqual(self.log.read_text().splitlines(), ["tests/test_calc.py red", "tests/test_calc.py green"])

    def test_replay_refuses_replaced_config_before_testing(self):
        self.config.write_text(self.settings)
        alternate = self.config.with_name("alternate.toml")
        alternate.write_text("")
        command = self.command()
        original = f"--config {self.config}"
        self.assertIn(original, command)
        result = self.execute(command.replace(original, f"--config {alternate}", 1))
        self.assertFalse(self.local.exists(), result.stdout)
        self.assertFalse(self.log.exists(), result.stdout)
        self.assertNotEqual(result.returncode, 0, result.stdout)

    def assert_refused(self, result):
        self.assertFalse(self.local.exists(), result.stdout)
        self.assertFalse(self.log.exists(), result.stdout)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertRegex(result.stdout, r"設定檔|紀錄|記錄|(?i:config)")

    def test_replay_refuses_config_without_dispatch_record(self):
        self.config.write_text(self.settings)
        command = self.command()
        for entry in Path(self.repo.box).iterdir():
            entry.unlink()
        self.assert_refused(self.execute(command))

    def test_replay_refuses_identical_copy_of_config_with_reason(self):
        self.config.write_text(self.settings)
        duplicate = self.config.with_name("duplicate.toml")
        duplicate.write_text(self.settings)
        command = self.command()
        original = f"--config {self.config}"
        self.assertIn(original, command)
        self.assert_refused(self.execute(command.replace(original, f"--config {duplicate}", 1)))

    def test_replay_refuses_omitted_config_when_dispatch_recorded_one(self):
        self.config.write_text(self.settings)
        command = self.command()
        original = f" --config {self.config}"
        self.assertIn(original, command)
        self.assert_refused(self.execute(command.replace(original, "", 1)))

    def test_replay_accepts_another_path_to_the_same_config_file(self):
        self.config.write_text(self.settings)
        alias = self.config.with_name("alias.toml")
        alias.symlink_to(self.config)
        command = self.command()
        original = f"--config {self.config}"
        self.assertIn(original, command)
        result = self.execute(command.replace(original, f"--config {alias}", 1))
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertFalse(self.local.exists(), result.stdout)
        self.assertEqual(self.log.read_text().splitlines(), ["tests/test_calc.py red", "tests/test_calc.py green"])

    def test_replay_refuses_missing_config_before_testing(self):
        self.config.write_text(self.settings)
        command = self.command()
        self.config.unlink()
        result = self.execute(command)
        self.assertFalse(self.local.exists(), result.stdout)
        self.assertFalse(self.log.exists(), result.stdout)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertRegex(result.stdout, r"設定檔|settings\.toml|(?i:config|no such file)")
