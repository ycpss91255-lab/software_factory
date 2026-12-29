import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import _paths  # noqa: F401


HOOK = Path(__file__).resolve().parents[1] / "hooks" / "rm_guard.py"


class RmGuardTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.tree = self.root / "repo"
        subprocess.run(["git", "init", "-q", self.tree], check=True)
        (self.tree / "protected").touch()
        (self.root / "scratch").touch()
        (self.root / "two words").touch()

    def run_with_path_api(self, command, missing):
        launcher = """
import os
import pathlib
import runpy
import sys
import types

path = types.ModuleType(os.path.__name__)
vars(path).update(vars(os.path))
vars(path).pop(sys.argv[2], None)
os.path = sys.modules["os.path"] = path
runpy.run_path(sys.argv[1], run_name="__main__")
"""
        data = {"tool_name": "Bash", "cwd": str(self.root), "tool_input": {"command": command}}
        return subprocess.run(
            [sys.executable, "-I", "-c", launcher, HOOK, missing],
            cwd=self.root, input=json.dumps(data), capture_output=True, text=True, timeout=10,
        )

    def test_rm_decisions_without_allow_missing(self):
        (self.tree / "sub").mkdir()
        (self.root / "alias").symlink_to(self.tree / "sub", target_is_directory=True)
        (self.root / "broken").symlink_to("repo/gone")
        (self.root / "loop").symlink_to("loop")
        for command, expected in (
            ("rm repo/protected", "ask"),
            ("rm scratch", "allow"),
            ("rm missing", "allow"),
            ("rm alias/../protected", "ask"),
            ("rm -rf alias/", "ask"),
            ("rm broken", "ask"),
            ("rm loop/file", None),
        ):
            for missing in ("", "ALLOW_MISSING"):
                with self.subTest(command=command, missing=missing):
                    result = self.run_with_path_api(command, missing)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    if expected is None:
                        self.assertEqual(result.stdout.strip(), "")
                    else:
                        self.assertTrue(result.stdout.strip(), result.stderr)
                        reply = json.loads(result.stdout)["hookSpecificOutput"]
                        self.assertEqual(reply["permissionDecision"], expected)

    def test_only_missing_components_are_tolerated_before_parent_reference(self):
        (self.tree / "sub").mkdir()
        (self.root / "alias").symlink_to(self.tree / "sub", target_is_directory=True)
        (self.root / "loop").symlink_to("loop")
        for command, expected in (
            ("rm gone/../alias/../protected", "ask"),
            ("rm repo/gone", "ask"),
            ("rm loop/../scratch", None),
            ("rm gone/../loop/../scratch", None),
        ):
            for missing in ("", "ALLOW_MISSING"):
                with self.subTest(command=command, missing=missing):
                    result = self.run_with_path_api(command, missing)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    output = result.stdout.strip()
                    actual = json.loads(output)["hookSpecificOutput"]["permissionDecision"] if output else None
                    self.assertEqual(actual, expected, result.stderr)

    def test_symlink_target_with_trailing_slash_requires_directory(self):
        (self.root / "tofile").symlink_to("scratch/")
        for missing in ("", "ALLOW_MISSING"):
            with self.subTest(missing=missing):
                result = self.run_with_path_api("rm gone/../tofile/", missing)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stderr, "")
                self.assertEqual(result.stdout, "")

    def test_directory_requirement_in_link_content_applies_wherever_the_link_appears(self):
        (self.root / "plain").mkdir()
        for name, content in (
            ("tofile", "scratch/"),
            ("dotfile", "scratch/."),
            ("viagone", "gone/../scratch/"),
            ("insidefile", "repo/protected/"),
            ("todir", "plain/"),
            ("totree", "repo/."),
            ("toabsent", "absent/"),
        ):
            os.symlink(content, self.root / name)
        for command, expected in (
            ("rm gone/../tofile", None),
            ("rm gone/../dotfile", None),
            ("rm viagone", None),
            ("rm gone/../insidefile", None),
            ("rm gone/../todir", "allow"),
            ("rm gone/../totree", "ask"),
            ("rm gone/../toabsent", "allow"),
        ):
            for missing in ("", "ALLOW_MISSING"):
                with self.subTest(command=command, missing=missing):
                    result = self.run_with_path_api(command, missing)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stderr, "")
                    output = result.stdout.strip()
                    actual = json.loads(output)["hookSpecificOutput"]["permissionDecision"] if output else None
                    self.assertEqual(actual, expected)

    def test_missing_path_function_reports_to_stderr(self):
        result = self.run_with_path_api("rm scratch", "realpath")
        self.assertEqual(result.stdout.strip(), "")
        self.assertIn("realpath", result.stderr)

    def hook(self, command):
        data = {"tool_name": "Bash", "cwd": str(self.root), "tool_input": {"command": command}}
        result = subprocess.run(
            [sys.executable, "-I", HOOK], cwd=self.root, input=json.dumps(data),
            capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def decision(self, command, expected):
        output = self.hook(command)
        self.assertTrue(output, command)
        reply = json.loads(output)["hookSpecificOutput"]
        self.assertEqual(reply["hookEventName"], "PreToolUse")
        self.assertEqual(reply["permissionDecision"], expected)
        return reply

    def test_allow_all_outside(self):
        for command in ("rm scratch", "rm -f -- scratch 'two words'"):
            with self.subTest(command=command):
                self.decision(command, "allow")

    def test_missing_outside_leaf_does_not_interrupt_target_checks(self):
        self.decision("rm -f missing", "allow")

    def test_missing_outside_leaf_before_inside_target(self):
        reason = self.decision("rm -f missing repo/protected", "ask")["permissionDecisionReason"]
        self.assertIn("protected", reason)
        self.assertIn(str(self.tree), reason)

    def test_ask_for_any_target_inside(self):
        (self.root / "alias").symlink_to(self.tree, target_is_directory=True)
        (self.root / "sub").mkdir()
        for command in (
            "rm repo/protected",
            "rm scratch repo/protected",
            "rm -rf sub/../repo/protected",
            "rm alias/protected",
        ):
            with self.subTest(command=command):
                reason = self.decision(command, "ask")["permissionDecisionReason"]
                self.assertIn("protected", reason)
                self.assertIn(str(self.tree), reason)

    def test_ask_inside_with_interactive_never(self):
        reason = self.decision("rm --interactive=never repo/protected", "ask")["permissionDecisionReason"]
        self.assertIn("protected", reason)
        self.assertIn(str(self.tree), reason)

    def test_silent_without_a_clear_rm_decision(self):
        for command in (
            'rm "$UNRESOLVED_RM_TARGET"',
            "rm scratch && cd $(choose_dir) && rm protected",
            "cat <<EOF\nrm scratch\nEOF",
            "find repo -name protected -delete",
            "echo rm scratch",
        ):
            with self.subTest(command=command):
                self.assertEqual(self.hook(command), "")

    def test_ask_for_work_tree_root_and_git_dir(self):
        for command in ("rm -rf repo", "rm -rf repo/", "rm -rf repo/.git"):
            with self.subTest(command=command):
                reason = self.decision(command, "ask")["permissionDecisionReason"]
                self.assertIn(str(self.tree), reason)

    def test_ask_for_link_stored_inside_tree(self):
        (self.tree / "outlink").symlink_to(self.root / "scratch")
        reason = self.decision("rm repo/outlink", "ask")["permissionDecisionReason"]
        self.assertIn("outlink", reason)
        self.assertIn(str(self.tree), reason)

    def test_ask_inside_linked_worktree(self):
        env = {
            "PATH": os.environ["PATH"],
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "tester",
            "GIT_AUTHOR_EMAIL": "tester@example.invalid",
            "GIT_COMMITTER_NAME": "tester",
            "GIT_COMMITTER_EMAIL": "tester@example.invalid",
        }
        linked = self.root / "linked"
        for args in (["commit", "-q", "--allow-empty", "-m", "base"], ["worktree", "add", "-q", linked]):
            subprocess.run(["git", "-C", self.tree, *args], env=env, check=True)
        (linked / "tracked").touch()
        for command in ("rm linked/tracked", "rm -rf linked"):
            with self.subTest(command=command):
                reason = self.decision(command, "ask")["permissionDecisionReason"]
                self.assertIn(str(linked), reason)

    def reply_from(self, cwd, command):
        data = {"tool_name": "Bash", "cwd": str(cwd), "tool_input": {"command": command}}
        result = subprocess.run(
            [sys.executable, "-I", HOOK], cwd=self.root, input=json.dumps(data),
            capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        output = result.stdout.strip()
        return json.loads(output)["hookSpecificOutput"]["permissionDecision"] if output else None

    def test_resolves_targets_from_input_cwd_and_absolute_paths(self):
        for cwd, command, expected in (
            (self.tree, "rm protected", "ask"),
            (self.tree, "rm -rf .", "ask"),
            (self.tree, f"rm '{self.root / 'scratch'}'", "allow"),
            (self.root, f"rm '{self.tree / 'protected'}'", "ask"),
        ):
            with self.subTest(cwd=cwd, command=command):
                self.assertEqual(self.reply_from(cwd, command), expected)

    def test_never_allow_bypass_forms_reaching_inside_tree(self):
        for cwd, command in (
            (self.root, "bash -c 'rm repo/protected'"),
            (self.root, "/bin/rm repo/protected"),
            (self.root, 'r"m" repo/protected'),
            (self.root, "printf 'repo/protected' | xargs rm"),
            (self.root, "rm repo/*"),
            (self.root, "cd repo && rm protected"),
            (self.root, "rm scratch; rm repo/protected"),
            (self.root, "rm scratch\nrm repo/protected"),
            (self.tree, 'cd "$UNRESOLVED_RM_DIR" && rm -rf protected'),
        ):
            with self.subTest(cwd=cwd, command=command):
                self.assertNotEqual(self.reply_from(cwd, command), "allow")

    def test_never_allow_parent_directory_holding_work_tree(self):
        nested = self.root / "group" / "nested"
        subprocess.run(["git", "init", "-q", nested], check=True)
        self.assertNotEqual(self.reply_from(self.root, "rm -rf group"), "allow")

    def test_trailing_slash_on_link_to_parent_of_work_tree(self):
        group = self.root / "group"
        nested = group / "nested"
        subprocess.run(["git", "init", "-q", nested], check=True)
        (self.root / "link").symlink_to(group, target_is_directory=True)
        self.decision("rm -rf link", "allow")
        for command in ("rm -rf link/", "rm -rf -- link/"):
            with self.subTest(command=command):
                reason = self.decision(command, "ask")["permissionDecisionReason"]
                self.assertIn("link", reason)
                self.assertIn(str(nested), reason)

    def test_trailing_slash_follows_link_chain_and_checks_every_target(self):
        nested = self.root / "group" / "nested"
        subprocess.run(["git", "init", "-q", nested], check=True)
        (self.root / "plain").mkdir()
        (self.root / "link").symlink_to("group", target_is_directory=True)
        (self.root / "chain").symlink_to("link", target_is_directory=True)
        (self.root / "plink").symlink_to("plain", target_is_directory=True)
        self.decision("rm -rf plink/", "allow")
        for command, name in (
            ("rm -rf chain/", "chain"),
            ("rm -rf link//", "link"),
            ("rm -rf scratch link/", "link"),
        ):
            with self.subTest(command=command):
                reason = self.decision(command, "ask")["permissionDecisionReason"]
                self.assertIn(name, reason)
                self.assertIn(str(nested), reason)

    def test_long_options_do_not_hide_target_location(self):
        for option in (
            "--interactive=never", "--interactive=once", "--interactive=always",
            "--dir", "--one-file-system", "--no-preserve-root", "--preserve-root", "--preserve-root=all",
        ):
            for target, expected in (("scratch", "allow"), ("repo/protected", "ask")):
                with self.subTest(option=option, target=target):
                    self.assertEqual(self.reply_from(self.root, f"rm {option} {target}"), expected)

    def test_allow_outside_dangling_link_and_absent_parent(self):
        (self.root / "dangling").symlink_to(self.root / "gone")
        for command in ("rm dangling", "rm -f gone/file"):
            with self.subTest(command=command):
                self.decision(command, "allow")

    def test_silent_when_target_path_cannot_be_resolved(self):
        (self.root / "loop").symlink_to("loop")
        self.assertEqual(self.hook("rm loop/file"), "")

    def test_hash_literal_and_word_start_comment(self):
        (self.tree / "AGENTS.md").touch()
        (self.root / "notes#1").touch()
        for command in (
            'rm repo/AGENTS.md "notes#1"',
            "rm repo/AGENTS.md # 註解",
            "rm notes#1 repo/AGENTS.md",
            "rm '#notes' repo/AGENTS.md",
        ):
            with self.subTest(command=command):
                reason = self.decision(command, "ask")["permissionDecisionReason"]
                self.assertIn("AGENTS.md", reason)
                self.assertIn(str(self.tree), reason)
        for command in ('rm "notes#1"', "rm notes#1", "rm scratch # repo/AGENTS.md"):
            with self.subTest(command=command):
                self.decision(command, "allow")
        for command in (r"rm notes\#1", "rm notes#1 $file", "rm notes#1 *", "rm notes#1 && true"):
            with self.subTest(command=command):
                self.assertEqual(self.hook(command), "")

    def test_only_system_rm_commands_receive_decisions(self):
        for executable in ("rm", "/bin/rm", "/usr/bin/rm"):
            with self.subTest(executable=executable):
                self.decision(f"{executable} scratch", "allow")
                self.decision(f"{executable} repo/protected", "ask")
        for executable in ("./rm", "repo/rm", "/tmp/evil/rm"):
            for target in ("scratch", "repo/protected"):
                with self.subTest(executable=executable, target=target):
                    self.assertEqual(self.hook(f"{executable} {target}"), "")

    def test_quoted_space_before_hash_does_not_start_comment(self):
        for command in ('rm "notes #1" repo/protected', "rm 'notes # 1' repo/protected"):
            with self.subTest(command=command):
                reason = self.decision(command, "ask")["permissionDecisionReason"]
                self.assertIn("protected", reason)
                self.assertIn(str(self.tree), reason)
        for command in ('rm "notes #1"', "rm scratch #repo/protected"):
            with self.subTest(command=command):
                self.decision(command, "allow")
        self.assertEqual(self.hook("rm scratch # note\nrm repo/protected"), "")

    def test_silent_for_other_paths_ending_like_system_rm(self):
        for executable in ("/tmp/evil/bin/rm", "/tmp/evil/usr/bin/rm", "bin/rm", "usr/bin/rm"):
            with self.subTest(executable=executable):
                self.assertEqual(self.hook(f"{executable} scratch"), "")
