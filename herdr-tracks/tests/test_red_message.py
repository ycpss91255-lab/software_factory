from pathlib import Path
import sys
import unittest

import _paths  # noqa: F401

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "gates"))
import red_message


class BatsReplayTest(unittest.TestCase):
    def test_replay_only_accepts_bats_recipe_with_repo_test_path(self):
        path = "test/bats/unit/run_sh_spec.bats"
        command = f"just test bats-path {path}"
        for invalid in (
            f"just deploy {path}",
            f"just test other {path}",
            "just test bats-path",
            "just test bats-path ../outside.bats",
            "just test bats-path /outside.bats",
            "just test bats-path test/bats/unit/example.py",
            f"{command} && echo extra",
            f"{command};echo.bats",
        ):
            with self.subTest(command=invalid), self.assertRaises(ValueError):
                red_message.replay_commands(f"指令：\n  {invalid}\n")

        self.assertEqual(
            red_message.replay_commands(f"指令：\n  {command}\n"),
            [(command, ("", {}, ["just", "test", "bats-path", path]))],
        )
