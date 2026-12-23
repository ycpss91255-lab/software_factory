import json
import subprocess
import sys
import unittest
from pathlib import Path


HOOK = Path(__file__).resolve().parents[1] / "hooks" / "coordinator_watch.py"
POLL = "while true; do cat state.json; sleep 30; done"


class WatchStructureTest(unittest.TestCase):
    def run_hook(self, command, tool="Bash", **options):
        event = {"hook_event_name": "PreToolUse", "tool_name": tool,
                 "tool_input": {"command": command, **options}}
        return subprocess.run([sys.executable, "-I", str(HOOK)], input=json.dumps(event),
                              capture_output=True, text=True, timeout=10)

    def test_background_requires_control_operator_or_nohup_command(self):
        for command, expected in (
            (f"{POLL} &> log", 0),
            (f"echo nohup; {POLL}", 0),
            (f"echo a\\&b; {POLL}", 0),
            ("date # R&D for all", 0),
            (f"{POLL} &> log &", 2),
            (f"{{ {POLL}; }} &", 2),
            (f"cd .box && {POLL} &", 2),
            (f"{POLL} | tee log &", 2),
        ):
            with self.subTest(command=command):
                result = self.run_hook(command)
                self.assertEqual(result.returncode, expected, result.stderr)

    def test_quoted_text_and_heredoc_count_only_when_executed_by_shell(self):
        for command, expected in (
            ("grep 'while true' notes", 0),
            ("cat <<'EOF' > notes\nwait for it\nEOF", 0),
            (f"bash <<'EOF'\n{POLL}\nEOF", 2),
            (f"bash <<< '{POLL}'", 2),
            (f"eval '{POLL}'", 2),
            (f'echo "$({POLL})"', 2),
        ):
            for tool, options in (("Monitor", {}), ("Bash", {"run_in_background": True})):
                with self.subTest(command=command, tool=tool):
                    result = self.run_hook(command, tool, **options)
                    self.assertEqual(result.returncode, expected, result.stderr)
        self.assertEqual(self.run_hook(f"bash -c '{POLL} &'").returncode, 2)

    def test_shell_stdin_is_data_when_running_a_script_file(self):
        for command, expected in (
            ('bash report.sh <<< "it\'s R&D, watch it"', 0),
            ('bash report.sh <<< "watch the report" &', 0),
            ("bash <<< 'while true; do sleep 30; done' &", 2),
        ):
            with self.subTest(command=command):
                result = self.run_hook(command)
                self.assertEqual(result.returncode, expected, result.stderr)

    def test_heredoc_is_data_when_running_a_script_file(self):
        for command, options, expected in (
            ("bash report.sh <<'EOF'\nit's R&D, watch it\nEOF", {}, 0),
            ("bash report.sh <<'EOF'\nwatch the report\nEOF", {"run_in_background": True}, 0),
            (f"bash -s <<< '{POLL}' &", {}, 2),
        ):
            with self.subTest(command=command):
                result = self.run_hook(command, **options)
                self.assertEqual(result.returncode, expected, result.stderr)

    def test_foreground_script_accepts_trailing_c_flag(self):
        result = self.run_hook("bash report.sh -c")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_script_arguments_are_not_shell_options(self):
        for command in (
            "bash build.sh -force",
            "bash -x build.sh -c",
            "bash -o pipefail build.sh -c",
            "sh ./run.sh --config a -c",
            'bash build.sh -c "it\'s"',
        ):
            with self.subTest(command=command):
                result = self.run_hook(command)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_background_bash_c_after_option_terminator_blocks_poll(self):
        result = self.run_hook(f"bash -c -- '{POLL}' &")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("while", result.stderr)

    def test_pipeline_continuation_keeps_poll_in_background(self):
        result = self.run_hook(f"{POLL} |\ntee log &")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("while", result.stderr)

    def test_leading_stderr_redirect_preserves_shell_command(self):
        result = self.run_hook(f"2>log bash -c '{POLL}' &")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("while", result.stderr)

    def test_finite_cat_with_literal_argument_is_allowed_without_wait(self):
        result = self.run_hook("for item in a b; do cat '$item'; done &")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_case_immediately_after_then_is_allowed(self):
        result = self.run_hook("if true; then case a in a) echo 1;; esac; fi")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_case_at_any_command_position_is_parsed(self):
        for command in (
            "for f in a b; do case $f in a) echo 1;; esac; done",
            'while read -r x; do case "$x" in a) echo 1;; *) echo 2;; esac; done < list',
            "echo a | while read -r x; do case $x in a) echo 1;; esac; done",
            "if false; then echo 1; else case a in a) echo 2;; esac; fi",
            "if case a in a) true;; esac; then echo 1; fi",
            "{ case a in a) echo 1;; esac; }",
            "pick() { case a in a) echo 1;; esac; }; pick",
        ):
            with self.subTest(command=command):
                result = self.run_hook(command)
                self.assertEqual(result.returncode, 0, result.stderr)
        result = self.run_hook(f"if true; then case a in a) {POLL};; esac; fi &")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("while", result.stderr)

    def test_case_patterns_are_parsed_without_hiding_polls(self):
        for command in (
            "case a in a) echo 1;; esac",
            "case a in\n  a|b) echo 1 ;;\n  *) echo 2 ;;\nesac",
        ):
            with self.subTest(command=command):
                result = self.run_hook(command)
                self.assertEqual(result.returncode, 0, result.stderr)
        result = self.run_hook(f"case a in a) {POLL};; esac &")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("while", result.stderr)

    def test_ansi_c_quotes_follow_shell_quoting(self):
        for command, expected, fragment in (
            ("printf $'it\\'s'", 0, ""),
            (f"bash -c $'{POLL}' &", 2, "while"),
        ):
            with self.subTest(command=command):
                result = self.run_hook(command)
                self.assertEqual(result.returncode, expected, result.stderr)
                self.assertIn(fragment, result.stderr)

    def test_function_body_counts_when_called_in_background(self):
        for command, expected, fragment in (
            (f"poll() {{ {POLL}; }}; poll &", 2, "while"),
            (f"poll() {{\n{POLL}\n}}\npoll &", 2, "while"),
            (f"poll() {{ {POLL}; }}; date &", 0, ""),
            ("greet() { echo hi; }; greet &", 0, ""),
        ):
            with self.subTest(command=command):
                result = self.run_hook(command)
                self.assertEqual(result.returncode, expected, result.stderr)
                self.assertIn(fragment, result.stderr)

    def test_sudo_and_xargs_do_not_hide_shell_poll(self):
        for command, expected, fragment in (
            (f"sudo bash -c '{POLL}' &", 2, "while"),
            (f"xargs -I{{}} bash -c '{POLL}' &", 2, "while"),
            (f"sudo echo '{POLL}' &", 0, ""),
        ):
            with self.subTest(command=command):
                result = self.run_hook(command)
                self.assertEqual(result.returncode, expected, result.stderr)
                self.assertIn(fragment, result.stderr)

    def test_literal_text_piped_to_shell_counts_as_poll(self):
        for command, expected, fragment in (
            (f"echo '{POLL}' | bash &", 2, "while"),
            (f"echo '{POLL}' | tee notes &", 0, ""),
        ):
            with self.subTest(command=command):
                result = self.run_hook(command)
                self.assertEqual(result.returncode, expected, result.stderr)
                self.assertIn(fragment, result.stderr)

    def test_rejection_message_follows_the_offending_fragment(self):
        messages = []
        for keyword, loop in (
            ("until", "until grep -q ready build.log; do sleep 7; done"),
            ("for", "for item in a b; do date; sleep 7; done"),
        ):
            with self.subTest(keyword=keyword):
                result = self.run_hook(f"echo harmless-step; {loop}", run_in_background=True)
                messages.append(result.stderr)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn(keyword, result.stderr)
                self.assertNotIn("harmless-step", result.stderr)
        self.assertNotEqual(*messages)
