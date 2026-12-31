import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


POLICY = Path(__file__).resolve().parents[1] / "shared" / "policy.py"
WT = "/w/ws/worktree/1/demo"


class GitChangesTest(unittest.TestCase):
    def check_commands(self, commands, expected, roles=("builder", "test_writer")):
        for role in roles:
            for command in commands:
                with self.subTest(role=role, command=command):
                    result = subprocess.run(
                        [sys.executable, "-I", str(POLICY), "check-command",
                         "--role", role, "--cwd", WT, "--worktree", WT,
                         "--ws", "/w/ws", "--box", "/w/ws/.box", command],
                        capture_output=True, text=True,
                    )
                    self.assertIn((result.stdout.strip(), result.returncode), expected, result.stderr)

    def test_config_writes_denied(self):
        self.check_commands((
            "git config core.editor true",
            "git -C . config --local --unset core.editor",
            "git config --global --add alias.demo status",
            "git config --remove-section alias",
        ), {("deny", 2)})
        self.check_commands(("git config --get core.editor",), {("allow", 0), ("uncovered", 3)})

    def test_config_write_forms_denied_for_agent_roles(self):
        roles = ("coordinator", "lead", "supervisor", "builder", "tester", "test_writer", "reviewer", "researcher")
        self.check_commands((
            "git config set core.editor true",
            "git config unset core.editor",
            "git config rename-section alias other",
            "git config --replace-all core.editor true",
            "git config --edit",
            "/usr/bin/git config core.editor true",
            "sh -c 'git config core.editor true'",
        ), {("deny", 2)}, roles)
        self.check_commands((
            "git config get core.editor",
            "git config --list",
            "git config core.editor",
        ), {("allow", 0), ("uncovered", 3)}, roles)
        self.check_commands(("grep -n 'git config core.editor true' README.md",), {("allow", 0)}, roles)

    def test_add_directory_after_cd_denied(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp).resolve()
            wt = ws / "worktree" / "1" / "demo"
            (wt / "tests" / "nested_cases").mkdir(parents=True)
            (wt / "tests" / "nested_cases" / "test_demo.py").touch()
            for role in ("builder", "test_writer"):
                for command, expected in (
                    ("cd tests; git add nested_cases", ("deny", 2)),
                    ("cd tests\ngit add nested_cases", ("deny", 2)),
                    ("sh -c 'cd tests; git add nested_cases'", ("deny", 2)),
                    ("cd tests && git add nested_cases", ("deny", 2)),
                    ("cd tests && git add nested_cases/test_demo.py", ("allow", 0)),
                ):
                    with self.subTest(role=role, command=command):
                        result = subprocess.run(
                            [sys.executable, "-I", str(POLICY), "check-command",
                             "--role", role, "--cwd", wt, "--worktree", wt,
                             "--ws", ws, "--box", ws / ".box", command],
                            cwd=wt, capture_output=True, text=True,
                        )
                        self.assertEqual((result.stdout.strip(), result.returncode), expected, result.stderr)

    def test_add_directory_after_unresolved_cd_denied(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp).resolve()
            wt = ws / "worktree" / "1" / "demo"
            cases = wt / "tests" / "nested_cases"
            cases.mkdir(parents=True)
            (cases / "test_demo.py").touch()
            for role in ("lead", "supervisor", "builder", "test_writer"):
                for command, expected in (
                    ('cd "$DIR" && git add nested_cases', ("deny", 2)),
                    ("git status; cd tests && git add nested_cases", ("deny", 2)),
                    ("cd tests; sh -c 'git add nested_cases'", ("deny", 2)),
                    (f"cd tests; git add {cases}/test_demo.py", ("deny", 2)),
                    (f"cd tests && git add {cases}/test_demo.py", ("allow", 0)),
                    ("git status; git add tests/nested_cases/test_demo.py", ("allow", 0)),
                ):
                    with self.subTest(role=role, command=command):
                        result = subprocess.run(
                            [sys.executable, "-I", str(POLICY), "check-command",
                             "--role", role, "--cwd", wt, "--worktree", wt,
                             "--ws", ws, "--box", ws / ".box", command],
                            cwd=wt, capture_output=True, text=True,
                        )
                        self.assertEqual((result.stdout.strip(), result.returncode), expected, result.stderr)

    def test_add_directory_created_in_same_command_denied(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp).resolve()
            wt = ws / "worktree" / "1" / "demo"
            (wt / "tests").mkdir(parents=True)
            (wt / "tests" / "test_demo.py").touch()
            for role in ("builder", "test_writer"):
                for command in (
                    "cp -r tests copied && git add copied",
                    "mv tests moved && git add moved",
                    "git mv tests moved && git add moved",
                    "mkdir created && git add created",
                ):
                    with self.subTest(role=role, command=command):
                        result = subprocess.run(
                            [sys.executable, "-I", str(POLICY), "check-command",
                             "--role", role, "--cwd", wt, "--worktree", wt,
                             "--ws", ws, "--box", ws / ".box", command],
                            cwd=wt, capture_output=True, text=True,
                        )
                        self.assertEqual((result.stdout.strip(), result.returncode), ("deny", 2), result.stderr)

    def check_directory_commands(self, commands, expected):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp).resolve()
            wt = ws / "worktree" / "1" / "demo"
            (wt / "docs").mkdir(parents=True)
            (wt / "tests" / "nested_cases").mkdir(parents=True)
            (wt / "tests" / "test_demo.py").touch()
            (wt / "tests" / "nested_cases" / "test_case.py").touch()
            for role in ("lead", "supervisor", "builder", "test_writer"):
                for command in commands:
                    with self.subTest(role=role, command=command):
                        result = subprocess.run(
                            [sys.executable, "-I", str(POLICY), "check-command",
                             "--role", role, "--cwd", wt, "--worktree", wt,
                             "--ws", ws, "--box", ws / ".box", command.replace("<wt>", str(wt))],
                            cwd=wt, capture_output=True, text=True,
                        )
                        self.assertEqual((result.stdout.strip(), result.returncode), expected, result.stderr)

    def test_add_created_directory_across_separators_and_wrappers_denied(self):
        self.check_directory_commands((
            "cp -r tests copied; git add copied",
            "cp -r tests copied\ngit add copied",
            "sh -c 'cp -r tests copied && git add copied'",
            "cp -r tests copied && sh -c 'git add copied'",
            "sh -c 'cp -r tests copied' && git add copied",
        ), ("deny", 2))

    def test_add_created_directory_target_forms_denied(self):
        self.check_directory_commands((
            "cp -r tests copied && git add <wt>/copied",
            "cp -r tests copied && git add copied/nested_cases",
            "cp -r tests copied && git status && git add copied",
            "cd docs && cp -r ../tests copied && git add copied",
            "mv tests/nested_cases docs/nested_cases && git add docs/nested_cases",
        ), ("deny", 2))

    def test_add_file_replaced_by_directory_denied(self):
        self.check_directory_commands((
            "rm tests/test_demo.py && mkdir tests/test_demo.py && git add tests/test_demo.py",
            "rm tests/test_demo.py && mv docs tests/test_demo.py && git add tests/test_demo.py",
        ), ("deny", 2))

    def test_add_file_after_unlisted_command_denied(self):
        self.check_directory_commands((
            "ls tests && git add tests/test_demo.py",
            "echo ok && git add tests/test_demo.py",
            "touch tests/test_new.py && git add tests/test_new.py",
            "git show HEAD && git add tests/test_demo.py",
            "python3 -I -m unittest discover -s tests && git add tests/test_demo.py",
            "cp -r tests copied && git add tests/test_demo.py",
            "mkdir created; git add tests/test_demo.py",
        ), ("deny", 2))
        self.check_directory_commands((
            "git status && git add tests/test_demo.py",
            "git diff && git add tests/test_demo.py",
            "git log -1 && git add tests/test_demo.py",
            "git add tests/test_demo.py && git add tests/nested_cases/test_case.py",
            "git add tests/test_demo.py && ls tests",
        ), ("allow", 0))

    def test_add_file_after_joined_or_wrapped_command_denied(self):
        self.check_directory_commands((
            "ls tests | git add tests/test_demo.py",
            "ls tests || git add tests/test_demo.py",
            "ls tests & git add tests/test_demo.py",
            "sh -c 'ls tests' && git add tests/test_demo.py",
            "ls tests && sh -c 'git add tests/test_demo.py'",
            "sh -c 'ls tests && git add tests/test_demo.py'",
        ), ("deny", 2))
        self.check_directory_commands((
            "sh -c 'git add tests/test_demo.py'",
        ), ("allow", 0))

    def test_add_all_denied(self):
        self.check_commands((
            "git add -A",
            "git add --all",
            "git -C . add -fA",
            "git add -A -- tests/test_demo.py",
        ), {("deny", 2)})
        self.check_commands(("git add -- tests/test_demo.py",), {("allow", 0)})

    def test_add_all_forms_denied_for_writing_roles(self):
        roles = ("lead", "supervisor", "builder", "test_writer")
        self.check_commands((
            "git add -A",
            "git add -vA",
            "git add --al",
            "git add --no-ignore-removal",
            "/usr/bin/git add --all",
            "sh -c 'git add -A'",
            "git add tests/test_demo.py && git add -A",
        ), {("deny", 2)}, roles)
        self.check_commands((
            "git add docs/plan-A.md",
            "git add -v tests/test_demo.py",
            "grep -n 'git add -A' README.md",
        ), {("allow", 0)}, roles)

    def test_add_line_continuations(self):
        roles = ("lead", "supervisor", "builder", "test_writer")
        continuation = "\\\n"
        for quote in ("", '"'):
            prefix = f"git add {quote}{continuation}"
            self.check_commands(tuple(
                f"{prefix}{arg}{quote}" for arg in ("-A", "--all", ".")
            ), {("deny", 2)}, roles)
            self.check_commands((f"{prefix}tests/test_demo.py{quote}",), {("allow", 0)}, roles)

    def test_add_line_continuation_positions(self):
        roles = ("lead", "supervisor", "builder", "test_writer")
        self.check_commands((
            "git add --a\\\nll",
            "git add .\\\n/",
            "git add \\\n\\\n-A",
            "git add README.md \\\n-A",
            "git add \\\n:/",
            "cd tests && git add \\\n..",
            "cd tests && git add .\\\n.",
            "sh -c 'git add \\\n-A'",
        ), {("deny", 2)}, roles)
        self.check_commands((
            "git add \\\n  tests/test_demo.py \\\n  README.md",
            "git add tests/\\\ntest_demo.py",
            "cd tests && git add \\\ntest_demo.py",
        ), {("allow", 0)}, roles)

    def test_add_attached_read_write_redirection(self):
        roles = ("lead", "supervisor", "builder", "test_writer")
        self.check_commands((
            "git add .<>/dev/null",
            "git add --all<>/dev/null",
            "sh -c 'git add .<>/dev/null'",
            "cd tests && git add ..<>/dev/null",
            "git add . <>/dev/null",
        ), {("deny", 2)}, roles)
        self.check_commands(("git add tests/test_demo.py<>/dev/null",), {("allow", 0)}, roles)

    def test_add_attached_here_input(self):
        roles = ("lead", "supervisor", "builder", "test_writer")
        self.check_commands((
            "git add .<<<x",
            "git add --all<<<x",
            "cd tests && git add ..<<<x",
            "sh -c 'git add .<<<x'",
            "git add .<<ls\nls",
            "git add --all<<-ls\nls",
            "git add . <<<x",
        ), {("deny", 2)}, roles)
        self.check_commands((
            "git add tests/test_demo.py<<<x",
            "git add tests/test_demo.py<<ls\nls",
        ), {("allow", 0), ("uncovered", 3)}, roles)

    def test_add_attached_redirections(self):
        roles = ("lead", "supervisor", "builder", "test_writer")
        self.check_commands((
            "git add .>/dev/null",
            "git add .>>/dev/null",
            "git add .&>/dev/null",
            "git add .</dev/null",
            "git add .>&2",
            "git add --all>/dev/null",
            "git add tests/..>/dev/null",
            "git add .>/dev/null README.md",
            "cd tests && git add ..>/dev/null",
            "sh -c 'git add .>/dev/null'",
        ), {("deny", 2)}, roles)
        self.check_commands((
            "git add tests/test_demo.py>/dev/null",
            "git add README.md>/dev/null 2>&1",
            "cd tests && git add test_demo.py>/dev/null",
        ), {("allow", 0)}, roles)

    def test_add_dot_denied(self):
        self.check_commands((
            "git add .",
            "git add -- './'",
            "git add tests/test_demo.py .",
            "git -C . add -- .",
        ), {("deny", 2)})
        self.check_commands(("git add ./tests/test_demo.py",), {("allow", 0)})

    def test_add_whole_tree_paths_denied_for_writing_roles(self):
        roles = ("lead", "supervisor", "builder", "test_writer")
        self.check_commands((
            "git add .",
            "git add ./.",
            "git add tests/..",
            "git add :/",
            "git add '*'",
            f"git add {WT}",
            "sh -c 'git add .'",
        ), {("deny", 2)}, roles)
        self.check_commands((
            "git add .github",
            "git add .gitignore tests/test_demo.py",
            f"git add {WT}/tests/test_demo.py",
            "grep -n 'git add .' README.md",
        ), {("allow", 0)}, roles)

    def test_add_literal_dollar_filename_and_variable(self):
        roles = ("lead", "supervisor", "builder", "test_writer")
        self.check_commands(("git add -- '$FILES'",), {("allow", 0)}, roles)
        self.check_commands(("git add -- $FILES",), {("deny", 2)}, roles)

    def test_add_literal_dollar_in_other_quoting_forms(self):
        roles = ("lead", "supervisor", "builder", "test_writer")
        self.check_commands((
            "git add docs/\\$schema.md",
            'git add "docs/\\$schema.md"',
        ), {("allow", 0)}, roles)
        self.check_commands((
            "git add \"'$FILES'\"",
            "git add \\\\$FILES",
            "git add -- '$A'$B",
            "git add $'.'",
            'git add $"."',
        ), {("deny", 2)}, roles)

    def test_add_literal_backtick_and_tilde_filenames(self):
        roles = ("lead", "supervisor", "builder", "test_writer")
        self.check_commands((
            "git add 'docs/a`b.md'",
            "git add '~draft.md'",
        ), {("allow", 0)}, roles)
        self.check_commands((
            "git add `ls`",
            "git add ~",
        ), {("deny", 2)}, roles)

    def test_add_pathspec_from_file_denied(self):
        roles = ("lead", "supervisor", "builder", "test_writer")
        self.check_commands((
            "git add --pathspec-from-file=paths.txt",
            "git add --pathspec-from-file paths.txt",
            "git add --pathspec-from-file=-",
            "git add --pathspec-from=paths.txt",
        ), {("deny", 2)}, roles)

    def test_add_pathspec_from_file_wrapped_or_shortest_forms(self):
        roles = ("lead", "supervisor", "builder", "test_writer")
        self.check_commands((
            "git add --pathspec-fr=paths.txt",
            "git add --pathspec-fr paths.txt",
            "git add -v --pathspec-from-file=paths.txt",
            "git add '--pathspec-from-file=paths.txt'",
            "git add --pathspec-from-file=- < paths.txt",
            "sh -c 'git add --pathspec-from-file=paths.txt'",
        ), {("deny", 2)}, roles)
        self.check_commands((
            "git add -- --pathspec-from-file=paths.txt",
        ), {("allow", 0)}, roles)

    def test_add_indirect_paths_denied(self):
        roles = ("lead", "supervisor", "builder", "test_writer")
        self.check_commands((
            "git add ':!CLAUDE.md'",
            "git add ':(exclude)README.md'",
            "git add '?*'",
            "git add '[!.]*'",
            'git add "$PWD"',
        ), {("deny", 2)}, roles)
        self.check_commands((
            "git add -- CLAUDE.md README.md",
        ), {("allow", 0)}, roles)

    def test_add_worktree_after_relative_cd_denied(self):
        roles = ("lead", "supervisor", "builder", "test_writer")
        self.check_commands(("cd tests && git add ..",), {("deny", 2)}, roles)
        self.check_commands((
            "cd tests && git add test_demo.py",
        ), {("allow", 0)}, roles)

    def test_add_quoted_literal_braces_allowed(self):
        roles = ("lead", "supervisor", "builder", "test_writer")
        self.check_commands(("git add 'docs/guide{en}.md'",), {("allow", 0)}, roles)

    def test_add_literal_braces_in_other_quoting_forms(self):
        roles = ("lead", "supervisor", "builder", "test_writer")
        self.check_commands((
            'git add "docs/guide{en}.md"',
            "git add docs/guide\\{en\\}.md",
        ), {("allow", 0)}, roles)
        self.check_commands((
            'git add "docs/guide{en}.md" {.,README.md}',
            "git add {'.',README.md}",
            "git add ''{.,README.md}",
        ), {("deny", 2)}, roles)

    def test_add_shell_expanded_or_short_exclude_paths_denied(self):
        roles = ("lead", "supervisor", "builder", "test_writer")
        self.check_commands((
            "git add ':^CLAUDE.md'",
            "git add $PWD",
            'git add "${PWD}"',
            "git add ~+",
            "git add {.,README.md}",
        ), {("deny", 2)}, roles)
        self.check_commands((
            "git add 'docs/plan a.md' README.md",
        ), {("allow", 0)}, roles)

    def test_add_parent_after_unchained_or_nested_cd_denied(self):
        roles = ("lead", "supervisor", "builder", "test_writer")
        self.check_commands((
            "cd tests; git add ..",
            "cd tests\ngit add ..",
            "cd tests/unit && git add ../..",
            "cd tests && cd unit && git add ../..",
            "sh -c 'cd tests && git add ..'",
        ), {("deny", 2)}, roles)
        self.check_commands((
            "cd tests && git add ../docs/a.md",
        ), {("allow", 0)}, roles)
