import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

import _paths


ROOT = Path(__file__).resolve().parents[1]
DIFF = "git diff HEAD~1"
TOKEN = "GH_TOKEN=$(gh auth token --user example-agent)"
VIEW = "gh issue view 7 -R o/r"


class EnvPrefixTest(unittest.TestCase):
    def setUp(self):
        self.ws = Path(_paths.tmpdir()).resolve()
        self.wt = self.ws / "worktree/7/demo"
        self.wt.mkdir(parents=True)
        self.box = self.ws / ".box"
        self.box.mkdir()

    def cli(self, command, role="builder"):
        return subprocess.run(
            [sys.executable, "-I", ROOT / "shared/policy.py", "check-command", command,
             "--role", role, "--worktree", self.wt, "--cwd", self.wt, "--ws", self.ws],
            capture_output=True, text=True,
        )

    def hook(self, command, role="builder"):
        payload = dict(hook_event_name="PreToolUse", tool_name="Bash",
                       cwd=str(self.wt), tool_input={"command": command})
        env = dict(PATH=os.defpath, HERDR_TRACKS_AGENT="1", HERDR_TRACKS_ROLE=role,
                   HERDR_TRACKS_WS=str(self.ws), HERDR_TRACKS_WORKTREE=str(self.wt),
                   HERDR_TRACKS_ISSUE="7", HERDR_TRACKS_BOX=str(self.box), HERDR_TRACKS_REPO="o/r")
        return subprocess.run(
            [sys.executable, "-I", ROOT / "hooks/policy_guard.py"], cwd=self.wt, env=env,
            input=json.dumps(payload), capture_output=True, text=True,
        )

    def test_unlisted_prefix_is_blocked_and_named(self):
        cases = {
            "GIT_EXTERNAL_DIFF": "'head -n 1 x'", "PATH": "/tmp/x", "LD_PRELOAD": "/tmp/x.so",
            "GIT_PAGER": "cat", "PAGER": "cat", "GIT_EXEC_PATH": "/tmp/x", "BASH_ENV": "/tmp/x",
            "UNLISTED_1111": "1",
        }
        commands = [(name, f"{name}={value} {DIFF}") for name, value in cases.items()]
        commands.append(("EXTRA_1111", f"{TOKEN} EXTRA_1111=1 {VIEW}"))
        for check in (self.cli, self.hook):
            for name, command in commands:
                with self.subTest(interface=check.__name__, command=command):
                    result = check(command)
                    self.assertIn(result.returncode, (2, 3) if check == self.cli else (2,),
                                  result.stdout + result.stderr)
                    self.assertIn(name, result.stderr)

    def test_hook_names_unlisted_prefix_across_continuations(self):
        (self.wt / "AGENTS.md").write_text("sample", encoding="utf-8")
        cases = (
            ("LD_PRELOAD", "LD_PRE\\\nLOAD=/tmp/x/cat cat AGENTS.md"),
            ("UNLISTED_1111", "UNLIST\\\nED_1111=/tmp/x/cat cat AGENTS.md"),
            ("UNLISTED_1111", "TMPDIR=/tmp/x \\\nUNLISTED_1111=/tmp/x/cat cat AGENTS.md"),
        )
        for name, command in cases:
            with self.subTest(command=command):
                result = self.hook(command, "reviewer")
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn(name, result.stderr)

    def test_unlisted_prefix_is_named_across_continuations_in_every_position(self):
        (self.wt / "AGENTS.md").write_text("sample", encoding="utf-8")
        split = "UNLIST\\\nED_1111=/tmp/x/cat"
        cases = (
            (self.hook, "\\\nUNLISTED_1111=/tmp/x/cat cat AGENTS.md"),
            (self.hook, "UNLISTED_1111\\\n=/tmp/x/cat cat AGENTS.md"),
            (self.hook, "UNLISTED_1111+\\\n=/tmp/x/cat cat AGENTS.md"),
            (self.hook, f"git status && {split} cat AGENTS.md"),
            (self.hook, f"{split} cat AGENTS.md | head -n 3"),
            (self.hook, f"bash -c '{split} cat AGENTS.md'"),
            (self.hook, f"{split} {DIFF}"),
            (self.cli, f"{split} cat AGENTS.md"),
            (self.cli, f"{split} {DIFF}"),
        )
        for check, command in cases:
            with self.subTest(interface=check.__name__, command=command):
                result = check(command, "reviewer")
                self.assertIn(result.returncode, (2, 3) if check == self.cli else (2,),
                              result.stdout + result.stderr)
                self.assertIn("UNLISTED_1111", result.stderr)

    def test_escaped_backslash_preserves_newline_before_redirected_prefix(self):
        command = r"echo x\\" + "\n<./cat LD_PRELOAD=/tmp/x.so cat AGENTS.md"
        for check in (self.cli, self.hook):
            with self.subTest(interface=check.__name__):
                result = check(command, "reviewer")
                self.assertIn("前置環境變數 LD_PRELOAD", result.stderr,
                              f"exit={result.returncode}: {result.stderr}")
                self.assertEqual(result.returncode, 2)

    def test_escaped_character_before_newline_does_not_continue_in_other_forms(self):
        tail = "<./cat UNLISTED_1111=/tmp/x/cat cat AGENTS.md"
        commands = (
            "echo x" + "\\" * 4 + f"\n{tail}",
            "bash -c 'echo x" + "\\" * 2 + f"\n{tail}'",
            f"echo x \\\r\n{tail}",
        )
        for check in (self.cli, self.hook):
            for command in commands:
                with self.subTest(interface=check.__name__, command=command):
                    result = check(command, "reviewer")
                    self.assertIn("前置環境變數 UNLISTED_1111", result.stderr,
                                  f"exit={result.returncode}: {result.stderr}")
                    self.assertEqual(result.returncode, 2)

    def test_comment_ends_at_newline_before_unlisted_prefix(self):
        (self.wt / "AGENTS.md").write_text("sample", encoding="utf-8")
        (self.wt / "cat").touch()
        prefixed = "UNLISTED_1111=/tmp/x/cat cat AGENTS.md"
        commands = (
            f"cat AGENTS.md # note\\\n{prefixed}",
            f"cat AGENTS.md # note\\\n<./cat {prefixed}",
            f"# note\\\n<./cat {prefixed}",
            f"cat AGENTS.md # '\n{prefixed} # '",
            f'cat AGENTS.md # "\n{prefixed} # "',
            f"bash -c 'cat AGENTS.md # note\\\n{prefixed}'",
        )
        for check in (self.cli, self.hook):
            for command in commands:
                with self.subTest(interface=check.__name__, command=command):
                    result = check(command, "reviewer")
                    self.assertIn("前置環境變數 UNLISTED_1111", result.stderr,
                                  f"exit={result.returncode}: {result.stderr}")
                    self.assertEqual(result.returncode, 2)

    def test_ansi_c_escaped_quote_preserves_separator_before_unlisted_prefix(self):
        (self.wt / "AGENTS.md").write_text("sample", encoding="utf-8")
        (self.wt / "cat").touch()
        for separator in ("\n", "; ", " && ", " || ", " | ", " & "):
            for redirect in ("", "<./cat "):
                command = (r"echo $'\''" + separator + redirect
                           + "UNLISTED_1111=x cat AGENTS.md # '")
                for check in (self.cli, self.hook):
                    with self.subTest(interface=check.__name__, command=command):
                        result = check(command, "reviewer")
                        self.assertIn("前置環境變數 UNLISTED_1111", result.stderr,
                                      f"exit={result.returncode}: {result.stderr}")
                        self.assertEqual(result.returncode, 2)

    def test_ansi_c_quote_in_other_forms_preserves_newline_before_unlisted_prefix(self):
        (self.wt / "AGENTS.md").write_text("sample", encoding="utf-8")
        words = (r"a$'\''b", r"""$'"\''""", "$\\\n" + r"'\''")
        for check in (self.cli, self.hook):
            for word in words:
                command = f"echo {word}\nUNLISTED_1111=x cat AGENTS.md # '"
                with self.subTest(interface=check.__name__, command=command):
                    result = check(command, "reviewer")
                    self.assertIn("前置環境變數 UNLISTED_1111", result.stderr,
                                  f"exit={result.returncode}: {result.stderr}")
                    self.assertEqual(result.returncode, 2)

    def test_unlisted_prefix_is_named_around_ansi_c_quotes_in_every_position(self):
        (self.wt / "AGENTS.md").write_text("sample", encoding="utf-8")
        prefixed = "UNLISTED_1111=x cat AGENTS.md"
        value = rf"TMPDIR=$'\'' {prefixed} # '"
        multiline = "echo $'a\\'\nb'\n" + f"{prefixed} # '"
        cases = (
            (self.cli, value),
            (self.hook, value),
            (self.cli, multiline),
            (self.hook, multiline),
            (self.cli, rf"<$'\'' {prefixed} # '"),
            (self.cli, f"bash -c $'{prefixed}'"),
        )
        for check, command in cases:
            with self.subTest(interface=check.__name__, command=command):
                result = check(command, "reviewer")
                self.assertIn("前置環境變數 UNLISTED_1111", result.stderr,
                              f"exit={result.returncode}: {result.stderr}")
                self.assertEqual(result.returncode, 2)

    def test_dollar_before_ordinary_quote_keeps_unlisted_prefix_named(self):
        (self.wt / "AGENTS.md").write_text("sample", encoding="utf-8")
        words = (r"\$'\'", r"$$'\'", '''"$'"''', r"'a$''\'", r"$'\\'")
        for word in words:
            command = f"echo {word}\nUNLISTED_1111=x cat AGENTS.md # '"
            with self.subTest(command=command):
                result = self.cli(command, "reviewer")
                self.assertIn("前置環境變數 UNLISTED_1111", result.stderr,
                              f"exit={result.returncode}: {result.stderr}")
                self.assertEqual(result.returncode, 2)

    def test_hook_names_unlisted_prefix_after_redirection(self):
        (self.wt / "AGENTS.md").write_text("sample", encoding="utf-8")
        (self.wt / "cat").touch()
        result = self.hook("<./cat LD_PRELOAD=/tmp/x.so cat AGENTS.md", "reviewer")
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("LD_PRELOAD", result.stderr)

    def test_unlisted_prefix_is_named_around_redirections_in_every_position(self):
        (self.wt / "AGENTS.md").write_text("sample", encoding="utf-8")
        (self.wt / "cat").touch()
        tail = "UNLISTED_1111=/tmp/x/cat cat AGENTS.md"
        cases = (
            (self.hook, f"< ./cat {tail}"),
            (self.hook, f"0<./cat {tail}"),
            (self.hook, f"<>./cat {tail}"),
            (self.hook, f"<'./cat' {tail}"),
            (self.hook, f"2>/dev/null {tail}"),
            (self.hook, f"2>&1 {tail}"),
            (self.hook, f"<./cat <./cat {tail}"),
            (self.hook, "<./cat UNLISTED_1111+=/tmp/x/cat cat AGENTS.md"),
            (self.hook, "<./cat UNLISTED_1111=~/cat cat AGENTS.md"),
            (self.hook, f"TMPDIR=/tmp/x <./cat {tail}"),
            (self.hook, f"<./cat TMPDIR=/tmp/x {tail}"),
            (self.hook, f"git status && <./cat {tail}"),
            (self.hook, f"<./cat {tail} | head -n 3"),
            (self.hook, f"bash -c '<./cat {tail}'"),
            (self.hook, f"<./cat UNLISTED_1111=/tmp/x/cat {DIFF}"),
            (self.hook, "<./cat UNLIST\\\nED_1111=/tmp/x/cat cat AGENTS.md"),
            (self.cli, "<./cat UNLIST\\\nED_1111=/tmp/x/cat cat AGENTS.md"),
        )
        for check, command in cases:
            with self.subTest(interface=check.__name__, command=command):
                result = check(command, "reviewer")
                self.assertIn(result.returncode, (2, 3) if check == self.cli else (2,),
                              result.stdout + result.stderr)
                self.assertIn("UNLISTED_1111", result.stderr)

    def test_hook_blocks_and_names_unlisted_append_prefix(self):
        (self.wt / "AGENTS.md").write_text("sample", encoding="utf-8")
        cases = (
            ("UNLISTED_1111", "UNLISTED_1111+=/tmp/x/cat cat AGENTS.md"),
            ("LD_PRELOAD", "LD_PRELOAD+=/tmp/x/cat cat AGENTS.md"),
            ("UNLISTED_1111", "TMPDIR=/tmp/x UNLISTED_1111+=/tmp/x/cat cat AGENTS.md"),
        )
        for name, command in cases:
            with self.subTest(command=command):
                result = self.hook(command, "reviewer")
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn(name, result.stderr)

    def test_unlisted_append_prefix_is_named_independently_of_value_syntax(self):
        (self.wt / "AGENTS.md").write_text("sample", encoding="utf-8")
        cases = (
            (self.cli, "TMPDIR=~/x UNLISTED_1111+=/tmp/x/cat cat AGENTS.md"),
            (self.hook, "TMPDIR=~/x UNLISTED_1111+=/tmp/x/cat cat AGENTS.md"),
            (self.hook, "UNLISTED_1111+=~/x/cat cat AGENTS.md"),
            (self.hook, 'UNLISTED_1111+="$PWD/cat" cat AGENTS.md'),
        )
        for check, command in cases:
            with self.subTest(interface=check.__name__, command=command):
                result = check(command, "reviewer")
                self.assertIn(result.returncode, (2, 3) if check == self.cli else (2,),
                              result.stdout + result.stderr)
                self.assertIn("UNLISTED_1111", result.stderr)

    def test_hook_names_unlisted_prefix_with_append_in_every_position(self):
        (self.wt / "AGENTS.md").write_text("sample", encoding="utf-8")
        commands = (
            "TMPDIR+=/tmp/x/cat UNLISTED_1111=1 cat AGENTS.md",
            "TMPDIR+=/tmp/x/cat UNLISTED_1111+=/tmp/x/cat cat AGENTS.md",
            "git status && UNLISTED_1111+=/tmp/x/cat cat AGENTS.md",
            "UNLISTED_1111+=/tmp/x/cat cat AGENTS.md | head -n 3",
            "bash -c 'UNLISTED_1111+=/tmp/x/cat cat AGENTS.md'",
            "UNLISTED_1111+=/tmp/x/cat bash -c 'cat AGENTS.md'",
            f"UNLISTED_1111+=/tmp/x/cat {DIFF}",
        )
        for command in commands:
            with self.subTest(command=command):
                result = self.hook(command, "reviewer")
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn("UNLISTED_1111", result.stderr)

    def test_unlisted_prefix_is_blocked_and_named_independently_of_value_syntax(self):
        (self.wt / "AGENTS.md").write_text("sample", encoding="utf-8")
        cases = (
            ("UNLISTED_1111", "~/x"),
            ("LD_PRELOAD", "~/x.so"),
            ("LD_PRELOAD", '"$PWD/x.so"'),
            ("UNLISTED_1111", "$PWD/x"),
            ("UNLISTED_1111", 'dir/"x"'),
        )
        for check in (self.cli, self.hook):
            for name, value in cases:
                command = f"{name}={value} cat AGENTS.md"
                with self.subTest(interface=check.__name__, command=command):
                    result = check(command, "reviewer")
                    self.assertIn(result.returncode, (2, 3) if check == self.cli else (2,),
                                  result.stdout + result.stderr)
                    self.assertIn(name, result.stderr)

    def test_unlisted_prefix_is_named_for_escaped_glob_and_brace_values(self):
        (self.wt / "AGENTS.md").write_text("sample", encoding="utf-8")
        values = (r"a\ b", "'a'b", "$'a b'", "*.so", "{a,b}", "${HOME}/x")
        for check in (self.cli, self.hook):
            for value in values:
                command = f"UNLISTED_1111={value} cat AGENTS.md"
                with self.subTest(interface=check.__name__, command=command):
                    result = check(command, "reviewer")
                    self.assertIn(result.returncode, (2, 3) if check == self.cli else (2,),
                                  result.stdout + result.stderr)
                    self.assertIn("UNLISTED_1111", result.stderr)

    def test_unlisted_prefix_is_named_in_every_position_independently_of_value_syntax(self):
        (self.wt / "AGENTS.md").write_text("sample", encoding="utf-8")
        commands = (
            "TMPDIR=~/x UNLISTED_1111=1 cat AGENTS.md",
            "TMPDIR=/tmp/x UNLISTED_1111=~/x cat AGENTS.md",
            "git status && UNLISTED_1111=~/x cat AGENTS.md",
            "UNLISTED_1111=~/x cat AGENTS.md | head -n 3",
        )
        for check in (self.cli, self.hook):
            for command in commands:
                with self.subTest(interface=check.__name__, command=command):
                    result = check(command, "reviewer")
                    self.assertIn(result.returncode, (2, 3) if check == self.cli else (2,),
                                  result.stdout + result.stderr)
                    self.assertIn("UNLISTED_1111", result.stderr)

    def test_unlisted_prefix_is_blocked_in_every_position(self):
        suite = "python3 -I -m unittest discover -s herdr-tracks/tests -p test_policy.py"
        commands = (
            f"git status && UNLISTED_1111=1 {DIFF}",
            f"UNLISTED_1111=1 {DIFF} | head -n 3",
            f"set -o pipefail; UNLISTED_1111=1 {suite} 2>&1 | tail -n 5",
            f"bash -c 'UNLISTED_1111=1 {DIFF}'",
            f"UNLISTED_1111=1 bash -c '{DIFF}'",
            f"UNLISTED_1111=1 cd {self.wt}",
        )
        for check in (self.cli, self.hook):
            for command in commands:
                with self.subTest(interface=check.__name__, command=command.replace(str(self.ws), "<ws>")):
                    result = check(command)
                    self.assertIn(result.returncode, (2, 3) if check == self.cli else (2,),
                                  result.stdout + result.stderr)
                    self.assertIn("UNLISTED_1111", result.stderr)

    def test_unlisted_prefix_is_blocked_and_named_for_uncovered_commands(self):
        (self.ws / "src").mkdir()
        diff = f"git -C {self.wt} diff HEAD~1"
        cases = (
            ("UNLISTED_1111", f"UNLISTED_1111=1 {diff}"),
            ("GIT_EXTERNAL_DIFF", f"GIT_EXTERNAL_DIFF='head -n 1 x' {diff}"),
            ("UNLISTED_1111", f"UNLISTED_1111=1 cd {self.ws}/src"),
        )
        for check in (self.cli, self.hook):
            for name, command in cases:
                with self.subTest(interface=check.__name__, command=command.replace(str(self.ws), "<ws>")):
                    result = check(command)
                    self.assertIn(result.returncode, (2, 3) if check == self.cli else (2,),
                                  result.stdout + result.stderr)
                    self.assertIn(name, result.stderr)

    def test_uncovered_commands_keep_decisions_without_unlisted_prefix(self):
        (self.ws / "src").mkdir()
        diff = f"git -C {self.wt} diff HEAD~1"
        cd = f"cd {self.ws}/src"
        commands = (diff, cd, f"PYTHONDONTWRITEBYTECODE=1 {diff}", f"TMPDIR={self.box}/tmp {cd}")
        for check, code in ((self.cli, 3), (self.hook, 0)):
            for command in commands:
                with self.subTest(interface=check.__name__, command=command.replace(str(self.ws), "<ws>")):
                    result = check(command)
                    self.assertEqual(result.returncode, code, result.stdout + result.stderr)

    def test_grep_end_anchor_keeps_assignment_pattern_as_argument(self):
        (self.wt / "AGENTS.md").write_text("sample", encoding="utf-8")
        cases = (
            ("reviewer", "grep 'VERSION=.*$' AGENTS.md"),
            ("reviewer", "grep 'version=1$' AGENTS.md"),
            ("builder", 'grep "version=1$" AGENTS.md'),
            ("reviewer", "grep -nE '^(def|version=1)$' AGENTS.md"),
        )
        for role, command in cases:
            for check in (self.cli, self.hook):
                with self.subTest(interface=check.__name__, command=command):
                    control = check(command.replace("$", ""), role)
                    self.assertEqual(control.returncode, 0, control.stderr)
                    result = check(command, role)
                    self.assertEqual(result.returncode, control.returncode, result.stderr)

    def test_echo_assignment_argument_after_ansi_c_quote_is_allowed(self):
        control = self.cli("echo 'x' a=1")
        self.assertEqual(control.returncode, 0, control.stderr)
        result = self.cli("echo $'x' a=1")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_dollar_quoted_arguments_with_assignment_text_keep_decisions(self):
        (self.wt / "AGENTS.md").write_text("sample", encoding="utf-8")
        commands = (
            "echo $'x' a=1",
            'echo $"x" a=1',
            "grep $'a version=1' AGENTS.md",
            r"grep $'\tversion=1' AGENTS.md",
        )
        for check in (self.cli, self.hook):
            for command in commands:
                with self.subTest(interface=check.__name__, command=command):
                    control = check(command.replace("$", ""))
                    self.assertEqual(control.returncode, 0, control.stderr)
                    result = check(command)
                    self.assertEqual(result.returncode, 0, result.stderr)

    def test_assignment_text_in_arguments_is_not_a_prefix(self):
        (self.wt / "AGENTS.md").write_text("sample", encoding="utf-8")
        commands = ("grep UNLISTED_1111=~/x AGENTS.md", "head -n 1 AGENTS.md UNLISTED_1111=~/x")
        for check in (self.cli, self.hook):
            for command in commands:
                with self.subTest(interface=check.__name__, command=command):
                    result = check(command, "reviewer")
                    self.assertEqual(result.returncode, 0, result.stderr)

    def test_append_text_in_arguments_is_not_a_prefix(self):
        (self.wt / "AGENTS.md").write_text("sample", encoding="utf-8")
        commands = ("grep UNLISTED_1111+=/tmp/x AGENTS.md", "head -n 1 AGENTS.md UNLISTED_1111+=/tmp/x/cat")
        for check in (self.cli, self.hook):
            for command in commands:
                with self.subTest(interface=check.__name__, command=command):
                    result = check(command, "reviewer")
                    self.assertEqual(result.returncode, 0, result.stderr)

    def test_continuations_and_redirections_without_prefix_keep_decisions(self):
        (self.wt / "AGENTS.md").write_text("sample", encoding="utf-8")
        cases = {
            "cat \\\nAGENTS.md": 0,
            "grep \\\nUNLISTED_1111=1 AGENTS.md": 0,
            "grep '\\\nUNLISTED_1111=1' AGENTS.md": 0,
            "grep UNLISTED_1111=1 <AGENTS.md": 0,
            "git diff \\\nHEAD~1": 2,
        }
        for check in (self.cli, self.hook):
            for command, code in cases.items():
                with self.subTest(interface=check.__name__, command=command):
                    result = check(command, "reviewer")
                    self.assertEqual(result.returncode, code, result.stdout + result.stderr)

    def test_listed_prefix_with_unparsed_value_stays_uncovered(self):
        (self.wt / "AGENTS.md").write_text("sample", encoding="utf-8")
        for value in ("~/x", '"$PWD/x"'):
            command = f"TMPDIR={value} cat AGENTS.md"
            with self.subTest(command=command):
                result = self.cli(command, "reviewer")
                self.assertEqual(result.returncode, 3, result.stdout + result.stderr)

    def test_documented_prefixes_stay_allowed(self):
        (self.wt / "worktree-tools/tests").mkdir(parents=True)
        config = self.ws / "sf.toml"
        lead_run = (f"HERDR_TRACKS_CONFIG={config} python3 -I {self.ws}/.herdr-tracks/app/use/lead_run.py "
                    f"--config {config} --issue 7 --slug demo --ws {self.ws} --cwd {self.ws}/src")
        cases = (
            ("builder", "cd worktree-tools/tests && PYTHONPATH=. python3 -m unittest discover -s . -p test_a.py -v"),
            ("builder", f"TMPDIR={self.box}/tmp python3 -I -m unittest discover -s tests -p test_a.py"),
            ("lead", lead_run),
        )
        for check in (self.cli, self.hook):
            for role, command in cases:
                with self.subTest(interface=check.__name__, command=command.replace(str(self.ws), "<ws>")):
                    result = check(command, role)
                    self.assertEqual(result.returncode, 0, result.stderr)

    def test_standalone_assignment_keeps_uncovered_decision(self):
        for command in ("B=/ws/.box; cat $B/f", 'N=1; echo "$N"', 'out=$(git status); echo "$out"'):
            for role in ("lead", "coordinator"):
                for check, expected in ((self.cli, 3), (self.hook, 0)):
                    with self.subTest(interface=check.__name__, role=role, command=command):
                        result = check(command, role)
                        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)

    def test_standalone_assignment_does_not_mask_next_prefix(self):
        command = "N=1; UNLISTED_1111=1 cat AGENTS.md"
        for role in ("lead", "coordinator"):
            for check in (self.cli, self.hook):
                with self.subTest(interface=check.__name__, role=role):
                    result = check(command, role)
                    self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                    self.assertIn("前置環境變數 UNLISTED_1111", result.stderr)

    def test_arithmetic_comparison_keeps_uncovered_decision(self):
        for command in ("echo $((n<1))", "echo $((n==1))"):
            with self.subTest(interface="check-command", command=command):
                result = self.cli(command)
                self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
            for role in ("lead", "coordinator"):
                with self.subTest(interface="hook", role=role, command=command):
                    result = self.hook(command, role)
                    self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                    self.assertIn("含不支援的 Shell 群組語法", result.stderr)
                    self.assertNotIn("前置環境變數", result.stderr)

    def test_arithmetic_expansion_assignment_keeps_uncovered_decision(self):
        for command in ("echo $((n=1))", "echo $((n+=1))", 'echo "$((n=1))"', "echo $((1+(n=1)))",
                        "echo $((n==$(pwd)))"):
            with self.subTest(interface="check-command", command=command):
                result = self.cli(command)
                self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
            for role in ("lead", "coordinator"):
                with self.subTest(interface="hook", role=role, command=command):
                    result = self.hook(command, role)
                    self.assertNotIn("前置環境變數", result.stderr)

    def test_arithmetic_command_keeps_uncovered_decision(self):
        for command in ("((n==1))", "((n=1))", "(( n = 1 ))", "((n+=1))", "git status && ((n=1))"):
            with self.subTest(interface="check-command", command=command):
                result = self.cli(command)
                self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
            for role in ("lead", "coordinator"):
                with self.subTest(interface="hook", role=role, command=command):
                    result = self.hook(command, role)
                    self.assertNotIn("前置環境變數", result.stderr)

    def test_unlisted_prefix_is_named_inside_and_around_arithmetic(self):
        prefixed = "UNLISTED_1111=1 cat AGENTS.md"
        commands = (
            f"echo $((1+$({prefixed})))",
            f"echo $((n==$({prefixed})))",
            f"echo $((1+`{prefixed}`))",
            f"((1+$({prefixed})))",
            f"echo $((n<1)); {prefixed}",
            "UNLISTED_1111=1 echo $((n<1))",
            f"({prefixed})",
        )
        for check in (self.cli, self.hook):
            for command in commands:
                with self.subTest(interface=check.__name__, command=command):
                    result = check(command, "lead")
                    self.assertIn("前置環境變數 UNLISTED_1111", result.stderr,
                                  f"exit={result.returncode}: {result.stderr}")
                    self.assertEqual(result.returncode, 2)

    def test_unparsed_assignment_text_keeps_uncovered_decision(self):
        for command in ("grep 'a b=1 AGENTS.md", 'echo "$(pwd) b=1'):
            with self.subTest(interface="check-command", command=command):
                result = self.cli(command)
                self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
            for role in ("lead", "coordinator"):
                with self.subTest(interface="hook", role=role, command=command):
                    result = self.hook(command, role)
                    self.assertNotIn("前置環境變數", result.stderr)

    def test_long_option_with_command_substitution_is_not_a_prefix(self):
        command = 'grep -r --include=*.md TODO "$(pwd)"'
        with self.subTest(interface="check-command"):
            result = self.cli(command)
            self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
        for role in ("lead", "coordinator"):
            with self.subTest(interface="hook", role=role):
                result = self.hook(command, role)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_assignment_text_inside_words_with_command_substitution_keeps_decisions(self):
        commands = (
            "grep -r --include=*.md TODO `pwd`",
            'demo --prefix="$(pwd)"',
            'demo -Dname=1 "$(pwd)"',
            'demo a.b=1 "$(pwd)"',
            'demo "https://example.com/?q=1" "$(pwd)"',
        )
        for command in commands:
            with self.subTest(interface="check-command", command=command):
                result = self.cli(command)
                self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
            with self.subTest(interface="hook", command=command):
                result = self.hook(command, "lead")
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_unlisted_prefix_is_named_with_command_substitution_in_every_position(self):
        prefixed = "UNLISTED_1111=1 cat AGENTS.md"
        commands = (
            'UNLISTED_1111="$(pwd)" cat AGENTS.md',
            'UNLISTED_1111=1 cat "$(pwd)/AGENTS.md"',
            'TMPDIR=/tmp/x UNLISTED_1111=1 cat "$(pwd)/AGENTS.md"',
            f'cat "$(pwd)/AGENTS.md"\n{prefixed}',
            f'cat "$(pwd)/AGENTS.md";{prefixed}',
            f'cat "$(pwd)/AGENTS.md"&&{prefixed}',
            f'cat "$(pwd)/AGENTS.md"|{prefixed}',
            f'cat "$({prefixed})"',
            f"cat `{prefixed}`",
        )
        for check in (self.cli, self.hook):
            for command in commands:
                with self.subTest(interface=check.__name__, command=command):
                    result = check(command, "lead")
                    self.assertIn("前置環境變數 UNLISTED_1111", result.stderr,
                                  f"exit={result.returncode}: {result.stderr}")
                    self.assertEqual(result.returncode, 2)

    def test_existing_decisions(self):
        cases = {
            DIFF: 0,
            "git push --force": 2,
            "UNLISTED_1111=1 git push --force": 2,
            f"GIT_CONFIG_GLOBAL=/tmp/x {DIFF}": 2,
            f"{TOKEN} {VIEW}": 0,
            "PYTHONDONTWRITEBYTECODE=1 python3 -I -m unittest discover -s herdr-tracks/tests -p test_a.py -q": 0,
        }
        for check in (self.cli, self.hook):
            for command, code in cases.items():
                with self.subTest(interface=check.__name__, command=command):
                    result = check(command)
                    self.assertEqual(result.returncode, code, result.stderr)
