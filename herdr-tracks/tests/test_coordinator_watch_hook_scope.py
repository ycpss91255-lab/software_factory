import json
import subprocess
import sys
import unittest
from pathlib import Path


HOOK = Path(__file__).resolve().parents[1] / "hooks" / "coordinator_watch.py"
POLL = "while true; do cat state.json; sleep 30; done"


class WatchScopeTest(unittest.TestCase):
    def run_hook(self, command, tool="Bash", **options):
        event = {"hook_event_name": "PreToolUse", "tool_name": tool,
                 "tool_input": {"command": command, **options}}
        return subprocess.run([sys.executable, "-I", str(HOOK)], input=json.dumps(event),
                              capture_output=True, text=True, timeout=10)

    def test_only_executable_background_polling_is_blocked(self):
        downloads = (
            "gh api repos/org/project/issues > issues &\n"
            "gh api repos/org/project/pulls > pulls &\nwait\n"
            "python3 - <<'PY'\nfor path in ('issues', 'pulls'):\n    print(open(path).read())\nPY"
        )
        for command in (
            "cat <<'EOF' > notes\nR&D 說明 for 讀者\nEOF",
            downloads,
            "echo 'R&D 說明 for 讀者'",
            'echo "while reading" &',
            "echo wait for results &",
            f"date &\n{POLL}",
            f"{POLL}\necho 'R&D'",
            f"{POLL}\ncat <<EOF\n&\nEOF",
        ):
            with self.subTest(command=command):
                result = self.run_hook(command)
                self.assertEqual(result.returncode, 0, result.stderr)
        for command in (
            f"{POLL} &",
            f"bash -c '{POLL}' &",
            "while true\ndo\ncat state.json\nsleep 30\ndone &",
            f"({POLL}) &",
            f"nohup bash -c '{POLL}'",
            f"echo 'lead_run.py'; {POLL} &",
        ):
            with self.subTest(command=command):
                self.assertEqual(self.run_hook(command).returncode, 2)
        self.assertEqual(self.run_hook(POLL, run_in_background=True).returncode, 2)
        self.assertEqual(self.run_hook(POLL, "Monitor").returncode, 2)
        watch = "python3 -I .herdr-tracks/app/use/coordinator.py watch --all --stuck --state .box/state.json"
        self.assertEqual(self.run_hook(watch, "Monitor").returncode, 0)

    def test_finite_list_requires_sleep_or_wait_to_block(self):
        for body, expected in (
            ('echo "$item"', 0),
            ('echo "$item"; sleep 5', 2),
            ('gh issue view 862', 0),
        ):
            command = f"for item in a b; do {body}; done"
            for tool, options in (("Monitor", {}), ("Bash", {"run_in_background": True})):
                with self.subTest(body=body, tool=tool):
                    result = self.run_hook(command, tool, **options)
                    self.assertEqual(result.returncode, expected, result.stderr)

    def test_finite_curl_downloads_block_only_when_waiting_in_background(self):
        for url in ("https://example.org/state", "https://example.org/$item"):
            for pause in ("", "; sleep 5", "; wait"):
                command = f'for item in a b; do curl "{url}" -o "$item"{pause}; done'
                with self.subTest(url=url, pause=pause):
                    foreground = self.run_hook(command)
                    self.assertEqual(foreground.returncode, 0, foreground.stderr)
                    background = self.run_hook(command + " &")
                    self.assertEqual(background.returncode, 2 if pause else 0, background.stderr)

    def test_finite_fixed_url_without_wait_is_allowed(self):
        result = self.run_hook("for item in a b; do curl https://example.org/state; done &")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_foreground_input_and_case_fallthrough_are_allowed(self):
        for command in (
            'bash report.sh <<< "it\'s"',
            "bash report.sh <<'EOF'\nit's\nEOF",
            "case a in a) echo 1 ;& b) echo 2 ;; esac",
            "bash -c 'while true; do sleep 5; done",
        ):
            with self.subTest(command=command):
                result = self.run_hook(command)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_and_lists_and_redirects_do_not_count_as_background(self):
        for command in (
            'cd docs && bash report.sh <<< "it\'s a while"',
            'bash report.sh <<< "it\'s a while" 2>&1',
            'bash report.sh <<< "it\'s a while" &> log',
            'bash report.sh <<< "it\'s a while" >& log',
        ):
            with self.subTest(command=command):
                result = self.run_hook(command)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_unparseable_background_input_without_polling_is_allowed(self):
        for command in ("echo 'report", "echo 'for readers"):
            with self.subTest(command=command):
                result = self.run_hook(command, run_in_background=True)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_polling_words_inside_longer_words_do_not_block(self):
        for command in ("echo 'stopwatch report", "echo 'meanwhile done"):
            with self.subTest(command=command):
                result = self.run_hook(command, run_in_background=True)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_foreground_loop_can_wait_for_background_jobs(self):
        result = self.run_hook('for u in a b; do (curl "$u"; sleep 1) & done; wait')
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_rejection_identifies_polling_or_unparseable_fragment_and_alternative(self):
        for command, fragment in (
            (f"date & {POLL} &", "while"),
            ("bash -c 'while true; do sleep 5; done", "while"),
        ):
            with self.subTest(command=command):
                result = self.run_hook(command, run_in_background=True)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn(fragment, result.stderr)
                self.assertIn("coordinator.py watch", result.stderr)
