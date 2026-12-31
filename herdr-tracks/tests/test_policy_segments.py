import json
import os
import subprocess
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
WT = "/ws/worktree/1/x"


class SegmentTest(unittest.TestCase):
    def check(self, command, *expected):
        codes = {"allow": 0, "deny": 2, "uncovered": 3}
        with self.subTest(command=command, interface="cli"):
            result = subprocess.run(
                [sys.executable, "-I", ROOT / "shared/policy.py", "check-command", command,
                 "--role", "builder", "--worktree", WT, "--cwd", WT],
                capture_output=True, text=True,
            )
            self.assertIn((result.stdout.strip(), result.returncode),
                          [(v, codes[v]) for v in expected], result.stderr)
        with self.subTest(command=command, interface="hook"):
            env = {k: v for k, v in os.environ.items() if not k.startswith("HERDR_TRACKS_")}
            env.update(HERDR_TRACKS_AGENT="1", HERDR_TRACKS_ROLE="builder",
                       HERDR_TRACKS_WORKTREE=WT, HERDR_TRACKS_WS="/ws")
            data = {"hook_event_name": "PreToolUse", "cwd": WT, "tool_name": "Bash",
                    "tool_input": {"command": command}}
            result = subprocess.run(
                [sys.executable, "-I", ROOT / "hooks/policy_guard.py"],
                input=json.dumps(data), env=env, capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 0 if "allow" in expected else 2, result.stderr)

    def test_non_bash_redirect(self):
        for shell in ("sh", "dash"):
            self.check(f"{shell} -c 'echo a &>/dev/null unknown_demo_tool x'", "uncovered")
            self.check(f"{shell} -c 'echo a &>/dev/null git push --force'", "uncovered", "deny")
            self.check(f"{shell} -c 'echo a &>/dev/null'", "uncovered")
            self.check(f"""{shell} -c 'echo "&>/dev/null"'""", "allow")
            self.check(f"{shell} -c \"echo '&>/dev/null'\"", "allow")
            self.check(f"{shell} -c 'echo a >/dev/null'", "allow")
        self.check("bash -c 'echo a &>/dev/null unknown_demo_tool x'", "allow")
        self.check("echo a &>/dev/null", "allow")

    def test_split_non_bash_redirect(self):
        for shell in ("sh", "dash"):
            command = "echo $\\\n${ #\\\necho a &\\\n>/dev/null gh pr merge 1"
            self.check(f"{shell} -c '{command}'", "deny")
            self.check(f"{shell} -c 'echo a &\\\n>/dev/null unknown_demo_tool x'", "uncovered")
            self.check(f"{shell} -c 'echo a &\\\n>/dev/null gh pr merge 1'", "uncovered", "deny")
            self.check(f"{shell} -c 'echo a &\\\n>/dev/null'", "uncovered")

    def test_non_bash_redirect_invocations(self):
        for command in (
            "/bin/sh -c 'echo a &>/dev/null unknown_demo_tool x'",
            "FOO=1 sh -c 'echo a &>/dev/null unknown_demo_tool x'",
            "sh -ec 'echo a &>/dev/null unknown_demo_tool x'",
            "bash -c \"sh -c 'echo a &>/dev/null unknown_demo_tool x'\"",
            "sh -c 'echo a &>>/dev/null unknown_demo_tool x'",
            "dash -c 'echo a &>>/dev/null unknown_demo_tool x'",
        ):
            self.check(command, "uncovered")
        self.check("sh -c 'echo ok' && echo a &>/dev/null", "allow")
        self.check("sh -c 'echo a >/dev/null 2>&1'", "allow")

    def test_quoted_heredoc_data_ignored_by_hash_check(self):
        for line in ("echo ok", "gh pr merge 1"):
            self.check(f"cat <<'EOF'\n$ #\\\n{line}\nEOF", "allow")

    def test_heredoc_data_does_not_complete_hash_check_outside(self):
        self.check("cat <<'EOF'\n$\nEOF\necho '#\\\ntext'", "allow")
        for line in ("text", "gh pr merge 1"):
            self.check(f"cat <<'EOF'\n#\\\n{line}\nEOF\necho \"$HOME\"", "allow")

    def test_other_masked_heredoc_forms_ignored_by_hash_check(self):
        for line in ("echo ok", "gh pr merge 1"):
            self.check(f"cat <<-'EOF'\n\t$ #\\\n\t{line}\n\tEOF", "allow")
            self.check(f"echo \"$(cat <<'EOF'\n$ #\\\n{line}\nEOF\n)\"", "allow")

    def test_unmasked_heredoc_and_command_after_marked_data_still_checked(self):
        self.check("cat <<EOF\n$ #\\\ngh pr merge 1\nEOF", "deny")
        data = "cat <<'EOF'\n$ #\\\necho ok\nEOF\necho $ #\\\n"
        self.check(data + "unknown_demo_tool x", "uncovered")
        self.check(data + "gh pr merge 1", "deny")

    def test_command_after_quoted_heredoc_still_checked(self):
        self.check("cat <<'EOF'\ndata\nEOF\necho $ #\\\ngh pr merge 1", "deny")

    def test_comment_ending_in_backslash(self):
        self.check("echo x #\\\nunknown_demo_tool x", "uncovered")
        self.check("echo x # text\\\ngit push --force", "uncovered", "deny")
        self.check("echo x # text\\\necho ok", "uncovered")
        self.check("echo x #\nunknown_demo_tool x", "uncovered")
        self.check("echo x #\necho ok", "allow")
        self.check("echo x \\\necho ok", "allow")
        for quote in ("'", '"'):
            self.check(f"echo {quote}#\\\ntext{quote}", "allow")

    def test_comment_position_and_content(self):
        for command in (
            "echo x\t#\\\nunknown_demo_tool x",
            "echo x \\\n# text\\\nunknown_demo_tool x",
            "echo x # '\\\nunknown_demo_tool x #'",
            'echo x # "\\\nunknown_demo_tool x #"',
            "bash -c 'echo x #\\\nunknown_demo_tool x'",
            "sh -c 'echo x #\\\nunknown_demo_tool x'",
        ):
            self.check(command, "uncovered")
        self.check("echo a#\\\nb", "allow")
        self.check("echo a#b \\\nc", "allow")
        self.check("echo x # text\necho a \\\nb", "allow")

    def test_quote_in_comment_does_not_hide_next_line_ambiguity(self):
        for tail, expected in (
            ("unknown_demo_tool x", ("uncovered",)),
            ("gh pr merge 1", ("uncovered", "deny")),
        ):
            self.check(f'echo x # "\necho y #\\\n{tail} # "', *expected)
            self.check(f"""sh -c 'echo x # "\necho y &>/dev/null {tail} # "'""", *expected)

    def test_single_quote_in_comment_does_not_hide_next_line_ambiguity(self):
        for tail, expected in (
            ("unknown_demo_tool x", ("uncovered",)),
            ("gh pr merge 1", ("uncovered", "deny")),
        ):
            self.check(f"echo x # don't\necho y #\\\n{tail} # '", *expected)
            self.check(f"sh -c \"echo x # '\necho y &>/dev/null {tail} # '\"", *expected)
        for quote in ("'", '"'):
            self.check(f"echo x # {quote}\necho ok # {quote}", "allow")
            self.check(f"echo x # {quote}a{quote}\necho {quote}#\\\nb{quote}", "allow")
        self.check("bash -c 'echo x # \"\necho y &>/dev/null # \"'", "allow")

    def test_unmatched_quote_in_ordinary_comment(self):
        self.check("echo ok # don't", "uncovered")

    def test_separator_or_substitution_in_ordinary_comment(self):
        self.check("echo x # ; unknown_demo_tool x", "uncovered")
        self.check("echo x # ; gh pr merge 1", "deny")
        self.check("echo x # $(id)", "uncovered")
        self.check("echo x # `id`", "uncovered")
        self.check("echo x # text", "allow")

    def test_hash_continuation_with_expansion_markers(self):
        for word in ("$\\\n${", "$$\\\n{", "$\\\n$\\\n{", "'$'", "'`'"):
            self.check(f"echo {word} #\\\nunknown_demo_tool x", "uncovered")
            self.check(f"echo {word} #\\\ngh pr merge 1", "deny")
        for marker in ("$", "`"):
            self.check(f"echo '{marker} #\\\ntext'", "uncovered")
        self.check("echo $\\\n${ \\\ntext", "allow")
        self.check("echo $$ # text\necho a \\\nb", "allow")

    def test_hash_continuation_and_expansion_marker_on_separate_lines(self):
        for marker in ('"$HOME"', "'`'"):
            self.check(f"echo '#\\\ntext'\necho {marker}", "uncovered")
            self.check(f"echo {marker}\necho '#\\\ntext'", "uncovered")
        self.check("echo '#\\\ntext'\necho ok", "allow")

    def test_split_expansion_before_comment_text_and_inside_shell(self):
        for comment in ("#", "# text"):
            for template in ("{}", "bash -c '{}'", "sh -c '{}'", "dash -c '{}'"):
                hidden = f"echo $\\\n${{ {comment}\\\n"
                self.check(template.format(hidden + "unknown_demo_tool x"), "uncovered")
                self.check(template.format(hidden + "gh pr merge 1"), "deny")
        for shell in ("sh", "dash"):
            self.check(f"{shell} -c 'echo \"&\\\n>/dev/null\"'", "allow")

    def test_comment_after_pid_expansion_and_literal_brace(self):
        for word in ("$${", "$$$${", "$${x}"):
            self.check(f"echo {word} #\\\ngh pr merge 1", "uncovered", "deny")
            self.check(f"echo {word} #\\\nunknown_demo_tool x", "uncovered")
            self.check(f"echo {word}", "allow")
        self.check("echo $${ # }\\\ngh pr merge 1", "uncovered", "deny")

    def test_pid_expansion_inside_and_before_parameter_expansion(self):
        self.check("echo ${x:-$${} #\\\ngh pr merge 1", "uncovered", "deny")
        self.check("echo ${x:-$${} #\\\nunknown_demo_tool x", "uncovered")
        self.check("echo $$#\\\necho ok", "allow")
        self.check("echo $$${x:- #}; unknown_demo_tool x", "uncovered")
        self.check("echo $$${x:- #}; gh pr merge 1", "deny")
        self.check("sh -c 'echo $$${x:- #}; echo a &>/dev/null unknown_demo_tool x'", "uncovered")
        self.check("sh -c 'echo $$${x:- #}; echo a'", "allow")

    def test_hash_in_parameter_expansion_preserves_following_command(self):
        self.check("echo ${x:- #}; unknown_demo_tool x", "uncovered")
        self.check("echo ${x:- #}; gh pr merge 1", "deny")

    def test_hash_in_ansi_c_quote_preserves_following_command(self):
        self.check("echo $'\\' #'; unknown_demo_tool x", "uncovered")
        self.check("echo $'\\' #'; gh pr merge 1", "uncovered", "deny")

    def test_non_bash_redirect_after_hash_in_parameter_expansion(self):
        for shell in ("sh", "dash"):
            self.check(f"{shell} -c 'echo ${{x:- #}}; echo a &>/dev/null unknown_demo_tool x'", "uncovered")
            self.check(f"{shell} -c 'echo ${{x:- #}}; echo a &>/dev/null gh pr merge 1'", "uncovered", "deny")
            self.check(f"{shell} -c 'echo ${{x:- #}}; echo a'", "allow")
        self.check("bash -c 'echo ${x:- #}; echo a &>/dev/null'", "allow")

    def test_forbidden_command_after_ambiguous_segment(self):
        self.check("echo x\ngh pr merge 1", "deny")
        self.check("echo x # text\\\ngh pr merge 1", "uncovered", "deny")
        for shell in ("sh", "dash"):
            self.check(f"{shell} -c 'echo a; gh pr merge 1'", "deny")
            self.check(f"{shell} -c 'echo a &>/dev/null gh pr merge 1'", "uncovered", "deny")
