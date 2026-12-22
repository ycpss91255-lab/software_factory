from pathlib import Path
import sys
import unittest

import _paths  # noqa: F401

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "gates"))
import red_message


class BatsReplayTest(unittest.TestCase):
    def test_reject_mixed_bats_and_python_commands(self):
        bats = "just test bats-path test/bats/unit/run_sh_spec.bats"
        python = "python3 -I -m unittest"
        for first, second in ((bats, python), (python, bats)):
            with self.subTest(first=first):
                message = f"指令：\n  {first}\n  {second}\n\n失敗輸出摘要：\n  FAIL: test_add\n  not ok 1 opens\n"
                with self.assertRaisesRegex(ValueError, r"(?i)混|併用|同時|mixed|combine"):
                    red_message.replay_commands(message)

    def test_bats_timeout_preserves_hash_and_in_inside_name(self):
        message = (
            "指令：just test bats-path test/bats/unit/run_sh_spec.bats\n\n"
            "失敗輸出摘要：not ok 1 opens #1 in debug in 50ms # timeout after 1s\n"
        )
        self.assertEqual(red_message.summary_names(message), ["opens #1 in debug"])

    def test_bats_timeout_strips_only_last_suffix_from_name(self):
        message = (
            "指令：just test bats-path test/bats/unit/run_sh_spec.bats\n\n"
            "失敗輸出摘要：not ok 3 retries in 5ms # timeout after 2s in 12ms # timeout after 1s\n"
        )
        self.assertEqual(red_message.summary_names(message), ["retries in 5ms # timeout after 2s"])

    def test_bats_summary_requires_tap_failure(self):
        message = (
            "指令：just test bats-path test/bats/unit/run_sh_spec.bats\n\n"
            "失敗輸出摘要：FAIL: test_add\n"
        )
        self.assertEqual(red_message.summary_names(message), [])

    def test_python_summary_ignores_tap(self):
        for runner, failure in (
            ("unittest", "FAIL: test_demo"),
            ("pytest", "FAILED tests/test_calc.py::test_demo"),
        ):
            for summary, names in (
                ("not ok 1 opens", []),
                (f"{failure}\n  not ok 1 opens", ["test_demo"]),
            ):
                with self.subTest(runner=runner, summary=summary):
                    message = f"指令：python3 -m {runner}\n\n失敗輸出摘要：\n  {summary}\n"
                    self.assertEqual(red_message.summary_names(message), names)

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

    def test_replay_strips_bats_output_filter_and_rejects_escapes(self):
        path = "test/bats/integration/build_spec.bats"
        command = f"just test bats-path {path}"
        for invalid in (
            "just test bats-path test/bats/../../../outside.bats",
            "just test bats-path --file.bats",
            "just test bats-path 'test/bats/$(id).bats'",
            f"{command} --set shell sh",
            f"just --justfile other.just test bats-path {path}",
            f"/outside/just test bats-path {path}",
            f"cd .. && {command}",
            f"PATH=. {command}",
            f"{command} | sh",
            f"{command} > out.bats",
        ):
            with self.subTest(command=invalid), self.assertRaises(ValueError):
                red_message.replay_commands(f"指令：\n  {invalid}\n")

        filtered = f"{command} 2>&1 | tail -n 20"
        self.assertEqual(
            red_message.replay_commands(f"指令：\n  {filtered}\n"),
            [(filtered, ("", {}, ["just", "test", "bats-path", path]))],
        )

    def test_bats_summary_ignores_only_trailing_timing(self):
        summary = (
            "失敗輸出摘要：\n"
            "  not ok 501 reaches (base#1948) in 50ms\n"
            "  not ok 502 finishes in 20ms under load\n"
        )
        self.assertEqual(
            red_message.summary_names(summary),
            ["reaches (base#1948)", "finishes in 20ms under load"],
        )

    def test_summary_names_lists_failed_bats_cases(self):
        summary = (
            "失敗輸出摘要：\n"
            "  1..3\n"
            "  not ok 1 rejects unknown option\n"
            "  ok 2 prints usage\n"
            "  not ok 3 run.sh: keeps exit code\n"
        )
        self.assertEqual(
            red_message.summary_names(summary),
            ["rejects unknown option", "run.sh: keeps exit code"],
        )
