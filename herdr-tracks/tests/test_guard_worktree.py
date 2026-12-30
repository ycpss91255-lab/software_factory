import subprocess
import sys
import unittest
from pathlib import Path


POLICY = Path(__file__).resolve().parents[1] / "shared" / "policy.py"


class WorktreePolicyTest(unittest.TestCase):
    def test_cleanup_assignment_prefix_denied(self):
        ws = Path.cwd()
        wt = ws / "worktree/1045/guard"
        cleanup = (
            f"python3 -I {ws}/.herdr-tracks/app/use/cleanup.py --issue 1046"
            f" --pr 10 --repo o/r --gh-user u --ws {ws}"
            f" --branch fix/1046-other --prune {ws}/prune.sh --execute"
        )
        for prefix in ("HERDR_TRACKS_ROLE=coordinator", "HERDR_TRACKS_ISSUE=1046"):
            for role in ("lead", "builder"):
                with self.subTest(prefix=prefix, role=role):
                    result = subprocess.run(
                        [sys.executable, "-I", POLICY, "check-command", f"{prefix} {cleanup}",
                         "--role", role, "--cwd", wt, "--ws", ws, "--worktree", wt],
                        capture_output=True, text=True,
                    )
                    self.assertEqual(result.stdout.strip(), "deny", result.stderr)
                    self.assertEqual(result.returncode, 2)

    def test_cleanup_assignment_prefix_variants_denied(self):
        ws = Path.cwd()
        wt = ws / "worktree/1045/guard"
        cleanup = (
            f"python3 -I {ws}/.herdr-tracks/app/use/cleanup.py --issue 1046"
            f" --pr 10 --repo o/r --gh-user u --ws {ws}"
            f" --branch fix/1046-other --prune {ws}/prune.sh --execute"
        )
        variants = {
            "blank": f"HERDR_TRACKS_ISSUE= HERDR_TRACKS_AGENT= HERDR_TRACKS_ROLE= {cleanup}",
            "second": f"LANG=C HERDR_TRACKS_ROLE=coordinator {cleanup}",
            "quoted": f"HERDR_TRACKS_ROLE='coordinator' {cleanup}",
            "compound": f"git status && HERDR_TRACKS_ROLE=coordinator {cleanup}",
            "inside shell": f"bash -c 'HERDR_TRACKS_ROLE=coordinator {cleanup}'",
            "outside shell": f"HERDR_TRACKS_ROLE=coordinator bash -c '{cleanup}'",
        }
        for variant, command in variants.items():
            for role in ("lead", "builder"):
                with self.subTest(variant=variant, role=role):
                    result = subprocess.run(
                        [sys.executable, "-I", POLICY, "check-command", command,
                         "--role", role, "--cwd", wt, "--ws", ws, "--worktree", wt],
                        capture_output=True, text=True,
                    )
                    self.assertEqual(result.stdout.strip(), "deny", result.stderr)
                    self.assertEqual(result.returncode, 2)

    def test_descending_sort_query_allowed(self):
        ws = Path.cwd()
        wt = ws / "worktree/1045/guard"
        for command, expected in (
            ("git branch --sort -committerdate", "allow"),
            ("git branch --sort -committerdate --list 'fix/*'", "allow"),
            ("git branch --sort=-committerdate", "allow"),
            ("git branch --sort -committerdate -D topic", "deny"),
        ):
            for role in ("lead", "builder"):
                with self.subTest(command=command, role=role):
                    result = subprocess.run(
                        [sys.executable, "-I", POLICY, "check-command", command,
                         "--role", role, "--cwd", wt, "--ws", ws, "--worktree", wt],
                        capture_output=True, text=True,
                    )
                    self.assertEqual(result.stdout.strip(), expected, result.stderr)

    def test_direct_cleanup_denied(self):
        roles = ("builder", "lead", "coordinator", "supervisor", "admin",
                 "tester", "test_writer", "reviewer", "researcher")
        commands = (
            "git worktree remove --force ../x",
            "git worktree remove ../x",
            "git -C . worktree remove -f ../x",
            "git worktree prune",
            "LANG=C git worktree prune",
            "git status && git worktree remove -f ../x",
            "git branch -d topic",
            "git branch -D topic",
            "git -C . branch --delete --force topic",
        )
        ws = Path.cwd()
        wt = ws / "worktree/1045/guard"
        for command in commands:
            for role in roles:
                with self.subTest(command=command, role=role):
                    result = subprocess.run(
                        [sys.executable, "-I", POLICY, "check-command", command,
                         "--role", role, "--cwd", wt, "--ws", ws, "--worktree", wt],
                        capture_output=True, text=True,
                    )
                    self.assertEqual(result.stdout.strip(), "deny", result.stderr)
                    self.assertEqual(result.returncode, 2)
                    self.assertIn("cleanup.py", result.stderr)

    def test_delete_variants_denied_and_queries_allowed(self):
        ws = Path.cwd()
        wt = ws / "worktree/1045/guard"
        use = ws / ".herdr-tracks/app/use"
        cases = {
            "deny": (
                "git branch -df topic",
                "git branch -fd topic",
                "git branch -q -D topic",
                "git branch topic -D",
                "git branch --del topic",
                "LANG=C git branch -D topic",
                "LANG=C git worktree remove -f ../x",
                "git status; git branch -D topic",
                "git status || git worktree prune",
                "bash -c 'git worktree remove ../x'",
                "git -C . worktree prune",
                "git -C .. branch -D topic",
            ),
            "allow": (
                "git branch",
                "git branch -a",
                "git branch -vv",
                "git branch --show-current",
                "git branch --list 'fix/*'",
                "git worktree list",
                "grep -rn 'git worktree remove' herdr-tracks",
                f"python3 -I {use}/cleanup.py --issue 1045 --pr 10 --repo o/r --gh-user u --ws {ws}"
                f" --branch fix/1045-guard --prune {ws}/prune.sh --execute",
                f"python3 -I {use}/lead_run.py --config {ws}/sf.toml --issue 1045",
            ),
        }
        for expected, commands in cases.items():
            for command in commands:
                for role in ("builder", "lead", "coordinator"):
                    with self.subTest(command=command, role=role):
                        result = subprocess.run(
                            [sys.executable, "-I", POLICY, "check-command", command,
                             "--role", role, "--cwd", wt, "--ws", ws, "--worktree", wt],
                            capture_output=True, text=True,
                        )
                        self.assertEqual(result.stdout.strip(), expected, result.stderr)
                        if expected == "deny":
                            self.assertIn("cleanup.py", result.stderr)
