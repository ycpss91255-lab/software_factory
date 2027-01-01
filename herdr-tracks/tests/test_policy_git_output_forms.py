import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


POLICY = Path(__file__).resolve().parents[1] / "shared" / "policy.py"
DENY = ("deny", 2)
ALLOW = ("allow", 0)


class GitOutputFormsTest(unittest.TestCase):
    def check(self, command, expected, cwd="/w/ws", role="reviewer", hint=None):
        with self.subTest(command=command, cwd=cwd, role=role):
            result = subprocess.run(
                [sys.executable, "-I", str(POLICY), "check-command",
                 "--role", role, "--cwd", cwd, "--ws", "/w/ws", "--box", "/w/ws/.box",
                 "--worktree", "/w/ws/worktree/1/x", command],
                capture_output=True, text=True,
            )
            actual = (result.stdout.strip(), result.returncode)
            if expected is None:
                self.assertIn(actual, (DENY, ("uncovered", 3)), result.stderr)
            else:
                self.assertEqual(actual, expected, result.stderr)
            if hint:
                self.assertRegex(result.stderr, hint)

    def test_git_wrapper_backslash(self):
        for role in ("reviewer", "builder"):
            for shell in ("sh", "bash", "dash", "zsh"):
                for arg in (r"\$x", r"\`cmd\`", r"a\\b"):
                    self.check(f'{shell} -c "git log {arg} HEAD"', DENY,
                               role=role, hint="單引號|直接執行")
                self.check(f"{shell} -c 'git log -5'", ALLOW, role=role)
                self.check(f'{shell} -c "git log -5"', ALLOW, role=role)

    def test_git_control_characters(self):
        for role in ("reviewer", "builder"):
            for command in ("git log --output=/w/ws/.box\r",
                            "git log -5\r HEAD", "git diff --stat\r",
                            "git show --grep='a\x01b' HEAD"):
                self.check(command, DENY, role=role)
            self.check("git log\t-5 HEAD\n", ALLOW, role=role)

    def test_git_output_path_characters(self):
        for role in ("reviewer", "builder"):
            for separator in ("=", " "):
                for name in (r"\$d/x", "a b", "a'b", "a*b"):
                    self.check(f'git diff --output{separator}"/w/ws/.box/{name}" HEAD',
                               DENY, role=role, hint="特殊字元|真實路徑")
                for target in ("/w/ws/.box/報告.txt", "'/w/ws/.box/a_1@%+,:=-.txt'",
                               '"/w/ws/.box/報告.txt"'):
                    self.check(f"git diff --output{separator}{target} HEAD", DENY, role=role)
                    self.check(f"git log --output{separator}{target} HEAD", ALLOW, role=role)

    def test_trailing_characters_are_not_trimmed(self):
        for role in ("reviewer", "builder"):
            for char in ("\xa0", "\u3000", "\x85", "\x0b"):
                for separator in ("=", " "):
                    self.check(f"git log --output{separator}/w/ws/.box{char}", DENY, role=role)
            for char in ("\r", "\xa0"):
                self.check(f"sh -c 'git log --output=/w/ws/.box{char}'", DENY, role=role)
            self.check("git log -5 HEAD\r | head -5", DENY, role=role)
            self.check("git log --output=/w/ws/.box/x \t\n", ALLOW, role=role)

    def test_output_path_quoting_forms(self):
        for role in ("reviewer", "builder"):
            for target in (r"/w/ws/.box/a\ b", r"/w/ws/.box/a\b", "/w/ws/.box/a~b",
                           r"'/w/ws/.box/a\b'", "'/w/ws/.box/a\tb'",
                           '/w/ws/.box/a"b"c', '"/w/ws/.box/a"b'):
                self.check(f"git log --output={target} HEAD", DENY,
                           role=role, hint="特殊字元|真實路徑")
            self.check("git log --output='/w/ws/.box/ab' HEAD", ALLOW, role=role)

    def test_backslash_in_other_wrapper_forms(self):
        for role in ("reviewer", "builder"):
            for command in (
                r'x=1 sh -c "git log \$x HEAD"',
                r'/bin/sh -c "git log \$x HEAD"',
                r'bash -lc "git log \$x HEAD"',
                r'sh -c "git status && git log \$x HEAD"',
                r'sh -c "git blame \$x"',
                r"""sh -c 'sh -c "git log \$x HEAD"'""",
            ):
                self.check(command, DENY, role=role, hint="單引號|直接執行")
            self.check(r"sh -c 'git log --grep=a\.b HEAD'", ALLOW, role=role)
        self.check(r'sh -c "git stash show \$x"', DENY, role="builder", hint="單引號|直接執行")

    def test_fixed_git_arguments(self):
        for command in (
            "git log -5 2>&1 | head -20",
            "git diff HEAD 2>/dev/null",
            "git show HEAD^{tree}",
            "git diff HEAD@{1} HEAD^2~3",
            "git log --author='王 小明' -5",
        ):
            self.check(command, ALLOW)

    def test_same_worktree_output_by_role(self):
        command = "git diff --output=/w/ws/worktree/1/x/report HEAD"
        self.check(command, DENY, role="reviewer")
        self.check(command, DENY, role="builder")
        command = "git log --output=/w/ws/worktree/1/x/report HEAD"
        self.check(command, DENY, role="reviewer")
        self.check(command, ALLOW, role="builder")

    def test_raw_git_subcommand(self):
        for verb in ("diff${e}", "log${e}", 'diff"tool"', "-C /w/ws diff${e}"):
            self.check(f"git {verb} --output=/w/ws/other HEAD", DENY)
        self.check("git stash show${e} --output=/w/ws/other", DENY, role="builder")

    def test_redirect_attached_to_git_subcommand(self):
        for redirect in (">/dev/null", "</dev/null", ">/w/ws/.box/log"):
            for verb in ("diff", "log"):
                self.check(f"git {verb}{redirect} --output=/w/ws/other HEAD", DENY)
        for action in ("stash show>/dev/null", "stash>/dev/null show", "stash 2>/dev/null show"):
            self.check(f"git {action} --output=/w/ws/other", DENY, role="builder")

    def test_expanded_stash_action(self):
        for action in ("stash${e} show", "stash $a", 'stash "$a"', "stash sho${e}w",
                       "stash $(cat <<'EOF'\nshow\nEOF\n)"):
            self.check(f"git {action} --output=/w/ws/other", DENY, role="builder")

    def test_stash_without_action(self):
        self.check("git stash", ALLOW, role="builder")

    def test_stash_list_output(self):
        self.check("git stash list -5", ALLOW, role="builder")
        for role in ("builder", "reviewer"):
            for separator in ("=", " "):
                self.check(f"git stash list --output{separator}/w/ws/other", DENY, role=role)

    def test_redirect_after_output_option(self):
        for role in ("reviewer", "builder"):
            for redirect in ("2>/dev/null", "2> /dev/null", ">/dev/null"):
                self.check(
                    f"git log --output {redirect} /w/ws/other HEAD",
                    DENY, cwd="/w/ws/.box", role=role, hint=r"--output=",
                )
            self.check("git diff --output=/w/ws/.box/x HEAD 2>/dev/null", DENY, role=role)
            self.check("git log --output=/w/ws/.box/x HEAD 2>/dev/null", ALLOW, role=role)

    def test_output_tilde_after_spaces(self):
        self.check("git log --output  ~/x HEAD", DENY, cwd="/w/ws/.box")

    def test_heredoc_output_argument(self):
        self.check("git log $(cat <<'EOF'\n--output=/w/ws/other\nEOF\n) HEAD", DENY)

    def test_unlisted_writers_are_not_read_only(self):
        for verb in ("annotate", "whatchanged", "reflog", "shortlog", "range-diff",
                     "format-patch", "archive"):
            self.check(f"git {verb} --output=/w/ws/other HEAD", None)

    def test_git_line_continuation(self):
        for arg in ("--out\\\nput=/w/ws/other", '"--out\\\nput=/w/ws/other"', "--stat\\\n"):
            self.check(f"git log {arg} HEAD", DENY, hint="一行|單行")
        self.check("git log --grep='a\\\nb' HEAD", ALLOW)

    def test_unquoted_grep_anchor_hint(self):
        self.check("git log --grep=fix$ HEAD", DENY, hint=r'--grep="fix\$"')

    def test_grep_literal_dollar(self):
        self.check('git log --grep="fix$" HEAD', ALLOW)
        self.check('git log --grep=$"fix" HEAD', DENY)
        self.check("git log --grep=$'fix' HEAD", DENY)

    def test_single_quoted_output_path(self):
        for option in ("'--output={}'", "--output '{}'"):
            self.check("git log " + option.format("/w/ws/.box/a{b}"), DENY)
            self.check("git log " + option.format("/w/ws/other/a{b}"), DENY)

    def test_outer_shell_expansion(self):
        for shell in ("sh", "bash"):
            for value in ("$x", "$(pwd)", "`pwd`"):
                self.check(f"""{shell} -c "git log --grep='{value}' HEAD\"""", DENY)
            self.check(f"""{shell} -c 'git log --grep="$x" HEAD'""", ALLOW)
            self.check(f"""{shell} -c "git log --grep='\\$x' HEAD\"""", DENY)


    def test_additional_output_writers(self):
        for verb in ("diff-tree", "diff-index", "diff-files", "rev-list", "blame", "stash show"):
            role = "builder" if verb == "stash show" else "reviewer"
            self.check(f"git {verb}", ALLOW, role=role)
            for separator in ("=", " "):
                self.check(f"git {verb} --output{separator}/w/ws/.herdr-tracks/x", DENY, role=role)
                self.check(f"git {verb} --output{separator}/w/ws/.box/x", DENY if verb == "blame" else ALLOW, role=role)

    def test_literal_special_characters_in_output_path(self):
        for option in ("'--output={}'", "--output '{}'"):
            for name in ("a*b", "a?b", "a[b", "a$b", "a`b"):
                self.check("git log " + option.format(f"/w/ws/.box/{name}"), DENY)
                self.check("git log " + option.format(f"/w/ws/other/{name}"), DENY)
        self.check("git log --output=/w/ws/.box/a*b", DENY)
        self.check('git log --output="/w/ws/.box/a$x"', DENY)

    def test_continuation_in_every_checked_subcommand(self):
        for verb in ("diff", "show", "diff-tree", "diff-index", "diff-files", "rev-list",
                     "blame", "stash show"):
            role = "builder" if verb == "stash show" else "reviewer"
            self.check(f"git {verb} --out\\\nput=/w/ws/.herdr-tracks/x", DENY, role=role, hint="一行|單行")
        self.check("git status \\\n --short", ALLOW)
        self.check("sh -c 'git log --out\\\nput=/w/ws/.herdr-tracks/x'", None)
        self.check('sh -c "git log --out\\\nput=/w/ws/.herdr-tracks/x"', None)

    def test_outer_expansion_in_other_shell_forms(self):
        for command in (
            """sh -c "git log --grep='${x}' HEAD\"""",
            """sh -c 'git log --grep='"'$x'"' HEAD'""",
            """sh -c "git status && git log '$x'\"""",
            """sh -c "git diff '$x'\"""",
            """sh -c "git blame '$x'\"""",
        ):
            self.check(command, DENY)
        self.check("""sh -c "git stash show '$x'\"""", DENY, role="builder")
        self.check('sh -c "git log HEAD"', ALLOW)

    def test_additional_writers_follow_every_argument_rule(self):
        for verb in ("diff-tree", "diff-index", "diff-files", "rev-list", "blame", "stash show"):
            role = "builder" if verb == "stash show" else "reviewer"
            for command in (
                f"git -C /w/ws/.herdr-tracks {verb} --output=x",
                f"sh -c 'git {verb} --output=/w/ws/.herdr-tracks/x'",
                f"git {verb} --output",
                f'git {verb} "$x"',
                f"git {verb} $x",
            ):
                self.check(command, DENY, role=role)
            self.check(f"git {verb} HEAD@{{1}}", ALLOW, role=role)
            expected = DENY if verb == "blame" else ALLOW
            self.check(f'git {verb} --format="$fmt"', expected, role=role)
        for command in ("git stash list", 'git stash push -m "$msg"'):
            self.check(command, ALLOW, role="builder")

    def test_wildcard_hint(self):
        self.check("git diff --outp*/w/ws/other", DENY,
                   hint=r"(?:樣式|萬用|通配|glob).*引號|引號.*(?:樣式|萬用|通配|glob)|[\"']\*\.py[\"']")
        self.check('git diff HEAD -- "*.py"', ALLOW)

    def test_hyphenated_output_verbs(self):
        self.check("git diff-pairs -z --output=/w/ws/other", DENY)
        self.check("git diff-pairs -z --output=/w/ws/.box/x", ALLOW)
        for prefix in ("diff", "log", "show", "rev-list", "blame"):
            self.check(f"git {prefix}-example --output=/w/ws/other", DENY)
        self.check("git show-ref --heads", ALLOW)
        self.check("git show-ref --output=/w/ws/other", DENY)
        self.check("git diff-tree -p HEAD", ALLOW)

    def test_output_checked_after_pickaxe_options(self):
        for verb in ("diff", "log", "show"):
            for option in ("-G", "-S"):
                self.check(f"git {verb} {option} --output=/w/ws/.herdr-tracks/x HEAD", DENY)
                self.check(f"git {verb} {option} -- --output=/w/ws/.herdr-tracks/x HEAD", DENY)

    def test_output_checked_after_search_and_prefix_options(self):
        for option in ("-S", "-pS", "--src-prefix"):
            self.check(f"git diff --no-index {option} -- --output=/w/ws/.herdr-tracks/x a b", DENY)
            self.check(f"git diff --no-index {option} -- --output=/w/ws/.box/x a b", DENY)
        for option in ("--grep", "--src-prefix"):
            self.check(f"git log {option} --output=/w/ws/.herdr-tracks/x HEAD", DENY)
            self.check(f"git log {option} x --output=/w/ws/.herdr-tracks/x HEAD", DENY)

    def test_output_after_decoration_filter_and_double_dash(self):
        for option in ("--decorate-refs", "--decorate-refs-exclude"):
            self.check(f"git log {option} -- --output=/w/ws/.herdr-tracks/x", DENY)
            self.check(f"git log {option} -- --output /w/ws/.herdr-tracks/x", DENY)
            self.check(f"git log {option} -- HEAD", ALLOW)

    def test_cluster_does_not_hide_output(self):
        self.check("git log -rS --output=/w/ws/.herdr-tracks/x", DENY)
        self.check("git log -rS --output /w/ws/.herdr-tracks/x", DENY)
        self.check("git log -rS pattern HEAD", ALLOW)

    def test_quoted_scalar_requires_safe_literal_prefix(self):
        for arg in ('--format="$fmt"', '--grep="$x"', '"--grep=$x"', '--format="${fmt}"'):
            self.check(f"git log {arg}", ALLOW)
        for arg in (
            '--format=$fmt', '"$x"', '"--format=$@"', '"--format=$*"',
            '--format="${values[@]}"', '--format="$(pwd)"', '--format={a,b}',
            '--out"$suffix"', '--output="$path"',
        ):
            self.check(f"git log {arg}", DENY)

    def test_shell_expansion_can_form_output_option(self):
        for verb in ("diff", "log", "show"):
            self.check(f"git {verb} --out${{empty:+}}put=/w/ws/.herdr-tracks/x HEAD", DENY)
            self.check(f"git {verb} --out{{put,put}}=/w/ws/.herdr-tracks/x HEAD", DENY)

    def test_shell_expansion_can_hide_whole_output_option(self):
        for verb in ("diff", "log", "show"):
            self.check(f"git {verb} {{--output=/w/ws/.herdr-tracks/x,HEAD}}", DENY)
            self.check(f"git {verb} $'--output=/w/ws/.herdr-tracks/x' HEAD", DENY)
            self.check(f"git {verb} HEAD@{{1}}", ALLOW)
            self.check(f"git {verb} HEAD^{{tree}}", ALLOW)
            self.check(f"git {verb} -G '{{a,b}}$x' HEAD", ALLOW)

    def test_output_option_found_at_any_position(self):
        for verb in ("diff", "log", "show"):
            self.check(f"git {verb} HEAD --output=/w/ws/.herdr-tracks/x", DENY)
            self.check(f"git {verb} --stat --output /w/ws/.herdr-tracks/x HEAD", DENY)
            self.check(f"sh -c 'git {verb} HEAD --output=/w/ws/.herdr-tracks/x'", DENY)
            self.check(f"git {verb} HEAD --output=/w/ws/.box/x", DENY if verb == "diff" else ALLOW)
            self.check(f"git {verb} --output-indicator-new=+ HEAD", ALLOW)
            self.check(f"git {verb} HEAD -- --output=/w/ws/.herdr-tracks/x", DENY)
        self.check("git log --grep=--output=/w/ws/.herdr-tracks/x", ALLOW)

    def test_output_requires_absolute_path(self):
        for role, root in (("reviewer", "/w/ws/.box"), ("builder", "/w/ws/worktree/1/x")):
            compound = f"cd {root} && git log --output=../other HEAD"
            for command in (
                compound,
                f"sh -c '{compound}'",
                "git log --output=x HEAD",
                "git log --output x HEAD",
                f"git -C {root} log --output=x HEAD",
                "git stash list --output=../other",
            ):
                self.check(command, DENY, cwd=f"{root}/sub", role=role, hint="絕對路徑")

    def test_output_must_match_real_path(self):
        with tempfile.TemporaryDirectory() as directory:
            ws = Path(directory).resolve()
            box = ws / ".box"
            box.mkdir()
            (box / "link").symlink_to("/proc/self/cwd", target_is_directory=True)
            for role in ("reviewer", "builder"):
                for target, expected in (
                    (f"{box}/x", ALLOW),
                    ("/proc/self/cwd/x", DENY),
                    ("//proc/self/cwd/x", DENY),
                    ("/./proc/self/cwd/x", DENY),
                    (f"{box}/link/x", DENY),
                    (f"{box}/../.box/x", DENY),
                ):
                    with self.subTest(role=role, target=target):
                        result = subprocess.run(
                            [sys.executable, "-I", str(POLICY), "check-command",
                             "--role", role, "--cwd", box, "--ws", ws, "--box", box,
                             "--worktree", ws / "worktree/1/x", f"git log --output={target} HEAD"],
                            cwd=box, capture_output=True, text=True,
                        )
                        self.assertEqual((result.stdout.strip(), result.returncode), expected, result.stderr)
                        if expected == DENY:
                            self.assertRegex(result.stderr, "真實路徑|realpath")

    def test_real_path_rule_covers_every_output_form(self):
        with tempfile.TemporaryDirectory() as directory:
            ws = Path(directory).resolve()
            box = ws / ".box"
            worktree = ws / "worktree/1/x"
            (box / "real").mkdir(parents=True)
            worktree.mkdir(parents=True)
            (box / "alias").symlink_to(box / "real", target_is_directory=True)
            for role in ("reviewer", "builder"):
                for target, expected in (
                    (f"{box}/real/x", ALLOW),
                    ("/proc/self/cwd/x", DENY),
                    (f"{box}/alias/x", DENY),
                ):
                    for command in (
                        f"git log --output {target} HEAD",
                        f"sh -c 'git log --output={target} HEAD'",
                        f"cd {worktree} && git log --output={target} -1 HEAD",
                        f"git diff --output={target} HEAD",
                        f"git show --output={target} HEAD",
                    ):
                        with self.subTest(role=role, command=command):
                            result = subprocess.run(
                                [sys.executable, "-I", str(POLICY), "check-command",
                                 "--role", role, "--cwd", box, "--ws", ws, "--box", box,
                                 "--worktree", worktree, command],
                                cwd=box, capture_output=True, text=True,
                            )
                            verdict = DENY if command.startswith("git diff ") else expected
                            self.assertEqual((result.stdout.strip(), result.returncode), verdict, result.stderr)
                            if expected == DENY:
                                self.assertRegex(result.stderr, "真實路徑|realpath")

    def test_git_directory_option_does_not_allow_relative_output(self):
        for verb in ("diff", "log", "show"):
            for command in (
                f"git -C /w/ws/.herdr-tracks {verb} --output=x HEAD",
                f"git -C /w/ws/.herdr-tracks {verb} --output x HEAD",
                f"git -C ../.herdr-tracks {verb} --output=x HEAD",
                f"sh -c 'git -C /w/ws/.herdr-tracks {verb} --output=x HEAD'",
            ):
                self.check(command, DENY, cwd="/w/ws/.box")

    def test_every_output_target_is_checked_after_normalizing(self):
        outside = "/w/ws/.herdr-tracks/x"
        inside = "/w/ws/.box/x"
        for verb in ("diff", "log", "show"):
            self.check(f"git {verb} --output={inside} --output={outside} HEAD", DENY)
            self.check(f"git {verb} --output={outside} --output={inside} HEAD", DENY)
            self.check(f"git {verb} --output=/w/ws/.box/../.herdr-tracks/x HEAD", DENY)
            self.check(f"git {verb} --output={outside} HEAD", DENY, role="builder")
            self.check(f"git {verb} --output={inside} --output={inside}2 HEAD", DENY if verb == "diff" else ALLOW)

    def test_safe_expansion_does_not_stop_output_check(self):
        outside = "/w/ws/.herdr-tracks/x"
        inside = "/w/ws/.box/x"
        for verb in ("diff", "log", "show"):
            self.check(f'git {verb} --format="$fmt" --output={inside} HEAD', DENY if verb == "diff" else ALLOW)
            self.check(f'git {verb} --format="$fmt" --output={outside} HEAD', DENY)
            self.check(f'git {verb} --format="$fmt" --output {outside} HEAD', DENY)
            self.check(f'git {verb} --format="$fmt" --output "$path" HEAD', DENY)
            self.check(f'git {verb} --output "/w/ws/.box/$name" HEAD', DENY)
            self.check(f'git {verb} --format="$a"$b HEAD', DENY)
            self.check(f'git {verb} --format="${{x:-y}}" HEAD', DENY)

    def test_output_without_path_is_denied_at_any_position(self):
        for verb in ("diff", "log", "show"):
            for option in ("--output", "--output="):
                self.check(f"git {verb} {option}", DENY)
                self.check(f"git {verb} HEAD -- {option}", DENY)
                self.check(f"git {verb} -S {option}", DENY)

    def test_expansion_denial_suggests_quoted_form(self):
        for verb in ("diff", "log", "show"):
            command = f"git {verb} --format=$fmt HEAD"
            self.check(command, DENY, hint=r'="\$(?:\w+|\{\w+\})"')

    def test_other_redirect_forms_after_output_option(self):
        for redirect in ("</dev/null", "&>/dev/null", "2>&1", ">>/dev/null", "10>/dev/null"):
            self.check(f"git log --output {redirect} /w/ws/other HEAD", DENY, cwd="/w/ws/.box")

    def test_redirect_attached_to_output_option(self):
        for redirect in (">/dev/null", "</dev/null", "&>/dev/null"):
            self.check(f"git log --output{redirect} /w/ws/other HEAD", DENY)

    def test_redirect_denial_suggests_equals_form(self):
        self.check("git log --output 2>/dev/null /w/ws/other HEAD", DENY,
                   hint=r"(?<![=/])--output=")

    def test_full_match_keeps_output_boundaries(self):
        for arg in ('"--output=$x"', '"--output=/w/ws/.box/$x"', '--output="$x"',
                    '--output "$x"', "HEAD@{1..3}"):
            self.check(f"git log {arg}", DENY, cwd="/w/ws/.box")
        self.check("git log --output /w/ws/.box/x 2>/dev/null HEAD", ALLOW)

    def test_token_substitution_argument(self):
        token = "$(gh auth token --user name)"
        for arg in (token, f"--grep={token}", f'--grep="{token}"', f"--output={token}"):
            self.check(f"git log {arg} HEAD", DENY, cwd="/w/ws/.box")
