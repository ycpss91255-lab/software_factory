import json
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest


class AgyRmCliTest(unittest.TestCase):
    def test_rm_distinguishes_worktree_targets_from_outside(self):
        entry = Path(__file__).resolve().parents[1] / "hooks" / "gh_explicit_account.py"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            repo = root / "repo"
            subprocess.run(["git", "init", "-q", repo], check=True)
            inside = repo / "file"
            outside = root / "outside"
            inside.touch()
            outside.touch()
            (root / "sub").mkdir()
            (root / "alias").symlink_to(repo, target_is_directory=True)

            def invoke(*targets):
                command = shlex.join(["rm", *map(str, targets)])
                call = {"name": "run_command", "args": {"CommandLine": command}}
                result = subprocess.run(
                    [sys.executable, "-I", entry, "--agy"], cwd=root,
                    input=json.dumps({"toolCall": call}), text=True,
                    capture_output=True, timeout=10,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                return result.stdout

            self.assertEqual(invoke(outside), "")
            for targets in ((inside,), (root / "sub/../repo/file",),
                            (root / "alias/file",), (outside, inside)):
                with self.subTest(targets=targets):
                    output = invoke(*targets)
                    self.assertTrue(output.strip(), "樹內 rm 未收到保護決定")
                    response = json.loads(output)
                    self.assertEqual(response["decision"], "deny")
                    self.assertIn(str(repo), response["reason"])
                    self.assertIn("git rm", response["reason"])


class AgyRelativeRmTest(unittest.TestCase):
    unsupported_reason = "無法判斷 rm 的目標。請單獨執行 rm，並使用絕對路徑；受版控的檔案請用 git rm"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.repo = self.root / "sub"
        subprocess.run(["git", "init", "-q", self.repo], check=True)
        (self.repo / "file").touch()
        (self.root / "file").touch()

    def invoke(self, command, **data):
        entry = Path(__file__).resolve().parents[1] / "hooks" / "gh_explicit_account.py"
        data["toolCall"] = {"name": "run_command", "args": {"CommandLine": command}}
        result = subprocess.run(
            [sys.executable, "-I", entry, "--agy"], cwd=self.root,
            input=json.dumps(data), text=True, capture_output=True, timeout=10,
            env={},
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def assertDenied(self, output):
        self.assertTrue(output.strip(), "相對路徑 rm 未收到拒絕決定")
        response = json.loads(output)
        self.assertEqual(response["decision"], "deny")
        self.assertTrue(response["reason"].strip())
        return response["reason"]

    def test_relative_target_uses_top_level_cwd_without_agent_flag(self):
        self.assertEqual(self.invoke("rm file", cwd=str(self.root)), "")
        reason = self.assertDenied(self.invoke("rm file", cwd=str(self.repo)))
        self.assertIn(str(self.repo), reason)
        self.assertIn("git rm", reason)

    def test_relative_target_without_valid_cwd(self):
        for data in ({}, {"cwd": 42}):
            with self.subTest(data=data):
                self.assertDenied(self.invoke("rm file", **data))

    def test_relative_target_after_cd(self):
        reason = self.assertDenied(self.invoke("cd sub && rm file", cwd=str(self.root)))
        self.assertIn(str(self.repo), reason)
        self.assertIn("git rm", reason)

    def test_cd_through_symlink_parent_stays_in_worktree(self):
        destination = self.root / "out" / "deep"
        destination.mkdir(parents=True)
        (self.repo / "link").symlink_to(destination, target_is_directory=True)
        self.assertDenied(self.invoke("cd link/.. && rm file", cwd=str(self.repo)))

    def test_rm_before_and_uses_cwd(self):
        command = "rm file && echo ok"
        with self.subTest(target="outside"):
            self.assertEqual(self.invoke(command, cwd=str(self.root)), "")
        with self.subTest(target="inside"):
            reason = self.assertDenied(self.invoke(command, cwd=str(self.repo)))
            self.assertIn(str(self.repo), reason)
            self.assertIn("git rm", reason)
        with self.subTest(target="missing cwd"):
            self.assertDenied(self.invoke(command))

    def test_rm_before_semicolon(self):
        command = "rm file; echo ok"
        with self.subTest(target="outside"):
            self.assertEqual(self.invoke(command, cwd=str(self.root)), "")
        with self.subTest(target="inside"):
            reason = self.assertDenied(self.invoke(command, cwd=str(self.repo)))
            self.assertIn(str(self.repo), reason)
            self.assertIn("git rm", reason)

    def test_rm_after_another_command(self):
        for command, cwd in (("echo ok && rm file", self.root),
                             ("echo ok; rm file", self.root)):
            with self.subTest(target="none inside", command=command):
                self.assertEqual(self.invoke(command, cwd=str(cwd)), "")
        for command in ("echo ok && rm file", "echo ok; rm file", "rm ../file && rm file"):
            with self.subTest(target="inside", command=command):
                reason = self.assertDenied(self.invoke(command, cwd=str(self.repo)))
                self.assertIn(str(self.repo), reason)
                self.assertIn("git rm", reason)

    def test_cd_applies_to_rm_in_longer_commands(self):
        for tail in ("rm file && echo ok", "echo ok && rm file"):
            with self.subTest(target="outside", tail=tail):
                self.assertEqual(self.invoke(f"cd .. && {tail}", cwd=str(self.repo)), "")
            with self.subTest(target="inside", tail=tail):
                reason = self.assertDenied(self.invoke(f"cd sub && {tail}", cwd=str(self.root)))
                self.assertIn(str(self.repo), reason)
                self.assertIn("git rm", reason)

    def test_unsupported_operators_deny_inside_and_outside(self):
        for command, cwd in (
            ("rm file || echo ok", self.root),
            ("rm file || echo ok", self.repo),
            ("rm file | cat", self.root),
            ("rm file | cat", self.repo),
            ("cd sub || exit; rm file", self.root),
            ("cd .. || exit; rm file", self.repo),
        ):
            with self.subTest(command=command, cwd=cwd):
                reason = self.assertDenied(self.invoke(command, cwd=str(cwd)))
                self.assertEqual(reason, self.unsupported_reason)

    def test_apostrophe_cannot_hide_later_rm(self):
        for command in (
            "cat <<EOF\nit's\nEOF\nrm file\necho 'done'",
            r"echo $'it\'s'; rm file; echo 'done'",
        ):
            with self.subTest(command=command):
                output = self.invoke(command, cwd=str(self.repo))
                self.assertEqual(self.assertDenied(output), self.unsupported_reason)

    def test_eval_cd_before_rm_requires_rewrite(self):
        output = self.invoke('eval "cd sub" && rm file', cwd=str(self.root))
        self.assertEqual(self.assertDenied(output), self.unsupported_reason)

    def test_unsupported_rm_requires_rewrite(self):
        for command in (
            "test -f file || { echo missing; exit 1; }; rm file",
            "if false; then\n  exit 1\nfi\nrm file",
            "(rm file)",
            "{ rm file; }",
            "sudo rm file",
            "env rm file",
            "stdbuf -oL rm AGENTS.md",
            "if true; then rm file; fi",
            "cat <<EOF\nrm file\nEOF",
            "while true; do rm file; done",
            "rm file &",
            "rm 'file",
            "xargs rm file",
            "command rm file",
            "exec rm file",
            "find . -exec rm {} \\;",
            "sh -c rm file",
        ):
            with self.subTest(command=command):
                reason = self.assertDenied(self.invoke(command, cwd=str(self.repo)))
                self.assertEqual(reason, self.unsupported_reason)

        for command, cwd in (
            ("cd sub; rm file", self.root),
            ("cd -- .. && rm file", self.repo),
            ("cd -- sub && rm file", self.root),
        ):
            with self.subTest(command=command):
                reason = self.assertDenied(self.invoke(command, cwd=str(cwd)))
                self.assertEqual(reason, self.unsupported_reason)

    def test_other_command_runners_require_rewrite(self):
        for command in (
            "flock lock rm file",
            "ionice -c3 rm file",
            "chroot / rm file",
            "coproc rm file",
            "git submodule foreach rm file",
        ):
            with self.subTest(command=command):
                reason = self.assertDenied(self.invoke(command, cwd=str(self.repo)))
                self.assertEqual(reason, self.unsupported_reason)

    def test_other_directory_changes_require_rewrite(self):
        for command in (
            "pushd sub && rm file",
            "echo ok && cd sub && rm file",
            "cd sub && cd .. && rm file",
            "cd - && rm file",
        ):
            with self.subTest(command=command):
                reason = self.assertDenied(self.invoke(command, cwd=str(self.root)))
                self.assertEqual(reason, self.unsupported_reason)

    def test_rm_command_word_variants_are_denied(self):
        for command in (
            "/usr/local/bin/rm file",
            "LC_ALL=C rm file",
            "echo ok && \\\n  rm file",
        ):
            with self.subTest(command=command):
                self.assertDenied(self.invoke(command, cwd=str(self.repo)))

    def test_trailing_backslash_does_not_hide_next_line_rm(self):
        for command in ("echo ok # note \\\nrm file", "echo a\\\\\nrm file"):
            with self.subTest(command=command):
                self.assertDenied(self.invoke(command, cwd=str(self.repo)))

    def test_shell_expansion_cannot_hide_worktree_target(self):
        for command in (
            "rm */file",
            "rm $PWD/sub/file",
            "rm {sub,other}/file",
            "cd $PWD/sub && rm file",
            "echo $(rm sub/file)",
        ):
            with self.subTest(command=command):
                self.assertDenied(self.invoke(command, cwd=str(self.root)))

    def test_abbreviated_rm_option_does_not_hide_target(self):
        self.assertDenied(self.invoke("rm --recurs sub", cwd=str(self.root)))

    def test_taskset_rm_requires_rewrite(self):
        output = self.invoke("taskset -c 0 rm file", cwd=str(self.repo))
        self.assertEqual(self.assertDenied(output), self.unsupported_reason)

    def test_process_attribute_runners_require_rewrite(self):
        for command in (
            "setarch x86_64 rm file",
            "unshare -r rm file",
            "prlimit --nofile=64 rm file",
            "chrt -o 0 rm file",
        ):
            with self.subTest(command=command):
                output = self.invoke(command, cwd=str(self.repo))
                self.assertEqual(self.assertDenied(output), self.unsupported_reason)

    def test_git_bisect_run_rm_requires_rewrite(self):
        output = self.invoke("git bisect run rm file", cwd=str(self.repo))
        self.assertEqual(self.assertDenied(output), self.unsupported_reason)

    def test_quoted_git_running_rm_requires_rewrite(self):
        for command in (
            '"git" submodule foreach rm file',
            "'git' submodule foreach rm file",
            '"/usr/bin/git" submodule foreach rm file',
            '"git" bisect run rm file',
        ):
            with self.subTest(command=command):
                output = self.invoke(command, cwd=str(self.repo))
                self.assertEqual(self.assertDenied(output), self.unsupported_reason)

    def test_git_rm_submodule_foreach_paths_are_ignored(self):
        output = self.invoke("git rm -- submodule foreach", cwd=str(self.repo))
        self.assertEqual(output, "")

    def test_rm_after_failed_cd_chain_requires_rewrite(self):
        for separator in (";", "\n"):
            with self.subTest(separator=separator):
                command = f"cd ../missing && echo ok{separator} rm file"
                output = self.invoke(command, cwd=str(self.repo))
                self.assertEqual(self.assertDenied(output), self.unsupported_reason)

    def test_rm_requires_allowlisted_command_and_plain_spelling(self):
        for command in (
            "strace rm file",
            "fictional_runner_822 rm file",
            '"rm" file',
            r"\rm file",
            "r''m file",
            "r\\\nm file",
        ):
            with self.subTest(command=command):
                output = self.invoke(command, cwd=str(self.repo))
                self.assertEqual(self.assertDenied(output), self.unsupported_reason)

    def test_rm_in_parameter_default_requires_rewrite(self):
        for command in ("${RM:-rm} AGENTS.md", "${RM-rm} -f file"):
            with self.subTest(command=command):
                output = self.invoke(command, cwd=str(self.repo))
                self.assertEqual(self.assertDenied(output), self.unsupported_reason)

    def test_rm_after_escaped_newline_requires_rewrite(self):
        for command in (r'printf "ok\nrm file\n" | sh', r"bash -c $'ok\nrm file'"):
            with self.subTest(command=command):
                output = self.invoke(command, cwd=str(self.repo))
                self.assertEqual(self.assertDenied(output), self.unsupported_reason)

    def test_quotes_cannot_hide_rm(self):
        for command in (
            'bash -c "rm file"',
            "sudo sh -c 'rm file'",
            'fictional_runner_822 "rm file"',
            '"/bin/rm" file',
            "/bin/r''m file",
        ):
            with self.subTest(command=command):
                output = self.invoke(command, cwd=str(self.repo))
                self.assertEqual(self.assertDenied(output), self.unsupported_reason)

    def test_unlisted_segment_next_to_rm_requires_rewrite(self):
        for command in (
            "source enter.sh && rm file",
            ". ./enter.sh && rm file",
            "fictional_runner_822 && rm file",
            "rm file; fictional_runner_822",
            "A=1 && rm file",
        ):
            with self.subTest(command=command):
                output = self.invoke(command, cwd=str(self.root))
                self.assertEqual(self.assertDenied(output), self.unsupported_reason)

    def test_leading_cd_requires_and_separators_after_rm(self):
        for separator in ("; ", "\n"):
            with self.subTest(separator=separator):
                command = f"cd .. && rm file{separator}echo ok"
                output = self.invoke(command, cwd=str(self.repo))
                self.assertEqual(self.assertDenied(output), self.unsupported_reason)

    def test_rm_argument_of_other_commands_requires_rewrite(self):
        for command in (
            "git log -- rm",
            "git -c a.b=c rm file",
            "git --no-pager rm file",
            "mkdir rm",
            "touch rm",
            "test -f rm",
            "true rm",
        ):
            with self.subTest(command=command):
                output = self.invoke(command, cwd=str(self.repo))
                self.assertEqual(self.assertDenied(output), self.unsupported_reason)

    def test_special_characters_with_allowed_command_require_rewrite(self):
        for command in (
            'rm "file"',
            "rm 'file'",
            r"rm f\ile",
            "rm file # note",
            "echo rm > log",
        ):
            with self.subTest(command=command):
                output = self.invoke(command, cwd=str(self.root))
                self.assertEqual(self.assertDenied(output), self.unsupported_reason)

    def test_allowed_commands_with_rm_are_silent(self):
        for command in ("git -C . rm file", f"mkdir a && rm {self.root / 'file'}"):
            with self.subTest(command=command):
                self.assertEqual(self.invoke(command, cwd=str(self.repo)), "")

    def test_listed_programs_and_outside_rm_are_silent(self):
        for command, cwd in (
            ("echo rm file", self.repo),
            ("printf rm", self.repo),
            ("cat rm", self.repo),
            ("ls /bin/rm", self.repo),
            ("head rm", self.repo),
            ("tail rm", self.repo),
            ("wc rm", self.repo),
            ("git status && test -f ../file && rm ../file", self.repo),
            ("touch a; true; rm ../file", self.repo),
            ("ls\nwc a\nrm ../file", self.repo),
            ("/bin/rm ../file", self.repo),
            ("cd sub && git rm file", self.root),
            ("cd sub && grep rm file", self.root),
        ):
            with self.subTest(command=command):
                self.assertEqual(self.invoke(command, cwd=str(cwd)), "")

    def test_words_resembling_rm_are_ignored(self):
        for command in ("rmdir a", "sudo rmdir 'a' | cat"):
            with self.subTest(command=command):
                self.assertEqual(self.invoke(command, cwd=str(self.repo)), "")

    def test_operators_touching_rm_do_not_hide_it(self):
        for command in ("echo ok;rm file", "echo ok&&rm file", "echo ok|rm file"):
            with self.subTest(command=command):
                self.assertDenied(self.invoke(command, cwd=str(self.repo)))

    def test_allowed_segment_does_not_excuse_later_rm(self):
        for command in ("git rm other && rm file", "grep rm file; rm file"):
            with self.subTest(command=command):
                reason = self.assertDenied(self.invoke(command, cwd=str(self.repo)))
                self.assertIn(str(self.repo), reason)

    def test_tilde_cannot_hide_worktree_target(self):
        entry = Path(__file__).resolve().parents[1] / "hooks" / "gh_explicit_account.py"
        for command in ("rm ~/sub/file", "cd ~/sub && rm file"):
            with self.subTest(command=command):
                call = {"name": "run_command", "args": {"CommandLine": command}}
                result = subprocess.run(
                    [sys.executable, "-I", entry, "--agy"], cwd=self.root,
                    input=json.dumps({"cwd": str(self.root), "toolCall": call}), text=True,
                    capture_output=True, timeout=10, env={"HOME": str(self.root)},
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertDenied(result.stdout)

    def test_backticks_and_globs_with_rm_require_rewrite(self):
        for command, cwd in (
            ("echo `rm file`", self.repo),
            ("rm su?/file", self.root),
            ("rm [s]ub/file", self.root),
        ):
            with self.subTest(command=command):
                output = self.invoke(command, cwd=str(cwd))
                self.assertEqual(self.assertDenied(output), self.unsupported_reason)

    def test_rm_as_data_is_ignored(self):
        for command in ("grep rm file", "git rm file", "echo form"):
            with self.subTest(command=command):
                self.assertEqual(self.invoke(command, cwd=str(self.repo)), "")

    def test_rm_outside_allowed_syntax_requires_rewrite(self):
        for command in (
            "echo 'ok && rm file'",
            "echo 'rm'",
            "LC_ALL=C git rm file",
            'LC_ALL=C "git" rm file',
            "git rm file | cat",
            "if true; then git rm file; fi",
            "if git rm file; then echo ok; fi",
            "while true; do git rm file; done",
            "{ git rm file; }",
            "! git rm file",
        ):
            with self.subTest(command=command):
                output = self.invoke(command, cwd=str(self.repo))
                self.assertEqual(self.assertDenied(output), self.unsupported_reason)

    def test_pipeline_with_rm_before_dot_requires_rewrite(self):
        for command in ("cat rm.txt | cat", "ls a/rm/b | cat"):
            with self.subTest(command=command):
                output = self.invoke(command, cwd=str(self.repo))
                self.assertEqual(self.assertDenied(output), self.unsupported_reason)

    def test_rm_option_does_not_count_as_rm_or_hide_it(self):
        for command in ("docker run --rm=true image | cat", "docker run image --rm"):
            with self.subTest(command=command):
                self.assertEqual(self.invoke(command, cwd=str(self.repo)), "")
        with self.subTest(command="docker run --rm image rm file"):
            output = self.invoke("docker run --rm image rm file", cwd=str(self.repo))
            self.assertEqual(self.assertDenied(output), self.unsupported_reason)

    def test_complex_commands_without_rm_are_ignored(self):
        for command in (
            "if true; then echo ok; fi",
            "(echo ok) || exit 1",
            "cat <<EOF\nok\nEOF",
            "sudo ls | cat",
            "echo 'ok",
            "docker run --rm image | cat",
            "echo 'ok' | cat",
        ):
            with self.subTest(command=command):
                self.assertEqual(self.invoke(command, cwd=str(self.repo)), "")

    def test_newline_separated_rm_uses_cwd(self):
        command = "echo ok\nrm file"
        with self.subTest(target="outside"):
            self.assertEqual(self.invoke(command, cwd=str(self.root)), "")
        with self.subTest(target="inside"):
            reason = self.assertDenied(self.invoke(command, cwd=str(self.repo)))
            self.assertIn(str(self.repo), reason)
            self.assertIn("git rm", reason)

    def test_rm_with_redirection_requires_rewrite(self):
        for redirection in ("2>/dev/null", ">/dev/null 2>&1", "> log"):
            with self.subTest(target="outside", redirection=redirection):
                output = self.invoke(f"rm ../file {redirection}", cwd=str(self.repo))
                self.assertEqual(self.assertDenied(output), self.unsupported_reason)
            with self.subTest(target="inside", redirection=redirection):
                reason = self.assertDenied(self.invoke(f"rm file {redirection}", cwd=str(self.repo)))
                self.assertEqual(reason, self.unsupported_reason)
        with self.subTest(target="outside without cwd"):
            command = shlex.join(["rm", str(self.root / "file")]) + " 2>/dev/null"
            self.assertEqual(self.assertDenied(self.invoke(command)), self.unsupported_reason)

    def test_agent_flag_keeps_worktree_decision(self):
        entry = Path(__file__).resolve().parents[1] / "hooks" / "gh_explicit_account.py"

        def invoke(command, cwd):
            call = {"name": "run_command", "args": {"CommandLine": command}}
            result = subprocess.run(
                [sys.executable, "-I", entry, "--agy"], cwd=self.root,
                input=json.dumps({"cwd": str(cwd), "toolCall": call}), text=True,
                capture_output=True, timeout=10, env={"HERDR_TRACKS_AGENT": "1"},
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            return result.stdout

        for command, cwd in (("rm file", self.root), ("cd .. && rm file", self.repo)):
            with self.subTest(target="outside", command=command):
                self.assertEqual(invoke(command, cwd), "")
        for command, cwd in (("rm file", self.repo), ("cd sub && rm file", self.root)):
            with self.subTest(target="inside", command=command):
                reason = self.assertDenied(invoke(command, cwd))
                self.assertIn(str(self.repo), reason)
                self.assertIn("git rm", reason)
