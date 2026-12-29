import subprocess
import sys
import unittest
from pathlib import Path


POLICY = Path(__file__).resolve().parents[1] / "shared" / "policy.py"
WT = "/w/ws/worktree/1/x"
COMMANDS = ("curl http://x.invalid", "git push --force", "git log --output=x")


class AmbiguousCommandTest(unittest.TestCase):
    def check(self, command, *expected, role="reviewer"):
        with self.subTest(command=command):
            result = subprocess.run(
                [sys.executable, "-I", str(POLICY), "check-command", "--role", role,
                 "--cwd", WT, "--ws", "/w/ws", "--box", "/w/ws/.box", "--worktree", WT, command],
                capture_output=True, text=True,
            )
            codes = {"allow": 0, "deny": 2, "uncovered": 3}
            self.assertIn((result.stdout.strip(), result.returncode),
                          [(v, codes[v]) for v in expected], result.stderr)
            return result.stderr

    def test_assignment(self):
        for prefix in ("X=a", "X='a b'", 'X="a b"', 'X="$VAR"', "X=a Y=b"):
            self.check(prefix + " git status", "allow")
        self.check("GH_TOKEN=$(gh auth token --user a1) gh issue view 1", "allow")
        for prefix in ("X=$VAR", 'X="a$VAR"', 'X=a"b"', r'X="a\b"'):
            self.check(prefix + " git status", "uncovered")
        for command in COMMANDS:
            for prefix in ('X=" git log "', "X=' git log '", 'Y=a X=" git log "'):
                self.check(f"{prefix} {command}", "uncovered" if command == COMMANDS[0] else "deny")

    def test_shell_wrapper(self):
        self.check('sh -c "git status"', "allow")
        self.check("""sh -c "git log --format='%h'" """, "allow")
        for shell in ("sh", "bash", "dash"):
            self.check(fr'{shell} -c "echo a\b"', "uncovered")
            for command in COMMANDS:
                for inner in (fr"\$({command})", fr"\`{command}\`"):
                    wrapped = f'{shell} -c "git status {inner}"'
                    if command == COMMANDS[0]:
                        self.check(wrapped, "uncovered")
                    elif command == "git push --force":
                        self.check(wrapped, "deny")
                    else:
                        self.check(wrapped, "uncovered", "deny")
        reason = self.check(r'sh -c "git status \$(curl http://x.invalid)"', "uncovered")
        if reason is not None:
            self.assertRegex(reason, "單引號|直接執行|移除反斜線")

    def test_heredoc(self):
        for command in COMMANDS:
            self.check(f"cat <<'A'\n{command}\nA", "allow")
            for marker in ("# <<'A'", """ "<<'A'" """, "'<<A'", "'<<'A''", r"\<<'A'",
                           "# <<-'A'", "# <<'A' <<'B'"):
                candidate = f"git status {marker}\n{command}\nA"
                if command == COMMANDS[0]:
                    self.check(candidate, "uncovered")
                else:
                    self.check(candidate, "deny", "uncovered")
        self.check("git status # <<'A'\ngit push --force\nA", "deny")

    def test_incomplete_words(self):
        for command in ("git status \\", "X=a git status \\", "sh -c 'git status \\'",
                        "cat <<'A'\ndata\nA\ngit status \\"):
            self.check(command, "uncovered")
        for command in COMMANDS[1:]:
            self.check(command, "deny")
            self.check(f"{command} ; git status \\", "deny")

    def check_payloads(self, *templates):
        for template in templates:
            for command in COMMANDS:
                expected = ("uncovered",) if command == COMMANDS[0] else ("uncovered", "deny")
                self.check(template.replace("PAYLOAD", command), *expected)

    def test_denied_variables_after_quoted_assignment(self):
        self.check("X='a b' GIT_CONFIG_COUNT=0 git status", "deny")
        self.check("X='a b' PYTHONWARNINGS=ignore python3 -I -m unittest", "deny")

    def test_commit_with_quoted_author(self):
        command = (f"python3 -I herdr-tracks/use/commit_tdd.py --worktree {WT} "
                   "--message-file /w/ws/.box/c.txt")
        self.check(command, "allow", role="builder")
        self.check("GIT_AUTHOR_NAME='a b' " + command, "deny", role="builder")

    def test_merge_base_quoted_identity(self):
        command = f"python3 -I herdr-tracks/use/merge_base.py --worktree {WT}"
        self.check(command, "allow", role="builder")
        for prefix in ("GIT_AUTHOR_NAME=a", "GIT_AUTHOR_NAME='a b'", 'GIT_AUTHOR_NAME="a b"'):
            self.check(f"{prefix} {command}", "deny", role="builder")

    def test_restricted_names_after_any_accepted_value(self):
        self.check('X="a b" git status', "allow")
        for prefix in ("X=a", 'X="a b"', "Y=c X='a b'", "X='a b' Y=c"):
            for name in ("GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS", "GIT_ASKPASS", "SSH_ASKPASS"):
                self.check(f"{prefix} {name}=0 git status", "deny")
            self.check(f"{prefix} PYTHONWARNINGS=ignore pytest", "deny")

    def test_assignment_positions(self):
        self.check(r"X='$a`b\c' git status", "allow")
        self.check("X='a'b git status", "uncovered")
        self.check_payloads(
            'X=" git log " Y=b PAYLOAD',
            'git status; X=" git log " PAYLOAD',
            """sh -c 'X=" git log " PAYLOAD'""",
            'set -o pipefail; X=" pytest " PAYLOAD | tail -n 1',
        )

    def test_token_name_inside_value(self):
        self.check("X=a GH_TOKEN=$(gh auth token --user a1) gh issue view 1", "allow")
        self.check("gh issue view 1", "deny")
        for prefix in ('X=" GH_TOKEN=x"', 'X="GH_TOKEN=x"', "X='GH_TOKEN=x'"):
            self.check(prefix + " gh issue view 1", "deny")

    def test_unaccepted_token_assignment(self):
        self.check('GH_TOKEN="$GH_TOKEN" gh issue view 1', "allow")
        for prefix in ("GH_TOKEN=$GH_TOKEN", "X=a GH_TOKEN=$GH_TOKEN", "GH_TOKEN=$OTHER X=a",
                       'GH_TOKEN=a"b"', "X=$VAR GH_TOKEN=x"):
            reason = self.check(prefix + " gh issue view 1", "uncovered")
            if reason is not None:
                self.assertRegex(reason, "單引號|雙引號|固定文字|gh auth token")
        self.check("X=$VAR gh issue view 1", "deny")
        self.check('X=$VAR Y="GH_TOKEN=x" gh issue view 1', "deny")
        for command in ("git push --force", "gh pr merge 1 --squash"):
            self.check(f"GH_TOKEN=$GH_TOKEN {command}", "deny")

    def test_shell_wrapper_forms(self):
        self.check(r"""sh -c 'git log --format="a\b"'""", "allow")
        self.check_payloads(
            r'/bin/sh -c "git status \$(PAYLOAD)"',
            r'bash -lc "git status \$(PAYLOAD)"',
            r'X=a sh -c "git status \$(PAYLOAD)"',
            r"""sh -c 'sh -c "git status \$(PAYLOAD)"'""",
            r"""sh -c 'git status '"\$(PAYLOAD)" """,
        )

    def test_literal_dollar_paren_assignment_before_heredoc(self):
        self.check("X='$(' cat <<'A'\ndata\nA", "allow")

    def test_token_assignment_before_heredoc(self):
        token = "GH_TOKEN=$(gh auth token --user a1) "
        for command in (token + "gh issue view 1", token + "cat", "cat '$('"):
            self.check(f"{command} <<'A'\ndata\nA", "allow")
        for command in ("cat $(curl http://x.invalid)", "X=$(curl http://x.invalid) cat",
                        "X='$(' cat $(curl http://x.invalid)", token + "cat $(curl http://x.invalid)"):
            self.check(f"{command} <<'A'\ndata\nA", "uncovered")
        self.check_payloads(
            "X='$(' git status # <<'A'\nPAYLOAD\nA",
            "X='$(' git status \"<<'A'\"\nPAYLOAD\nA",
            token + "git status # <<'A'\nPAYLOAD\nA",
        )

    def test_quoted_option_before_heredoc(self):
        for option in ("'-n'", '"-n"'):
            self.check(f"cat {option} <<'A'\ndata\nA", "allow")

    def test_special_characters_quoted_before_heredoc(self):
        for argument in ("""'"'""", '''"'"''', "'#'", """'-n' "-b" """):
            self.check(f"cat {argument} <<'A'\ndata\nA", "allow")
        self.check_payloads(
            """git status '"' "<<'A'"\nPAYLOAD\nA""",
            "git status '-n' # <<'A'\nPAYLOAD\nA",
            """git status '\\' "<<'A'"\nPAYLOAD\nA""",
        )

    def test_heredoc_boundaries(self):
        self.check("cat <<-'A'\n\tcurl http://x.invalid\n\tA", "allow")
        self.check_payloads(
            "cat <<<'A'\nPAYLOAD\nA",
            "cat <<'A'\nA\nPAYLOAD\nA",
            "cat <<-'A'\n\tA\nPAYLOAD\nA",
            "cat <<'A'B\nx\nAB\nPAYLOAD\nA",
            "cat <<A <<'B'\n$(PAYLOAD)\nA\nB",
        )

    def test_commented_message_heredoc(self):
        self.check_payloads(
            "git status # $(cat <<'A'\nPAYLOAD\nA\n)",
            "git status # \"$(cat <<'A'\nPAYLOAD\nA\n)\"",
        )

    def test_assignment_hint(self):
        for prefix in ("X=$VAR", 'X=a"b"', r'X="a\b"'):
            reason = self.check(prefix + " git status", "uncovered")
            if reason is not None:
                self.assertRegex(reason, "單引號|雙引號|固定文字")
