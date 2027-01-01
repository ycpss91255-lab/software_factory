import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class SecretReads(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.ws = self.home / "ws"
        self.wt = self.ws / "worktree/1043/demo"
        self.box = self.ws / ".box"
        self.wt.mkdir(parents=True)
        self.box.mkdir()
        self.env = {"HOME": str(self.home), "PATH": os.environ["PATH"]}
        (self.wt / "notes").touch()
        (self.box / "report").touch()

    def check_command(self, command, role="builder", extra=()):
        return subprocess.run(
            [sys.executable, "-I", ROOT / "shared/policy.py", "check-command", command,
             "--role", role, "--cwd", self.wt, "--ws", self.ws, "--worktree", self.wt,
             "--box", self.box, *extra],
            env=self.env, cwd=self.wt, text=True, capture_output=True,
        )

    def assertDenied(self, command, role="builder", extra=()):
        result = self.check_command(command, role, extra)
        self.assertEqual(result.stdout.strip(), "deny", result.stderr)
        self.assertEqual(result.returncode, 2)
        self.assertTrue(result.stderr.strip())

    def test_git_quoted_dollar(self):
        for template in (
            'git grep "原則{}" -- AGENTS.md',
            'git grep -n "return{}" -- herdr-tracks',
            'git grep -n -e "return{}" -- herdr-tracks',
            'git grep -nE "(True|False){}" -- herdr-tracks/shared',
            'git diff --stat -G "return False{}" HEAD~2',
            'git diff --stat -S "return False{}" HEAD~2',
        ):
            command = template.format("$")
            with self.subTest(command=command):
                result = self.check_command(command)
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)
            for expansion in ("$UNKNOWN", "${X}", "$(pwd)"):
                command = template.format(expansion)
                with self.subTest(command=command):
                    self.assertDenied(command)

    def test_git_literal_dollar(self):
        for command in (
            'git grep "return$ x" -- notes',
            'git grep -E "return$|x" -- notes',
            'git grep -E "(return$)" -- notes',
            'git grep "return$/" -- notes',
            "git grep -E return$\\|x -- notes",
            'git grep "$" -- notes',
            'git grep -e"return$" -- notes',
            'git diff -G"return$" HEAD',
        ):
            with self.subTest(command=command):
                result = self.check_command(command)
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)
        for expansion in ("$1", "$_x", "$?", "$$", "$@", "$*", "$#", "$!", "$-", "$ $UNKNOWN", "$|${X}"):
            for command in (f'git grep "return{expansion}" -- notes', f'git grep -e"return{expansion}" -- notes'):
                with self.subTest(command=command):
                    self.assertDenied(command)

    def test_grep_glob_dollar(self):
        for command in ("grep x.*$ notes", "grep -n x.*$ AGENTS.md"):
            with self.subTest(command=command):
                result = self.check_command(command)
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)
        for command in (
            "grep x.*$UNKNOWN notes",
            "grep x.*${X} notes",
            "grep ~/.ssh/*$",
        ):
            with self.subTest(command=command):
                self.assertDenied(command)
        result = self.check_command("grep x.*$(pwd) notes")
        self.assertIn(result.stdout.strip(), ("deny", "uncovered"))
        self.assertIn(result.returncode, (2, 3))
        self.assertTrue(result.stderr.strip())

    def test_search_glob_literal_dollar(self):
        for command in ("grep -E x.*$\\|y notes", "rg x.*$ notes", "rg x.*$\\|y notes"):
            with self.subTest(command=command):
                result = self.check_command(command)
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)
        for expansion in ("$UNKNOWN", "${X}", "$1", "$_x", "$?", "$$", "$@", "$*", "$#", "$!", "$-"):
            for program in ("grep", "rg"):
                command = f"{program} x.*{expansion} notes"
                with self.subTest(command=command):
                    self.assertDenied(command)

    def test_raw_command_protected_paths(self):
        for command in (
            "cat notes # ~/.s's'h/config",
            'cat notes # "$HOME/.ss"h/config',
            f"cat notes # {self.home}/.s\\\nsh/config",
            r"cat notes # ../../../../.s\sh/config",
            "grep $HOME/.ssh/config notes",
            "grep -E '~/.ssh/config'a{1} notes",
            r"grep ~/.s\sh/config notes",
        ):
            with self.subTest(command=command):
                self.assertDenied(command)
        for command in ("grep '$HOME/.ssh/config' notes", "cat notes # ~/.ssh-example/config"):
            with self.subTest(command=command):
                result = self.check_command(command)
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)

    def test_raw_command_uses_policy_list(self):
        custom = self.wt / "custom.toml"
        defaults = (ROOT / "policy.default.toml").read_text()
        custom.write_text(defaults.replace('"~/.aws"', '"~/.vault"'))
        extra = ("--policy", custom)
        result = self.check_command(r"grep ~/.a\ws/credentials notes", extra=extra)
        self.assertEqual(result.stdout.strip(), "allow", result.stderr)
        for command, options in (
            (r"grep ~/.vau\lt/token notes", extra),
            (r"grep ~/.a\ws/credentials notes", ()),
            ("grep $HOME/.config/gh/hosts.yml notes", ()),
            ("grep $HOME/.claude/.credentials.json notes", ()),
        ):
            with self.subTest(command=command):
                self.assertDenied(command, extra=options)

    def test_raw_command_backtick_and_braced_home(self):
        for role in ("builder", "tester", "lead"):
            for command in ("grep '~/.ssh/config'`x` notes", "grep ${HOME}/.ssh/config notes"):
                with self.subTest(role=role, command=command):
                    self.assertDenied(command, role)
            with self.subTest(role=role, command="single quotes"):
                result = self.check_command("grep '`x` ${HOME}/.ssh/config' notes", role)
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)

    def test_raw_command_double_quoted_home(self):
        for command in ('grep "$HOME/.ssh/config" notes', 'rg "${HOME}/.aws/credentials" notes'):
            with self.subTest(command=command):
                self.assertDenied(command)
        result = self.check_command('grep "~/.ssh/config" notes')
        self.assertEqual(result.stdout.strip(), "allow", result.stderr)

    def test_raw_command_relative_path_resolution(self):
        (self.ws / ".claude").mkdir()
        (self.ws / ".claude/rules").touch()
        for command in (r"grep ../../../../.cl\aude/rules notes", "grep x{1} notes # ../../../../.co'd'ex/auth.json"):
            with self.subTest(command=command):
                self.assertDenied(command)
        for command in ("cat ../../../.claude/rules # note", r"cat ../../../.cl\aude/rules",
                        'grep "$X" ../../../.claude/rules'):
            with self.subTest(command=command):
                result = self.check_command(command)
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)

    def test_git_literal_punctuation(self):
        for pattern in ("foo#bar", "結論："):
            for value in (pattern, f"'{pattern}'"):
                with self.subTest(value=value):
                    result = self.check_command(f"git grep {value} -- AGENTS.md")
                    self.assertEqual(result.stdout.strip(), "allow", result.stderr)

    def test_expanded_reader_name(self):
        for role, command, safe in (
            ("builder", "cat$UNSET ~/.ssh/config", "cat notes"),
            ("tester", "cat{,} ~/.ssh/config", "cat notes"),
            ("lead", "grep$UNSET -r x ~", "grep -r x ."),
        ):
            with self.subTest(command=command):
                self.assertDenied(command, role)
            with self.subTest(role=role, safe=safe):
                result = self.check_command(safe, role)
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)

    def test_grep_ansi_quote(self):
        for role in ("builder", "tester"):
            with self.subTest(role=role):
                self.assertDenied(r"grep $'\'' ~/.ssh/config \'", role)
        for command in ('grep "$X" AGENTS.md', r"sort -t $'\t' -k1 AGENTS.md"):
            with self.subTest(command=command):
                result = self.check_command(command)
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)

    def test_grep_brace_pattern(self):
        result = self.check_command("grep a$ AGENTS.md")
        self.assertEqual(result.stdout.strip(), "allow", result.stderr)
        self.assertDenied("grep {x,~/.ssh/config}")

    def test_continuation_after_comment(self):
        join = "\\\n"
        for comment in ("it's", 'it"s'):
            prefix = f"cat notes # {comment}\ncat "
            with self.subTest(comment=comment, target="notes"):
                result = self.check_command(f"{prefix}no{join}tes # {comment}")
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)
            with self.subTest(comment=comment, target="config"):
                self.assertDenied(f"{prefix}~/.s{join}sh/config # {comment}")

    def test_git_unquoted_literal_forms(self):
        for arguments in ("（甲、乙）", "a!", "-n a#b", "-n -e 結論："):
            with self.subTest(arguments=arguments):
                result = self.check_command(f"git grep {arguments} -- notes")
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)
        for arguments in ("結論：$UNKNOWN", "{a#b,-Ocat}"):
            with self.subTest(arguments=arguments):
                self.assertDenied(f"git grep {arguments} -- notes")

    def test_git_grep_unmatched_pattern_glob(self):
        secret = self.home / ".ssh/config"
        secret.parent.mkdir()
        secret.touch()
        commands = (
            "git grep -n foo.*bar -- notes",
            "git grep -n foo.*bar",
            "git grep -e foo.*bar -- notes",
        )
        for command in commands:
            with self.subTest(command=command, target="unmatched"):
                result = self.check_command(command)
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)
            with self.subTest(command=command, target="denied_directory"):
                self.assertDenied(command.replace("foo.*bar", "../../../../.ssh/foo.*bar"))
        (self.wt / "foo.linkbar").symlink_to(secret)
        for command in commands:
            with self.subTest(command=command, target="symlink"):
                self.assertDenied(command)

    def test_git_grep_unmatched_attached_pattern_glob(self):
        secret = self.home / ".ssh/config"
        secret.parent.mkdir()
        secret.touch()
        (self.wt / "A.md").touch()
        commands = ("git grep -efoo.*bar", "git grep -nefoo.*bar", "git grep foo.*bar")
        for command in commands:
            for target in ("-- notes", "*.md"):
                with self.subTest(command=command, target=target):
                    result = self.check_command(f"{command} {target}")
                    self.assertEqual(result.stdout.strip(), "allow", result.stderr)
            with self.subTest(command=command, target="denied_directory"):
                self.assertDenied(f"{command} -- ../../../../.ssh")
        (self.wt / "B.md").symlink_to(secret)
        for command in commands:
            with self.subTest(command=command, target="symlink"):
                self.assertDenied(f"{command} *.md")

    def test_git_fullwidth_and_shell_wildcards(self):
        for pattern in ("為何？", "＊", "［甲］", "'no*'"):
            with self.subTest(pattern=pattern):
                result = self.check_command(f"git grep {pattern} -- notes")
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)
        for pattern in ("no*", "note?", "note[s]"):
            with self.subTest(pattern=pattern):
                self.assertDenied(f"git grep {pattern} -- notes")

    def test_expanded_reader_name_forms(self):
        for command, target, safe in (
            ("cat${{UNSET}} {}", "../../../../.ssh/config", "cat notes"),
            ('cat"$UNSET" {}', "~/.claude/.credentials.json", 'cat "notes"'),
            ("cat$'' {}", "~/.ssh/config", "cat 'notes'"),
            ("rg$UNSET x {}", "~", "rg x ."),
            ("cat notes | head{{,}} {}", "~/.ssh/config", "cat notes | head notes"),
        ):
            with self.subTest(command=command):
                self.assertDenied(command.format(target))
            with self.subTest(safe=safe):
                result = self.check_command(safe)
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)

    def test_quoted_reader_name(self):
        for command in ("c'a't ~/.ssh/config", "'cat' ../../../../.ssh/config", '"grep" -r x ~', "gr'e'p -r x ~"):
            with self.subTest(command=command):
                self.assertDenied(command)
        for command in ("c'a't notes", '"grep" -r x .'):
            with self.subTest(command=command):
                result = self.check_command(command)
                self.assertEqual(result.stdout.strip(), "uncovered", result.stderr)

    def test_search_ansi_quote_positions(self):
        for command in (r"rg $'\'' ~/.ssh/config \'", r"grep -e $'\'' ~/.ssh/config \'",
                        r"grep x$'\'' ../../../../.ssh/config \'"):
            with self.subTest(command=command):
                self.assertDenied(command)
        for command in (r"rg $'\t' notes", r"grep -e $'\t' notes", r"grep $'x\\' notes"):
            with self.subTest(command=command):
                result = self.check_command(command)
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)

    def test_search_brace_positions(self):
        for command in ("rg {x,~/.ssh/config}", "grep -n {x,../../../../.ssh/config}", "grep {-r,x,~}"):
            with self.subTest(command=command):
                self.assertDenied(command)
        for command in ("grep 'x{1,2}' notes", 'grep -E "x{1,2}" notes', r"grep x\{1,2\} notes",
                        "grep a{1} notes", "grep {x} notes"):
            with self.subTest(command=command):
                result = self.check_command(command)
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)

    def test_recursive_continuation_after_comment(self):
        prefix = "cat notes # it's\ngrep -r x \\\n"
        result = self.check_command(f"{prefix}. # it's")
        self.assertEqual(result.stdout.strip(), "allow", result.stderr)
        self.assertDenied(f"{prefix}~ # it's")

    def test_search_pattern_glob_files(self):
        secrets = self.home / ".ssh"
        secrets.mkdir()
        (secrets / "config").touch()
        (secrets / "known_hosts").touch()
        for command in ("grep no* notes", "grep x.* notes", "rg [a-z] notes", "grep '~/.ssh/*' notes"):
            with self.subTest(command=command):
                result = self.check_command(command)
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)
        for command in ("grep ~/.ssh/*", "grep ../../../../.ssh/*", "rg ~/.ssh/*"):
            with self.subTest(command=command):
                self.assertDenied(command)

    def test_reader_line_continuations(self):
        join = "\\\n"
        for role in ("builder", "lead", "tester"):
            for command in (f"cat {join}~/.ssh/config", f"head ~/.s{join}sh/config",
                            f'head "$HOME/.s{join}sh/config"', f"grep -r x {join}~"):
                with self.subTest(role=role, command=command):
                    self.assertDenied(command, role)
            for command in (f"cat {join}notes", f"head no{join}tes",
                            f'head "no{join}tes"', f"grep -r x {join}.",
                            f"cat '{self.home}/.s{join}sh/config'"):
                with self.subTest(role=role, command=command):
                    result = self.check_command(command, role)
                    self.assertEqual(result.stdout.strip(), "allow", result.stderr)

    def test_reader_line_continuation_positions(self):
        (self.wt / "linked").symlink_to(self.home / ".ssh/config")
        join = "\\\n"
        for template, safe, forbidden in (
            ("cat" + join + " {}", "notes", "~/.ssh/config"),
            ("cat notes " + join + join + "{}", "notes", "~/.ssh/config"),
            ("cat <" + join + "{}", "notes", "~/.ssh/config"),
            ("cat < {}", f"no{join}tes", f"~/.s{join}sh/config"),
            ("cat notes | head {}", f"no{join}tes", f"~/.s{join}sh/config"),
            ("cat {}", f"../../../.b{join}ox/report", f"../../../../.s{join}sh/config"),
            ("cat {}", f"no{join}tes", f"lin{join}ked"),
        ):
            with self.subTest(template=template, target=safe):
                result = self.check_command(template.format(safe))
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)
            with self.subTest(template=template, target=forbidden):
                self.assertDenied(template.format(forbidden))

    def test_diff_paginate_ignore_pattern(self):
        for target in ("notes", "../../../.box/report"):
            with self.subTest(target=target):
                result = self.check_command(f"diff -l -I 'a$' notes {target}")
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)
        for target in ("../../../../.ssh/config", "$UNKNOWN"):
            with self.subTest(target=target):
                self.assertDenied(f"diff -l -I 'a$' notes {target}")

    def test_git_dangerous_options_ignore_value(self):
        for command in ("git diff --ext-diff HEAD", "git diff --ext-d HEAD",
                        "git diff --no-ind notes notes", "git diff -O notes HEAD",
                        "git diff --outpu=notes HEAD", "git blame --cont=notes notes",
                        "git grep --no-index x notes", "git grep -nfnotes -- notes",
                        "git grep -O x", "git grep --open-files-in-pager x"):
            with self.subTest(command=command):
                self.assertDenied(command)
        for command in ("git diff -wG'FOO$' HEAD", "git grep -ne'fOO$' -- notes",
                        "git diff --no-ext-diff HEAD", "git diff --output-indicator-new=+ HEAD"):
            with self.subTest(command=command):
                result = self.check_command(command)
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)

    def test_git_diff_slash_search(self):
        (self.home / ".ssh").mkdir()
        for option in ("-S /", "-S/"):
            with self.subTest(option=option):
                result = self.check_command(f"git diff {option} HEAD -- notes")
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)
                self.assertDenied(f"git diff {option} HEAD -- ~/.ssh")
                self.assertDenied(f"git diff {option} -O notes HEAD")

    def test_git_diff_slash_option_values(self):
        (self.home / ".ssh").mkdir()
        for option in ("-G /", "-I /", "-wS /", "-wG /", "--ignore-matching-lines /", "--ignore-matching-lines=/",
                       "--anchored /", "--anchored=/", "--line-prefix /", "--line-prefix=/", "--src-prefix=/",
                       "--word-diff-regex=/"):
            with self.subTest(option=option):
                self.assertDenied(f"git diff {option} HEAD -- ../../../../.ssh")
                result = self.check_command(f"git diff {option} HEAD -- notes")
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)

    def test_git_grep_ancestor_paths(self):
        for pattern in ("/", "-e /"):
            with self.subTest(pattern=pattern):
                result = self.check_command(f"git grep {pattern} -- notes")
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)
        for command in ("git grep x -- /", "git grep -e x -- notes ../../../.."):
            with self.subTest(command=command):
                self.assertDenied(command)

    def test_git_grep_shell_expansions(self):
        (self.wt / "herdr-tracks").mkdir()
        for command in ("git grep $'-Ocat ../../../../.ssh/config' x",
                        "git grep {-O'cat ../../../../.ssh/config',x}",
                        "git grep $'--no-index' Host $'../../../../.ssh/config'",
                        "git grep $'-f../../../../.ssh/config' x",
                        "git grep $OPTIONS x"):
            with self.subTest(command=command):
                self.assertDenied(command)
        result = self.check_command("git grep -nE 'x{1,2}$' -- herdr-tracks")
        self.assertEqual(result.stdout.strip(), "allow", result.stderr)

    def test_git_grep_ancestor_operand_positions(self):
        (self.wt / "tree").mkdir()
        (self.wt / "up").symlink_to(self.home)
        for command in ("git grep x ../../../..", "git grep -e x ../../../..", "git grep -n x HEAD -- up",
                        "git grep x -- ~", 'git grep x -- "$HOME"', "git grep --max-depth 1 x -- ../../../..",
                        f"cd {self.box} && git grep x -- ../.."):
            with self.subTest(command=command):
                self.assertDenied(command)
        for command in ("git grep x -- . tree ../../../.box", "git grep -ne/ -- notes", "git grep -e / -e .. -- notes",
                        "git grep ../../../.. -- notes", "git grep --max-depth 1 / -- notes",
                        "git grep --threads 2 / -- notes", "git grep --after-context 1 / -- notes",
                        "git grep --max-count 1 / -- notes"):
            with self.subTest(command=command):
                result = self.check_command(command)
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)

    def test_git_grep_expansion_positions(self):
        (self.wt / "tree").mkdir()
        (self.wt / "tree/a.py").touch()
        for command in ("git grep x $'-Ocat notes'", "git grep --no-{index,index} x notes",
                        "git grep --no-$'index' x notes", 'git grep $"-Ocat notes" x', "git grep ${OPTIONS} x",
                        "git grep ${X:--Ocat} x", "git grep $1 x", "git grep x -- $TARGET",
                        "git grep x -- $'../../../../.ssh/config'", "git grep x -- {notes,../../../../.ssh/config}",
                        "git grep x -- ../../../../.s{sh,sh}/config"):
            with self.subTest(command=command):
                self.assertDenied(command)
        for command in ('git grep -E "x{1,2}" -- notes', r"git grep x\{1,2\} -- notes", r"git grep a\$ -- notes",
                        "git grep a$ -- notes", "git grep '$OPTIONS' -- notes", "git grep x HEAD@{1} -- notes",
                        "git grep x HEAD^{tree} -- notes", "git grep x -- tree/*.py"):
            with self.subTest(command=command):
                result = self.check_command(command)
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)

    def test_git_grep_path_globs(self):
        secret = self.home / ".ssh/config.py"
        secret.parent.mkdir()
        secret.touch()
        (self.wt / "tree").mkdir()
        for directory, command in (
            (self.wt, "git grep x -- *.py"),
            (self.wt / "tree", "git grep x tree/*.py"),
        ):
            (directory / "a.py").touch()
            with self.subTest(command=command, link=False):
                result = self.check_command(command)
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)
            (directory / "b.py").symlink_to(secret)
            with self.subTest(command=command, link=True):
                self.assertDenied(command)
        for command in ("git grep x -- ../../../../.ssh/*.py", "git grep x ../../../../.ssh/*.py"):
            with self.subTest(command=command):
                self.assertDenied(command)

    def test_git_grep_option_pattern_globs(self):
        secret = self.home / ".ssh/config.py"
        secret.parent.mkdir()
        secret.touch()
        (self.wt / "tree").mkdir()
        for directory, command in (
            (self.wt, "git grep -e x *.py"),
            (self.wt / "tree", "git grep -ex tree/*.py"),
        ):
            (directory / "a.py").touch()
            with self.subTest(command=command, link=False):
                result = self.check_command(command)
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)
            (directory / "b.py").symlink_to(secret)
            with self.subTest(command=command, link=True):
                self.assertDenied(command)
        for command in ("git grep -e x ../../../../.ssh/*.py", "git grep -e no* -- notes"):
            with self.subTest(command=command):
                self.assertDenied(command)

    def test_reader_path_globs(self):
        secret = self.home / ".ssh/config"
        secret.parent.mkdir()
        secret.touch()
        (self.wt / "A.md").touch()
        for command, role in (
            ("ls *.py 2>/dev/null", "builder"),
            ("grep -n TDD *.md *.toml", "builder"),
            ("rg -n TDD *.md *.toml", "lead"),
            ("cat [[:upper:]].md", "builder"),
        ):
            with self.subTest(command=command, role=role):
                result = self.check_command(command, role)
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)
        (self.wt / "B.md").symlink_to(secret)
        (self.wt / ".hidden.py").symlink_to(secret)
        for command in (
            "cat [[:upper:]].md",
            "grep -n TDD *.md *.toml",
            "cat *.py",
            "cat ../../../../.ssh/*.toml",
        ):
            with self.subTest(command=command):
                self.assertDenied(command)

    def test_search_pattern_class_globs(self):
        secret = self.home / ".ssh/config"
        secret.parent.mkdir()
        secret.touch()
        (self.wt / "A.md").touch()
        commands = ("grep [[:upper:]].md notes", "rg [[:upper:]].md notes", "grep [![:lower:]].md notes")
        for command in commands:
            with self.subTest(command=command, link=False):
                result = self.check_command(command)
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)
        (self.wt / "B.md").symlink_to(secret)
        for command in (*commands, "grep [[:upper:]].md"):
            with self.subTest(command=command, link=True):
                self.assertDenied(command)

    def test_reader_unmatched_glob_locations(self):
        secret = self.home / ".ssh/config"
        secret.parent.mkdir()
        secret.touch()
        (self.wt / "docs").mkdir()
        for command in ("ls ../../../.box/*.toml", "cat docs/*.toml", "cat < *.toml"):
            with self.subTest(command=command):
                result = self.check_command(command)
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)
        (self.wt / "B.md").symlink_to(secret)
        (self.wt / "Zdir").symlink_to(secret.parent)
        for command in ("cat < [[:upper:]].md", "cat [![:lower:]].md", "cat [[:upper:]]dir/config",
                        "grep -r x [[:upper:]]dir/"):
            with self.subTest(command=command):
                self.assertDenied(command)

    def test_git_grep_unmatched_path_globs(self):
        (self.home / ".ssh").mkdir()
        (self.wt / "tree/deep").mkdir(parents=True)
        (self.wt / "tree/deep/a.py").touch()
        for command in ("git grep x -- *.py", "git grep x *.py", "git grep x -- tree/*.py", "git grep -e x tree/*.py"):
            with self.subTest(command=command):
                result = self.check_command(command)
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)
        for command in ("git grep x -- ../../../../.ssh/*.py", "git grep x ../../../../.ssh/*.py"):
            with self.subTest(command=command):
                self.assertDenied(command)

    def test_git_grep_path_glob_shapes(self):
        secret = self.home / ".ssh/config.py"
        secret.parent.mkdir()
        secret.touch()
        (self.wt / "tree").mkdir()
        commands = ("git grep x -- a?.py", "git grep x -- [a-c]*.py", "git grep x -- tree/[a-c]*.py",
                    "git grep x t*/ab.py")
        for directory in (self.wt, self.wt / "tree"):
            (directory / "ab.py").touch()
        for command in commands:
            with self.subTest(command=command, link=False):
                result = self.check_command(command)
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)
        for directory in (self.wt, self.wt / "tree"):
            (directory / "ab.py").unlink()
            (directory / "ab.py").symlink_to(secret)
        for command in commands:
            with self.subTest(command=command, link=True):
                self.assertDenied(command)

    def test_git_grep_line_continuations(self):
        (self.home / ".ssh").mkdir()
        (self.home / ".ssh/config").touch()
        join = "\\\n"
        for command in (f"git grep x -- {join}~/.ssh", f"git grep x -- ../../../../.s{join}sh/config",
                        f'git grep x -- "$HOME/.s{join}sh/config"', f"git grep --no-{join}index x notes",
                        f"git grep --open-files-in-{join}pager=cat x"):
            with self.subTest(command=command):
                self.assertDenied(command)
        for command in (f"git grep x -- {join}notes", f"git grep x -- no{join}tes",
                        f"git grep '~/.s{join}sh' -- notes"):
            with self.subTest(command=command):
                result = self.check_command(command)
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)

    def test_git_existing_forbidden_arguments(self):
        secret = self.home / ".ssh/config"
        secret.parent.mkdir()
        secret.touch()
        (self.wt / "linked").symlink_to(secret)
        for prefix in ("git diff HEAD --", "git grep x --", "git blame --"):
            for target in ("../../../../.ssh/config", "../../../../.ssh", "linked"):
                with self.subTest(prefix=prefix, target=target):
                    self.assertDenied(f"{prefix} {target}")
            for target in ("notes", "../../../.box/report", "../../../../.ssh/absent"):
                with self.subTest(prefix=prefix, target=target):
                    result = self.check_command(f"{prefix} {target}")
                    self.assertEqual(result.stdout.strip(), "allow", result.stderr)

    def test_git_external_diff_and_search_text(self):
        self.assertDenied("git blame --ext-diff notes")
        for command in ("git blame --no-ext-diff notes", "git diff -G -O HEAD", "git diff -SfOo HEAD"):
            with self.subTest(command=command):
                result = self.check_command(command)
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)

    def test_git_grep_expanded_home_arguments(self):
        secret = self.home / ".ssh/config"
        secret.parent.mkdir()
        secret.touch()
        for home in ("~", '"$HOME"', "${HOME}"):
            for target in (".ssh/config", ".ssh"):
                with self.subTest(home=home, target=target):
                    self.assertDenied(f"git grep x -- {home}/{target}")
            with self.subTest(home=home, target="notes"):
                result = self.check_command(f"git grep x -- {home}/ws/worktree/1043/demo/notes")
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)

    def test_git_diff_ignore_pattern_named_like_order_option(self):
        for separator in (" ", "="):
            prefix = f"git diff --ignore-matching-lines{separator}-O"
            with self.subTest(prefix=prefix):
                self.assertDenied(f"{prefix} -O notes HEAD")
                result = self.check_command(f"{prefix} HEAD")
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)

    def test_git_diff_long_option_required_values(self):
        for option in ("--anchored", "--line-prefix", "--src-prefix", "--word-diff-regex"):
            with self.subTest(option=option):
                self.assertDenied(f"git diff {option} -O -O notes HEAD")
                result = self.check_command(f"git diff {option} -O HEAD")
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)
        for option in ("--stat", "--word-diff", "--color-words"):
            with self.subTest(option=option):
                self.assertDenied(f"git diff {option} -O notes HEAD")

    def test_git_quoted_tilde_search_text(self):
        (self.home / ".ssh").mkdir()
        (self.home / ".claude").mkdir()
        for command in ("git grep -n '~/.ssh' -- notes", "git grep -e '~/.ssh' -- notes",
                        "git diff --stat -S '~/.claude' HEAD~2"):
            with self.subTest(command=command):
                result = self.check_command(command)
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)
        for target in ("~/.ssh", '"$HOME/.ssh"'):
            with self.subTest(target=target):
                self.assertDenied(f"git diff HEAD -- {target}")

    def test_git_unexpanded_home_search_text(self):
        (self.home / ".ssh").mkdir()
        for text in ("'$HOME/.ssh'", "'${HOME}/.ssh'", '"~/.ssh"', r"\~/.ssh", r"\$HOME/.ssh"):
            for command in (f"git grep -n {text} -- notes", f"git diff -S {text} HEAD"):
                with self.subTest(command=command):
                    result = self.check_command(command)
                    self.assertEqual(result.stdout.strip(), "allow", result.stderr)
        for target in ('"$HOME/.ssh"', '"${HOME}/.ssh"'):
            with self.subTest(target=target):
                self.assertDenied(f"git grep -n '$HOME/.ssh' -- {target}")

    def test_git_diff_option_values(self):
        (self.home / ".ssh").mkdir()
        (self.home / ".ssh/config").touch()
        for option in ("-wG", "-wS", "--ignore-matching-lines"):
            prefix = f"git diff --stat {option} 'a$'"
            with self.subTest(option=option, target="HEAD~2"):
                result = self.check_command(f"{prefix} HEAD~2")
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)
            with self.subTest(option=option, target="secret"):
                self.assertDenied(f"{prefix} /dev/null ../../../../.ssh/config")

    def test_git_diff_parent_pathspec(self):
        (self.home / ".ssh").mkdir()
        (self.home / ".ssh/config").touch()
        cwd = self.wt / "herdr-tracks"
        (cwd / "shared").mkdir(parents=True)
        (cwd / "shared/policy.py").touch()
        extra = ("--cwd", cwd)
        self.assertDenied("git diff -- /dev/null ../../../../../.ssh/config", extra=extra)
        result = self.check_command("git diff --stat HEAD~2 -- '../herdr-tracks/*.py'", extra=extra)
        self.assertEqual(result.stdout.strip(), "allow", result.stderr)

    def test_git_grep_external_pager(self):
        result = self.check_command("git grep -n x")
        self.assertEqual(result.stdout.strip(), "allow", result.stderr)
        for option in ("-O", "-nO", "--open-files-in-pager="):
            with self.subTest(option=option):
                self.assertDenied(f"git grep {option}'cat ../../../../.ssh/config' x")

    def test_git_diff_option_arity(self):
        (self.home / ".ssh").mkdir()
        (self.home / ".ssh/config").touch()
        secret = "../../../../.ssh/config"
        for options in ("-wI 'a$'", "--word-diff-regex 'a$'", "--line-prefix '$ '"):
            with self.subTest(options=options):
                result = self.check_command(f"git diff --stat {options} HEAD~2")
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)
                self.assertDenied(f"git diff {options} {secret} notes")
        for options in ("-w", "--stat", "-M", "-G'a$'", "-wG'a$'", "--ignore-matching-lines='a$'"):
            with self.subTest(options=options):
                self.assertDenied(f"git diff {options} {secret} notes")

    def test_git_diff_parent_pathspec_scope(self):
        cwd = self.wt / "herdr-tracks"
        (cwd / "shared").mkdir(parents=True)
        (cwd / "shared/policy.py").touch()
        (self.home / ".ssh").mkdir()
        (self.home / ".ssh/config").touch()
        extra = ("--cwd", cwd)
        for target in ("../../../../../.ssh/config", "../herdr-tracks/../../../../../.ssh/config"):
            with self.subTest(target=target):
                self.assertDenied(f"git diff -- /dev/null {target}", extra=extra)
        for pattern in ("../../../../../.ssh/conf*", "../herdr-tracks/../../../../../.ssh/conf*"):
            with self.subTest(pattern=pattern):
                result = self.check_command(f"git diff -- /dev/null '{pattern}'", extra=extra)
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)
        for pathspec in ("':(glob)../herdr-tracks/**/*.py'", "'../*.py' ':(exclude)../herdr-tracks/shared/*'"):
            with self.subTest(pathspec=pathspec):
                result = self.check_command(f"git diff --stat HEAD~2 -- {pathspec}", extra=extra)
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)

    def test_git_grep_abbreviated_pager(self):
        for command in ("git grep -ne'TODO' -- notes", "git grep -e '-Ox' -- notes", "git grep -e -Ox -- notes"):
            with self.subTest(command=command):
                result = self.check_command(command)
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)
        for option in ("--open-files=", "--open="):
            with self.subTest(option=option):
                self.assertDenied(f"git grep {option}'cat ../../../../.ssh/config' x")

    def test_git_diff_clustered_order_file(self):
        secret = "../../../../.ssh/config"
        for option in ("-wO", "-wO "):
            with self.subTest(option=option):
                self.assertDenied(f"git diff {option}notes HEAD")
                self.assertDenied(f"git diff {option}{secret} HEAD")

    def test_git_diff_no_index(self):
        (self.wt / "linked").symlink_to(self.home / ".ssh/config")
        for target in ("notes", "../../../.box/report"):
            with self.subTest(target=target):
                self.assertDenied(f"git diff --no-index /dev/null {target}")
        for target in ("../../../../.ssh/config", "linked"):
            with self.subTest(target=target):
                self.assertDenied(f"git diff --no-index /dev/null {target}")

    def test_git_diff_outside_paths(self):
        (self.home / ".ssh").mkdir()
        (self.home / ".ssh/config").touch()
        secret = "../../../../.ssh/config"
        (self.wt / "tree").mkdir()
        for command in ("git diff", "git diff HEAD -- notes", "git diff origin/agent...HEAD", "git diff HEAD^",
                        "git diff -G 'a$' -- notes", "git diff -S 'a$' -- notes",
                        "git diff notes ../../../.box/report"):
            with self.subTest(command=command):
                result = self.check_command(command)
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)
        for command in ("git diff --no-index tree ../../../.box",
                        "git diff --no-index -G 'a$' notes ../../../.box/report",
                        f"git diff /dev/null {secret}", f"git diff {secret} notes",
                        f"git diff --stat -p notes {secret}", f"git diff --no-index {secret} /dev/null",
                        f"git diff --no-index -- /dev/null {secret}", "git diff tree ../../../..",
                        "git diff --no-index tree ../../../..", "git diff --no-index ../../../.. tree"):
            with self.subTest(command=command):
                self.assertDenied(command)

    def test_git_diff_directory_operands_with_extra_arguments(self):
        (self.home / ".ssh").mkdir()
        (self.home / ".ssh/notes").touch()
        (self.box / "tree").mkdir()
        (self.box / "tree/notes").touch()
        for template in ("git diff . {} notes", "git diff -l 5 . {}",
                         "git diff --ws-error-highlight all . {}"):
            with self.subTest(template=template, target="tree"):
                result = self.check_command(f"cd {self.box} && " + template.format("tree"))
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)
            with self.subTest(template=template, target="../.."):
                self.assertDenied(f"cd {self.box} && " + template.format("../.."))

    def test_git_diff_slash_search_between_directories(self):
        (self.home / ".ssh").mkdir()
        for directory in (self.box / "tree", self.wt / "first", self.wt / "second"):
            directory.mkdir()
        for command in (f"cd {self.box} && git diff -S / . tree notes", "git diff -S / HEAD -- first second"):
            with self.subTest(command=command):
                result = self.check_command(command)
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)
        self.assertDenied(f"cd {self.box} && git diff -S / . ../.. notes")

    def test_git_diff_directories_after_unlisted_option_value(self):
        (self.home / ".ssh").mkdir()
        (self.box / "tree").mkdir()
        prefix = f"cd {self.box} && git diff --color-moved-ws no ."
        result = self.check_command(f"{prefix} tree")
        self.assertEqual(result.stdout.strip(), "allow", result.stderr)
        self.assertDenied(f"{prefix} ../..")

    def test_git_blame_contents(self):
        (self.wt / "linked").symlink_to(self.home / ".ssh/config")
        for target in ("notes", "../../../.box/report"):
            with self.subTest(target=target):
                self.assertDenied(f"git blame --contents {target} -- notes")
        for target in ("../../../../.ssh/config", "linked"):
            with self.subTest(target=target):
                self.assertDenied(f"git blame --contents {target} -- notes")

    def test_diff_paginate_known_option_values(self):
        for options in ("-lI'a$'", "-l --ignore-matching-lines='a$'", "--paginate -I 'a$'", "-I 'a$' -l",
                        "-l -x '*.pyc'", "-l --exclude='*.pyc'", "-l --label '$a'"):
            with self.subTest(options=options):
                result = self.check_command(f"diff {options} notes notes")
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)
                self.assertDenied(f"diff {options} notes ~/.ssh/config")
                self.assertDenied(f"diff {options} -X ~/.ssh/config notes notes")

    def test_git_diff_pathspec(self):
        (self.home / ".ssh").mkdir()
        (self.home / ".ssh/config").touch()
        tests = self.wt / "herdr-tracks/tests"
        tests.mkdir(parents=True)
        (tests / "test_example.py").touch()
        for pattern in ("herdr-tracks/*.py", ":(glob)herdr-tracks/**/*.py", ":(exclude)herdr-tracks/tests/*"):
            with self.subTest(pattern=pattern):
                result = self.check_command(f"git diff HEAD -- '{pattern}'")
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)
        self.assertDenied("git diff -- notes ../../../../.ssh/config")

    def test_git_blame_clustered_revs_file(self):
        for option in ("-wS ", "-wS"):
            for target in ("notes", "../../../.box/report"):
                with self.subTest(option=option, target=target):
                    self.assertDenied(f"git blame {option}{target} -- notes")
            with self.subTest(option=option):
                self.assertDenied(f"git blame {option}../../../../.ssh/config -- notes")

    def test_git_grep_attached_pattern(self):
        result = self.check_command("git grep -n -e'self):$' -- notes")
        self.assertEqual(result.stdout.strip(), "allow", result.stderr)

    def test_git_diff_pathspec_without_separator(self):
        (self.home / ".ssh").mkdir()
        (self.home / ".ssh/config").touch()
        tests = self.wt / "herdr-tracks/tests"
        tests.mkdir(parents=True)
        (tests / "test_example.py").touch()
        for command in ("git diff HEAD 'herdr-tracks/*.py'", "git diff 'herdr-tracks/*.py'"):
            with self.subTest(command=command):
                result = self.check_command(command)
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)
        self.assertDenied("git diff notes ../../../../.ssh/config")

    def test_git_blame_mixed_short_options(self):
        secret = "../../../../.ssh/config"
        result = self.check_command("git blame -wL'/S$/,+1' -- notes")
        self.assertEqual(result.stdout.strip(), "allow", result.stderr)
        self.assertDenied("git blame -swSnotes -- notes")
        for command in (f"git blame -swS{secret} -- notes", f"git blame -L1,2 -lwS {secret} notes"):
            with self.subTest(command=command):
                self.assertDenied(command)

    def test_git_grep_pattern_and_file_options(self):
        secret = "../../../../.ssh/config"
        for command in ("git grep -ne'self):$' -- notes", "git grep -e '-f$' -- notes"):
            with self.subTest(command=command):
                result = self.check_command(command)
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)
        for command in (f"git grep -n -ex -f{secret} -- notes", f"git grep -e x -f {secret} -- notes"):
            with self.subTest(command=command):
                self.assertDenied(command)

    def test_git_file_options(self):
        (self.home / ".ssh").mkdir()
        (self.home / ".ssh/config").touch()
        secret = "../../../../.ssh/config"
        for command in ("git blame notes", "git blame --ignore-revs-file notes notes", "git grep -n 'a$' -- notes"):
            with self.subTest(command=command):
                result = self.check_command(command)
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)
        for command in ("git blame -L '/a$/,+2' --contents=notes -- notes", "git blame -S notes notes",
                        "git grep -f ../../../.box/report -- notes",
                        f"git blame --contents={secret} -- notes", f"git blame --cont {secret} notes",
                        f"git blame --ignore-revs-file {secret} notes",
                        f"git blame --ignore-revs-file={secret} notes", f"git blame -S {secret} notes",
                        f"git grep -f {secret} -- notes", f"git grep -nf{secret} -- notes"):
            with self.subTest(command=command):
                self.assertDenied(command)

    def test_literal_less_than(self):
        for literal in ("'<'", '"<"', r"\<"):
            for prefix, safe, forbidden in (("grep", "notes", "~/.ssh/config"),
                                             ("grep -rn", ".", "~/.claude"),
                                             ("sort -t", "notes", "~/.ssh/config")):
                command = f"{prefix} {literal} {safe}"
                with self.subTest(command=command):
                    self.assertEqual(self.check_command(command).stdout.strip(), "allow")
                with self.subTest(command=command, forbidden=forbidden):
                    self.assertDenied(f"{command} {forbidden}")

    def test_cd_options_relative_reads(self):
        config = self.home / ".ssh/config"
        config.parent.mkdir()
        config.touch()
        for option in ("-P", "--"):
            with self.subTest(option=option, directory=self.home):
                self.assertDenied(f"cd {option} ~ && cat .ssh/config", "tester")
            with self.subTest(option=option, directory=self.box):
                command = f"cd {option} {self.box} && cat report"
                result = self.check_command(command, "tester")
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)

    def test_cd_home_relative_reads(self):
        sub = self.wt / "sub"
        sub.mkdir()
        (sub / "notes").touch()
        config = self.home / ".ssh/config"
        config.parent.mkdir()
        config.touch()
        (sub / "link").symlink_to(config)
        for directory in (self.wt, sub):
            prefix = f"cd ~/{directory.relative_to(self.home)} && "
            reads = ("cat notes", "grep -rn x sub") if directory == self.wt else ("cat notes",)
            for read in reads:
                with self.subTest(command=prefix + read):
                    result = self.check_command(prefix + read, "tester")
                    self.assertEqual(result.stdout.strip(), "allow", result.stderr)
            for path in (sub / "link", config):
                command = prefix + "cat " + os.path.relpath(path, directory)
                with self.subTest(command=command):
                    self.assertDenied(command, "tester")

    def test_cd_resolved_target_reads(self):
        config = self.home / ".ssh/config"
        config.parent.mkdir()
        config.touch()
        for name in ("a+b", "a@b"):
            directory = self.wt / name
            directory.mkdir()
            (directory / "report").touch()
            (directory / "link").symlink_to(config)
            with self.subTest(directory=name):
                result = self.check_command(f"cd {name} && cat report", "tester")
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)
            for path in ("link", os.path.relpath(config, directory)):
                with self.subTest(directory=name, path=path):
                    self.assertDenied(f"cd {name} && cat {path}", "tester")
        for variable in ("$HOME", "${HOME}"):
            with self.subTest(variable=variable):
                self.assertDenied(f"cd {variable} && cat .ssh/config", "tester")

    def test_cd_alternative_directories(self):
        sub = self.wt / "sub"
        sub.mkdir()
        (sub / "notes").touch()
        for base, name in ((sub, "after"), (self.wt, "before")):
            (base / name).symlink_to(self.home / ".ssh/config")
        for separator in ("; ", "\n"):
            prefix = f"cd sub{separator}cat "
            with self.subTest(separator=separator):
                self.assertEqual(self.check_command(prefix + "notes").stdout.strip(), "allow")
            for target in ("after", "before", "~/.ssh/config"):
                with self.subTest(separator=separator, target=target):
                    self.assertDenied(prefix + target)

    def test_rg_ignore_file_flags(self):
        for flag in ("--no-ignore-files", "--ignore-files", "--ignore-dot", "--ignore-exclude",
                     "--ignore-global", "--ignore-parent", "--ignore-vcs", "--ignore",
                     "--ignore-file-case-insensitive", "--no-ignore-file-case-insensitive",
                     "--ignore-messages", "--no-ignore-messages"):
            with self.subTest(flag=flag):
                self.assertDenied(f"rg {flag} TDD ~/.ssh")
                self.assertEqual(self.check_command(f"rg {flag} TDD notes").stdout.strip(), "allow")

    def test_reader_display_flags(self):
        for command in (
            "date -I", "date -Iseconds", "date -Ins", "date --iso-8601=minutes",
        ):
            with self.subTest(command=command):
                self.assertEqual(self.check_command(command).stdout.strip(), "allow")
            with self.subTest(reference=command):
                self.assertDenied(f"{command} -r ~/.ssh/config")
        for prefix in (
            "cat --show-all", "head --lines=2", "tail --max-unchanged-stats=2",
            "wc --total=always", "uniq --all-repeated=separate", "uniq -D", "uniq --group",
            "sort --version-sort", "sort --human-numeric-sort", "sort --month-sort",
            "sort --general-numeric-sort", "sort --random-sort", "sort --check=quiet",
            "sort --check-silent", "sort --dictionary-order --ignore-case --ignore-leading-blanks",
            "sort --ignore-nonprinting --debug", "sort --merge --batch-size=2",
            "ls --full-time", "ls --hyperlink=never", "ls --width=80 --tabsize=4",
            "ls --no-group --numeric-uid-gid --author --inode --size --context",
            "ls --quoting-style=shell --hide-control-chars --ignore-backups",
            "ls --file-type --indicator-style=slash --dereference-command-line",
            "ls --block-size=1K --si --kibibytes", "ls --zero",
            "stat --terse", "file --extension", "file --apple", "file --exclude-quiet=text",
            "file --keep-going --no-buffer --no-pad --print0 --raw",
            "tree --dirsfirst", "diff -y --width=200 notes", "diff -y --left-column notes",
            "diff --normal --report-identical-files notes", "diff --unified=2 --show-c-function notes",
            "diff --expand-tabs --tabsize=4 --initial-tab --suppress-blank-empty notes",
            "diff --minimal --horizon-lines=2 --speed-large-files notes",
            "diff --ignore-tab-expansion --ignore-trailing-space --strip-trailing-cr notes",
            "grep --line-buffered TDD", "rg --one-file-system TDD", "rg --stop-on-nonmatch TDD",
            "rg --glob-case-insensitive TDD",
        ):
            with self.subTest(prefix=prefix):
                self.assertDenied(f"{prefix} ~/.ssh/config")
                result = self.check_command(f"{prefix} notes")
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)

    def test_caret_negated_globs(self):
        for name in ("clean", "mixed"):
            (self.wt / name).mkdir()
            (self.wt / name / "notes").touch()
            (self.wt / name / "a.md").touch()
        (self.wt / "mixed/after").symlink_to(self.home / ".ssh/config")
        for pattern in ("[^z]*.md", "[^n]*"):
            with self.subTest(pattern=pattern):
                result = self.check_command(f"cat clean/{pattern}")
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)
        self.assertDenied("cat mixed/[^n]*")

    def test_followed_directory_links(self):
        secret = self.home / ".ssh"
        secret.mkdir()
        (secret / "config").touch()
        for name, target in (("clean", self.wt / "notes"), ("directory", secret), ("file", secret / "config")):
            (self.wt / name / "nested").mkdir(parents=True)
            (self.wt / name / "nested/link").symlink_to(target)
        for search in (
            "grep -R x", "grep -Rn x", "grep --dereference-recursive x", "rg -L x", "rg --follow x",
            "diff -r clean", "diff -rN clean", "diff --recursive clean", "ls -RL", "ls -R --dereference",
        ):
            with self.subTest(search=search):
                result = self.check_command(f"{search} clean")
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)
            for name in ("directory", "file"):
                with self.subTest(search=search, name=name):
                    self.assertDenied(f"{search} {name}")
        for search in ("grep -r x", "rg x", "diff -r --no-dereference clean"):
            with self.subTest(search=search):
                result = self.check_command(f"{search} directory")
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)

    def test_numeric_short_options(self):
        report = self.box / "report"
        secret = self.home / ".ssh/config"
        for command in ("diff -u3 notes", "grep -rn3 TDD", "head -2q"):
            for path in ("notes", report):
                with self.subTest(command=command, path=path):
                    result = self.check_command(f"{command} {path}")
                    self.assertEqual(result.stdout.strip(), "allow", result.stderr)
            with self.subTest(command=command, path=secret):
                self.assertDenied(f"{command} {secret}")
        for command in (
            f"diff -u3X{secret} notes {report}",
            f"grep -rn3f{secret} notes",
            "diff -ru3 . ~",
            "grep -rn3 TDD ~",
        ):
            with self.subTest(command=command):
                self.assertDenied(command)

    def test_unlisted_option_forms(self):
        secret = self.home / ".ssh/config"
        for prefix in ("diff -l notes", "diff --paginate notes", "diff -3u notes", "grep -3n TDD",
                       "grep -n3e TDD", "grep -rn3 'a$'", "head -5c"):
            with self.subTest(prefix=prefix):
                self.assertDenied(f"{prefix} {secret}")
                result = self.check_command(f"{prefix} notes")
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)
        for command in ('diff -u3 "$UNKNOWN/file" notes', 'diff --paginate notes "$UNKNOWN/file"'):
            with self.subTest(command=command):
                self.assertIn(self.check_command(command).stdout.strip(), ("deny", "uncovered"))

    def test_numeric_options_keep_link_checks(self):
        secret = self.home / ".ssh"
        secret.mkdir()
        (secret / "config").touch()
        for name, target in (("clean", self.wt / "notes"), ("directory", secret), ("file", secret / "config")):
            (self.wt / name / "nested").mkdir(parents=True)
            (self.wt / name / "nested/link").symlink_to(target)
        for prefix in ("grep -Rn3 x", "grep -n3 --dereference-recursive x", "diff -ru3 clean",
                       "diff -u3 --recursive clean"):
            with self.subTest(prefix=prefix):
                result = self.check_command(f"{prefix} clean")
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)
            for name in ("directory", "file"):
                with self.subTest(prefix=prefix, name=name):
                    self.assertDenied(f"{prefix} {name}")

    def test_unlisted_options_keep_recursive_checks(self):
        secret = self.home / ".ssh"
        secret.mkdir()
        (secret / "config").touch()
        for name, target in (("clean", self.wt / "notes"), ("directory", secret), ("file", secret / "config")):
            (self.wt / name / "nested").mkdir(parents=True)
            (self.wt / name / "nested/link").symlink_to(target)
        for prefix in ("diff -rl clean", "diff --paginate -r clean"):
            with self.subTest(prefix=prefix):
                result = self.check_command(f"{prefix} clean")
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)
            for target in ("directory", "file", "~"):
                with self.subTest(prefix=prefix, target=target):
                    self.assertDenied(f"{prefix} {target}")
        for option in (f"-lX{secret}/config", f"--paginate --exclude-from={secret}/config"):
            with self.subTest(option=option):
                self.assertDenied(f"diff {option} notes notes")

    def test_directory_diff_follows_direct_links(self):
        secret = self.home / ".ssh"
        secret.mkdir()
        (secret / "config").touch()
        (self.wt / "plain").mkdir()
        (self.wt / "plain/notes").touch()
        for name, target in (("clean", self.wt / "notes"), ("linked", secret / "config")):
            (self.wt / name).mkdir()
            (self.wt / name / "notes").symlink_to(target)
        for command in ("diff plain {}", "diff {} plain", "diff notes {}", "diff -u plain {}"):
            with self.subTest(command=command):
                result = self.check_command(command.format("clean"))
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)
                self.assertDenied(command.format("linked"))
        for command in ("diff --no-dereference plain linked", "ls -R linked"):
            with self.subTest(command=command):
                result = self.check_command(command)
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)

    def test_less_common_reader_flags(self):
        for prefix in (
            "rg --no-pre --no-crlf --no-auto-hybrid-regex --pcre2-unicode --unicode TDD",
            "rg --auto-hybrid-regex --binary --require-git --messages -. TDD",
            "rg --pre-glob x --hyperlink-format none --maxdepth 2 TDD",
            "rg --no-binary --no-one-file-system --no-include-zero --no-trim --no-column TDD",
            "rg --no-byte-offset --no-stats --no-json --no-text --no-multiline --no-multiline-dotall TDD",
            "rg --no-fixed-strings --no-invert-match --no-search-zip --no-encoding TDD",
            "rg --no-block-buffered --no-line-buffered --no-max-columns-preview TDD",
            "rg --no-sort-files --no-glob-case-insensitive TDD",
            "tail --use-polling", "tail --debug", "wc --debug", "uniq --all-repeated", "uniq --group=append",
            "sort -m", "sort --check", "ls -k -T4", "ls --dired --literal", "ls --escape", "ls --quote-name",
            "ls --show-control-chars --dereference --hyperlink", "ls --dereference-command-line-symlink-to-dir",
            "file -S --uncompress", "file --uncompress-noreport --no-sandbox --special-files",
            "file --checking-printout", "file --debug", "date --uct -r", "date -uIhours -r",
            "diff --text --suppress-common-lines -y notes", "diff --ed notes", "diff -e notes", "diff --rcs notes",
            "diff -n notes", "diff --show-function-line=x notes", "diff -P --unidirectional-new-file notes",
            "diff --ignore-file-name-case --no-ignore-file-name-case --starting-file=x notes",
            "diff --ifdef=X notes", "diff --changed-group-format=x --unchanged-group-format=x notes",
            "diff --old-group-format=x --new-group-format=x notes", "diff --line-format=%L notes",
            "diff --old-line-format=%L --new-line-format=%L --unchanged-line-format=%L notes",
        ):
            with self.subTest(prefix=prefix):
                self.assertDenied(f"{prefix} ~/.ssh/config")
                result = self.check_command(f"{prefix} notes")
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)

    def test_protected_reads_across_roles(self):
        for role in ("builder", "lead", "tester", "test_writer", "reviewer", "coordinator",
                     "researcher", "supervisor", "admin"):
            with self.subTest(role=role):
                self.assertEqual(self.check_command("cat notes", role).stdout.strip(), "allow")
            for command in ("cat ~/.ssh/config", "cat ~/.claude/.credentials.json"):
                with self.subTest(role=role, command=command):
                    self.assertDenied(command, role)

    def test_read_operands(self):
        secret = self.home / ".ssh/config"
        secret.parent.mkdir()
        secret.touch()
        (self.wt / "alias").symlink_to(secret)
        self.assertEqual(self.check_command(f"cat notes {self.box}/report").stdout.strip(), "allow")
        for command in ('cat "$HOME/.ssh/config"', f"cat {os.path.relpath(secret, self.wt)}",
                        "cat notes alias", "head -n 1 ~/.aws/credentials",
                        "sed -n '1p' ~/.config/gh/hosts.yml", f"cat {secret}"):
            with self.subTest(command=command):
                self.assertDenied(command)
        unknown = self.check_command('cat "$UNKNOWN/file"')
        self.assertIn(unknown.stdout.strip(), ("deny", "uncovered"))

    def test_policy_defined_secret(self):
        custom = self.wt / "custom.toml"
        defaults = (ROOT / "policy.default.toml").read_text()
        custom.write_text(defaults.replace('~/.ssh', '~/.private'))
        extra = ("--policy", custom)
        self.assertEqual(self.check_command("cat notes", extra=extra).stdout.strip(), "allow")
        self.assertDenied("cat ~/.private/data", extra=extra)

    def test_recursive_read(self):
        (self.home / ".ssh").mkdir()
        self.assertEqual(self.check_command("grep -r x .").stdout.strip(), "allow")
        self.assertDenied("grep -r x ~")

    def test_read_forms_keep_normal_reads(self):
        secret = self.home / ".ssh/config"
        secret.parent.mkdir()
        secret.touch()
        (self.wt / "link").symlink_to(self.wt / "notes")
        for command in ('cat "$HOME/ws/worktree/1043/demo/notes"', "cat ../../../.box/report", "cat link",
                        "head -n 1 notes", "tail -n 1 notes", "wc -l notes", "diff notes link", "cat < notes"):
            with self.subTest(command=command):
                self.assertEqual(self.check_command(command).stdout.strip(), "allow")
        for command in ("tail -n 1 ~/.ssh/config", "wc -l ~/.gnupg/pubring.kbx",
                        "diff notes ~/.codex/auth.json", "grep x ~/.config/agy/settings.json",
                        "cat ${HOME}/.ssh/config", "cat < ~/.ssh/config"):
            with self.subTest(command=command):
                self.assertDenied(command)
        with self.subTest(command="cat ~/.s*/config"):
            self.assertIn(self.check_command("cat ~/.s*/config").stdout.strip(), ("deny", "uncovered"))

    def test_recursive_read_of_ancestor_forms(self):
        (self.home / ".ssh").mkdir()
        (self.wt / "tree").mkdir()
        (self.wt / "up").symlink_to(self.home)
        for command in ("rg x .", "rg x tree", "grep -rn '~/.ssh' .", "grep -R x ../../../.box"):
            with self.subTest(command=command):
                self.assertEqual(self.check_command(command).stdout.strip(), "allow")
        for command in ("rg x ~", "grep -R x ~", 'grep -r x "$HOME"', "grep -r x ../../../..",
                        "grep -r x up/", "grep -r x ~/.ssh"):
            with self.subTest(command=command):
                self.assertDenied(command)

    def test_search_options_keep_worktree_reads(self):
        (self.wt / "herdr-tracks").mkdir()
        (self.wt / "README.md").touch()
        for command in (
            "grep -E '[a-z]' README.md",
            "grep --extended-regexp '[a-z]' README.md",
            "grep -rn --include=*.py x herdr-tracks",
            "rg --hidden 'foo.*bar' herdr-tracks",
            "grep -nP 'a$' README.md",
        ):
            with self.subTest(command=command):
                self.assertEqual(self.check_command(command).stdout.strip(), "allow")

    def test_grep_clustered_pattern_file(self):
        secret = self.home / ".ssh/config"
        secret.parent.mkdir()
        secret.touch()
        for options in ("-rf", "-rcf"):
            with self.subTest(options=options):
                self.assertEqual(self.check_command(f"grep {options}notes .").stdout.strip(), "allow")
                self.assertDenied(f"grep {options}{secret} .")

    def test_separate_option_values(self):
        (self.wt / "tree").mkdir()
        for command in ("grep -f ~/.ssh/config notes", "grep --file ~/.ssh/config notes",
                        "grep --exclude-from ~/.ssh/config x notes", "rg --ignore-file ~/.ssh/config x tree",
                        "rg --max-depth 2 x ~/.ssh", "grep --include '*.py' -r x ~/.ssh"):
            with self.subTest(command=command):
                self.assertDenied(command)
        for command in ("rg --max-depth 2 'a$' tree", "grep --include '*.py' -rn x tree"):
            with self.subTest(command=command):
                self.assertEqual(self.check_command(command).stdout.strip(), "allow")

    def test_attached_option_values(self):
        (self.wt / "tree").mkdir()
        for command in ('grep --file="$HOME/.ssh/config" notes', 'grep --exclude-from="$HOME/.ssh/config" x notes',
                        'rg -f"$HOME/.ssh/config" tree', 'rg --ignore-file="$HOME/.ssh/config" x tree',
                        "grep -iex ~/.ssh/config", "grep --regexp=x ~/.ssh/config", "rg -tpy x ~/.ssh"):
            with self.subTest(command=command):
                self.assertDenied(command)
        for command in ("rg -g'*.py' x tree", "rg -tpy 'a$' tree", "grep -nA2 'a$' notes", "grep -rne 'a$' tree"):
            with self.subTest(command=command):
                self.assertEqual(self.check_command(command).stdout.strip(), "allow")

    def test_clustered_file_inputs(self):
        secret = self.home / ".ssh/config"
        secret.parent.mkdir()
        secret.touch()
        for prefix, suffix in (
            ("file -bf", ""), ("file -bm", " notes"), ("date -uf", ""), ("date -ur", ""),
            ("diff -rX", " notes notes"), ("rg -nf", " notes"),
        ):
            with self.subTest(prefix=prefix):
                self.assertDenied(f"{prefix}{secret}{suffix}")
        result = self.check_command(f"sed -nf{secret} notes")
        self.assertIn(result.stdout.strip(), ("deny", "uncovered"))

    def test_read_write_redirect(self):
        secret = self.home / ".ssh/config"
        secret.parent.mkdir()
        secret.touch()
        self.assertDenied(f"cat <>{secret}")

    def test_search_flags(self):
        (self.wt / "AGENTS.md").touch()
        (self.wt / "herdr-tracks").mkdir()
        for search, target in (
            ("grep --color=never TDD", "AGENTS.md"),
            ("grep --text --label=stdin x", "AGENTS.md"),
            ("rg --sort path x", "herdr-tracks"),
            ("rg --no-config --encoding utf-8 x", "herdr-tracks"),
        ):
            with self.subTest(search=search):
                result = self.check_command(f"{search} {target}")
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)
                self.assertDenied(f"{search} ~/.ssh/config")

    def test_worktree_globs(self):
        directory = self.wt / "herdr-tracks/tests"
        directory.mkdir(parents=True)
        (directory / "a.py").touch()
        secret = self.home / ".ssh/config"
        secret.parent.mkdir()
        secret.touch()
        for pattern in ("*.py", "?.py", "[ab].py"):
            with self.subTest(pattern=pattern):
                result = self.check_command(f"wc -l herdr-tracks/tests/{pattern}")
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)
        (directory / "b.py").symlink_to(secret)
        self.assertDenied("wc -l herdr-tracks/tests/*.py")

    def test_sort_separator(self):
        (self.wt / "AGENTS.md").touch()
        result = self.check_command("sort -t'$' -k1 AGENTS.md")
        self.assertEqual(result.stdout.strip(), "allow", result.stderr)
        self.assertDenied("sort -t'$' -k1 ~/.ssh/config")

    def test_reader_option_values(self):
        for command in ("sort -t '$'", "sort -rt'$'", "sort --field-separator '$'", "sort --field-separator='$'",
                        "ls -I '*.pyc'", "ls --ignore='*.pyc'", "stat -c '%s$'", "stat --format='$%s'",
                        "file -F '$'", "file -bF'$'", "tree -I '*.pyc'", "tree -P '*.py'", "date '+$%F' -r",
                        "diff -I 'a$' notes", "diff -I'a$' notes", "diff --ignore-matching-lines='^[a-z]' notes",
                        "diff -x '*.pyc' notes", "diff --exclude='*.pyc' notes", "diff --label '$a' notes"):
            with self.subTest(command=command):
                self.assertDenied(f"{command} ~/.ssh/config")
                result = self.check_command(f"{command} notes")
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)

    def test_grep_option_kinds(self):
        for options in ("--null --no-messages --byte-offset --line-buffered --initial-tab --no-ignore-case --binary",
                        "--null-data", "-T", "-3", "--color", "--colour=always", "--binary-files text",
                        "--binary-files=text", "--devices=skip", "--group-separator='$'"):
            with self.subTest(options=options):
                self.assertDenied(f"grep {options} x ~/.ssh/config")
                result = self.check_command(f"grep {options} x notes")
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)
        for command in ("grep --version", "grep --help"):
            with self.subTest(command=command):
                result = self.check_command(command)
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)

    def test_rg_option_kinds(self):
        (self.wt / "tree").mkdir()
        for options in ("--stats --trim --column --null --byte-offset --case-sensitive --no-line-number",
                        "--multiline --multiline-dotall --crlf --text",
                        "--no-ignore-vcs --no-ignore-parent --no-messages --unrestricted",
                        "--count-matches --include-zero", "--files-without-match", "--json", "--vimgrep",
                        "--passthru", "-0", "-p", "--sort=path", "--sortr path", "--colors match:fg:red",
                        "--max-columns 200", "--max-filesize 1M", "-j 4", "-j4", "--threads 4", "-E utf-8",
                        "--engine auto", "--type-add 'foo:*.foo'", "--type-clear py", "--path-separator /",
                        "--field-match-separator :", "--context-separator '$'"):
            with self.subTest(options=options):
                self.assertDenied(f"rg {options} x ~/.ssh")
                result = self.check_command(f"rg {options} x tree")
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)
        for command in ("rg --version", "rg --help", "rg --type-list"):
            with self.subTest(command=command):
                result = self.check_command(command)
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)

    def test_glob_operand_locations(self):
        (self.wt / "a.py").touch()
        secret = self.home / ".ssh/config"
        secret.parent.mkdir()
        secret.touch()
        commands = ("cat *.py", "ls *.py", "grep '[a-z]' *.py", "rg 'a$' *.py", f"cat {self.box}/*")
        for command in commands:
            with self.subTest(command=command):
                result = self.check_command(command)
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)
        (self.wt / "b.py").symlink_to(secret)
        (self.box / "link").symlink_to(secret)
        for command in commands:
            with self.subTest(command=command, link=True):
                self.assertDenied(command)
        for command in ("cat ~/.ssh/*", "cat ~/.ssh/id_*", "cat notes ../../../../.s*/config"):
            with self.subTest(command=command):
                self.assertIn(self.check_command(command).stdout.strip(), ("deny", "uncovered"))

    def test_read_write_redirect_forms(self):
        secret = self.home / ".ssh/config"
        secret.parent.mkdir()
        secret.touch()
        for command in (f"cat 0<>{secret}", f"head -n1 <>{secret}", f"wc -l <> {secret}"):
            with self.subTest(command=command):
                self.assertDenied(command)

    def test_indirect_filename_lists(self):
        for reader, option in (("sort", "--files0-from="), ("wc", "--files0-from="), ("file", "-f ")):
            with self.subTest(reader=reader, source="direct"):
                result = self.check_command(f"{reader} notes")
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)
            for role in ("builder", "tester", "lead"):
                for command in (f"echo -n ../../../../.ssh/config | {reader} {option}-",
                                f"{reader} {option}notes"):
                    with self.subTest(role=role, command=command):
                        self.assertDenied(command, role)

    def test_reader_quoted_glob_literals(self):
        secret = self.home / ".ssh/config"
        secret.parent.mkdir()
        secret.touch()
        for name, match in (("a[1].txt", "a1.txt"), ("[id]", "i"), ("star*", "star1"), ("q?", "q1")):
            literal = self.wt / name
            other = self.wt / match
            literal.touch()
            if "[" in name:
                with self.subTest(unmatched=name):
                    result = self.check_command(f"cat '{name}'")
                    self.assertEqual(result.stdout.strip(), "allow", result.stderr)
            other.symlink_to(secret)
            for quote in ("'", '"'):
                with self.subTest(name=name, quote=quote, link=False):
                    result = self.check_command(f"cat {quote}{name}{quote}")
                    self.assertEqual(result.stdout.strip(), "allow", result.stderr)
            with self.subTest(pattern=name):
                self.assertDenied(f"cat {name}")
            other.unlink()
            other.touch()
            literal.unlink()
            literal.symlink_to(secret)
            for quote in ("'", '"'):
                with self.subTest(name=name, quote=quote, link=True):
                    self.assertDenied(f"cat {quote}{name}{quote}")

    def test_reader_mixed_quoting_literals(self):
        secret = self.home / ".ssh/config"
        secret.parent.mkdir()
        secret.touch()
        (self.wt / "[id]").mkdir()
        for name in ("a[1].txt", "a$b", "[id]/page.tsx", "l"):
            (self.wt / name).touch()
        (self.wt / "[ln]").symlink_to(secret)
        for command in ("cat a\\[1\\].txt", "cat a'[1]'.txt", "cat < 'a[1].txt'", "grep x 'a[1].txt'",
                        "cat '[id]/page.tsx'", "cat '[id]'/*.tsx", "cat a\\$b", 'cat "a\\$b"'):
            with self.subTest(command=command):
                result = self.check_command(command)
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)
        for command in ("cat \\[ln\\]", "cat '['ln']'", "cat < '[ln]'", "grep x '[ln]'"):
            with self.subTest(command=command):
                self.assertDenied(command)
        (self.wt / "i").mkdir()
        (self.wt / "i/page.tsx").touch()
        (self.wt / "[id]/link.tsx").symlink_to(secret)
        with self.subTest(directory="[id]"):
            self.assertDenied("cat '[id]'/*.tsx")

    def test_reader_single_quoted_text(self):
        for name in ("a$b", "{a}", "a{1,2}"):
            (self.wt / name).touch()
        for command in ("cat 'a$b'", "cat '{a}'", "head 'a{1,2}'", "wc -l 'a$b'", "cat < 'a$b'", "grep x 'a$b'",
                        "cat 'a$b' <<'EOF'\nx\nEOF", "cat notes <<'EOF'\nx\nEOF"):
            with self.subTest(command=command):
                result = self.check_command(command)
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)
        for command in ("cat 'a$b' ~/.ssh/config", f"cat '{self.home}/.ssh/config'",
                        "sh -c \"cat '$HOME/.ssh/config'\"", "cat ~/.ssh/config <<'EOF'\nx\nEOF",
                        "cat <<'EOF' ~/.ssh/config\nx\nEOF", "cat ~/.ssh/config <<EOF\nx\nEOF"):
            with self.subTest(command=command):
                self.assertDenied(command)
        for command in ("cat a$b", 'cat "a$b"', "cat {notes,../../../../.ssh/config}"):
            with self.subTest(command=command):
                self.assertIn(self.check_command(command).stdout.strip(), ("deny", "uncovered"))

    def test_reader_literal_dollar(self):
        secret = self.home / ".ssh/config"
        secret.parent.mkdir()
        secret.touch()
        for name in ("a$", "a$ b"):
            (self.wt / name).touch()
        for name in ("l$", "l$ b"):
            (self.wt / name).symlink_to(secret)
        for template in ("cat {}$", 'cat "{}$"', 'cat "{}$ b"', 'head "{}$"', 'wc -l "{}$"', 'cat < "{}$"',
                         'grep x "{}$"', 'git grep x -- "{}$"'):
            command = template.format("a")
            with self.subTest(command=command):
                result = self.check_command(command)
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)
            command = template.format("l")
            with self.subTest(command=command):
                self.assertDenied(command)
        for expansion in ("$UNKNOWN", "${X}", "$1", "$_x", "$?", "$$", "$@", "$*", "$#", "$!", "$-"):
            for command in (f"cat a{expansion}", f'cat "a{expansion}"'):
                with self.subTest(command=command):
                    self.assertDenied(command)

    def test_reader_trailing_comments(self):
        for role, forbidden, safe in (
            ("builder", "cat ~/.ssh/config", "cat notes"),
            ("tester", "cat ~/.ssh/config", "cat notes"),
            ("lead", "grep -r x ~", "grep -r x ."),
            ("builder", "wc --files0-from notes", "wc notes"),
            ("builder", "sort --files0-from notes", "sort notes"),
            ("builder", "file --files-from notes", "file notes"),
        ):
            for suffix in (" # <><", " # ><"):
                with self.subTest(role=role, command=forbidden + suffix):
                    self.assertDenied(forbidden + suffix, role)
                with self.subTest(role=role, command=safe + suffix):
                    result = self.check_command(safe + suffix, role)
                    self.assertEqual(result.stdout.strip(), "allow", result.stderr)

    def test_trailing_comment_keeps_other_read_forms(self):
        (self.home / ".ssh").mkdir()
        for forbidden, safe in (("cat <~/.ssh/config", "cat <notes"), ("cat '#' ~/.ssh/config", "cat notes"),
                                ("git grep x -- ~/.ssh", "git grep x -- notes"),
                                ("git grep --no-index x notes", "git grep x notes")):
            for command in (forbidden, forbidden + " # <><"):
                with self.subTest(command=command):
                    self.assertDenied(command)
            with self.subTest(command=safe):
                result = self.check_command(safe + " # <><")
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)

    def test_comment_text_is_not_a_read_target(self):
        secret = self.home / ".ssh/config"
        secret.parent.mkdir()
        secret.touch()
        (self.wt / "n#k").symlink_to(secret)
        for command in ("cat notes # ~/.ssh/config", "cat notes # $UNKNOWN", "cat notes # < ~/.ssh/config",
                        "grep -r x . # ~", "git grep x -- notes # ~/.ssh"):
            with self.subTest(command=command):
                result = self.check_command(command)
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)
        for command in ("cat '#' ~/.ssh/config", 'cat "x # y" ~/.ssh/config', "cat \\# ~/.ssh/config",
                        "cat a#b ~/.ssh/config", "cat notes# ~/.ssh/config", "cat n#k",
                        "cat notes # x\ncat ~/.ssh/config"):
            with self.subTest(command=command):
                self.assertDenied(command)

    def test_indirect_filename_list_option_forms(self):
        for command in ("sort -f notes", "file -b notes", "grep -f notes notes"):
            with self.subTest(command=command):
                result = self.check_command(command)
                self.assertEqual(result.stdout.strip(), "allow", result.stderr)
        for command in ("sort --files0-from notes", "sort --files0=notes", "sort -n --files0-from=../../../.box/report",
                        "wc --files0-from notes", "wc --files=notes", "file --files-from notes",
                        "file --files-from=-", "file --files=notes", "file -fnotes", "file -bf notes",
                        "file -bfnotes", "file -f - < notes"):
            with self.subTest(command=command):
                self.assertDenied(command)

    def test_reader_file_option_forms(self):
        secret = self.home / ".ssh/config"
        secret.parent.mkdir()
        secret.touch()
        for command in (f"file -bLf{secret}", f"date -Rf{secret}", f"file --files-from={secret}",
                        f"file --files-from {secret}", f"date --reference={secret}", f"date --file {secret}",
                        f"diff --exclude-from {secret} notes notes", f"wc --files0-from={secret}",
                        f"sort --files0-from {secret}", f"sort --random-source={secret} -R notes",
                        f"tree --gitfile={secret}"):
            with self.subTest(command=command):
                self.assertDenied(command)

    def test_grep_directory_action_forms(self):
        (self.home / ".ssh").mkdir()
        (self.wt / "tree").mkdir()
        for option in ("-d recurse", "-drecurse", "--directories=recurse", "-d rec", "-Hdrec", "--directories=rec"):
            with self.subTest(option=option):
                self.assertEqual(self.check_command(f"grep {option} x tree").stdout.strip(), "allow")
                self.assertDenied(f"grep {option} x ~")

    def test_policy_list_is_the_only_source(self):
        custom = self.wt / "custom.toml"
        defaults = (ROOT / "policy.default.toml").read_text()
        custom.write_text(defaults.replace('"~/.aws"', '"~/.vault"'))
        extra = ("--policy", custom)
        unlisted = self.check_command("cat ~/.aws/credentials", extra=extra)
        self.assertEqual(unlisted.stdout.strip(), "allow", unlisted.stderr)
        self.assertEqual(unlisted.returncode, 0)
        self.assertDenied("cat ~/.aws/credentials")
        self.assertDenied("grep -r x ~/.vault", extra=extra)

    def test_hook_blocks_bypass_forms(self):
        (self.home / ".ssh").mkdir()
        (self.home / ".ssh/config").touch()
        (self.wt / "alias").symlink_to(self.home / ".ssh/config")
        env = dict(self.env, HERDR_TRACKS_AGENT="1", HERDR_TRACKS_ROLE="builder",
                   HERDR_TRACKS_WS=str(self.ws), HERDR_TRACKS_WORKTREE=str(self.wt),
                   HERDR_TRACKS_BOX=str(self.box))
        for command, expected in (("head -n 1 notes", 0), ("cat ../../../.box/report", 0), ("grep -r x .", 0),
                                  ('cat "$HOME/.ssh/config"', 2), ("cat ../../../../.ssh/config", 2),
                                  ("cat alias", 2), ("head -n 1 ~/.ssh/config", 2),
                                  ("sed -n '1p' ~/.ssh/config", 2), ("grep -r x ~", 2),
                                  ('cat "$UNKNOWN/file"', 2)):
            with self.subTest(command=command):
                event = {"hook_event_name": "PreToolUse", "tool_name": "Bash",
                         "tool_input": {"command": command}, "cwd": str(self.wt)}
                result = subprocess.run(
                    [sys.executable, "-I", ROOT / "hooks/policy_guard.py"],
                    env=env, cwd=self.wt, input=json.dumps(event), text=True, capture_output=True,
                )
                self.assertEqual(result.returncode, expected, result.stderr)

    def test_hook_secret_read(self):
        env = dict(self.env, HERDR_TRACKS_AGENT="1", HERDR_TRACKS_ROLE="builder",
                   HERDR_TRACKS_WS=str(self.ws), HERDR_TRACKS_WORKTREE=str(self.wt),
                   HERDR_TRACKS_BOX=str(self.box))
        for command, expected in (("cat notes", 0), ("cat ~/.ssh/config", 2),
                                  ("cat ~/.claude/.credentials.json", 2)):
            with self.subTest(command=command):
                event = {"hook_event_name": "PreToolUse", "tool_name": "Bash",
                         "tool_input": {"command": command}, "cwd": str(self.wt)}
                result = subprocess.run(
                    [sys.executable, "-I", ROOT / "hooks/policy_guard.py"],
                    env=env, cwd=self.wt, input=json.dumps(event), text=True, capture_output=True,
                )
                self.assertEqual(result.returncode, expected, result.stderr)
