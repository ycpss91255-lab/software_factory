import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


POLICY = Path(__file__).resolve().parents[1] / "shared" / "policy.py"


class ReadOnlyCommands(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name) / "worktree" / "806" / "repo"
        self.root.mkdir(parents=True)
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)

    def verdict(self, command):
        result = subprocess.run(
            [sys.executable, "-I", POLICY, "check-command", "--role", "reviewer",
             "--cwd", self.root, "--worktree", self.root, command],
            capture_output=True, text=True,
        )
        return result.stdout.strip(), result.returncode

    def assertBlocked(self, command):
        self.assertIn(self.verdict(command), (("deny", 2), ("uncovered", 3)), command)

    def test_node_only_runs_repo_tests(self):
        tests = self.root / "tests"
        tests.mkdir()
        (tests / "sample.test.js").touch()
        (self.root / "app.js").touch()
        (self.root.parent / "outside.test.js").touch()
        self.assertEqual(self.verdict("node tests/sample.test.js"), ("allow", 0))
        for args in (
            "-e '1'", "-e1", "--eval=1", "-p 1", "-p1", "--print=1",
            "-r ./app.js tests/sample.test.js", "-r./app.js tests/sample.test.js",
            "--import=./app.js tests/sample.test.js", "", "-", "< app.js",
            "app.js", "../outside.test.js",
        ):
            with self.subTest(args=args):
                self.assertBlocked(f"node {args}".strip())

    def test_node_rejects_test_symlink_outside_repo(self):
        tests = self.root / "tests"
        tests.mkdir()
        outside = self.root.parent / "outside.test.js"
        outside.touch()
        (tests / "linked.test.js").symlink_to(outside)
        self.assertBlocked("node tests/linked.test.js")

    def test_node_rejects_separated_and_inherited_code_options(self):
        tests = self.root / "tests"
        tests.mkdir()
        (tests / "sample.test.js").touch()
        (self.root / "app.js").touch()
        self.assertEqual(self.verdict("node tests/sample.test.js"), ("allow", 0))
        for command in (
            "node --eval 1",
            "node --print 1",
            "node -pe 1",
            "node --require ./app.js tests/sample.test.js",
            "node --require=./app.js tests/sample.test.js",
            "node --import ./app.js tests/sample.test.js",
            "node -- app.js",
            "echo 1 | node",
            "NODE_OPTIONS=--require=./app.js node tests/sample.test.js",
        ):
            with self.subTest(command=command):
                self.assertBlocked(command)

    def test_repo_commands_allow_stderr_in_tail_pipeline(self):
        url = "https://example.invalid/x.git"
        subprocess.run(["git", "remote", "add", "origin", url], cwd=self.root, check=True)
        tests = self.root / "tests"
        tests.mkdir()
        (tests / "sample.test.js").touch()
        for command in ("node tests/sample.test.js", "git fetch origin", "git ls-remote origin"):
            with self.subTest(command=command):
                self.assertEqual(self.verdict(f"{command} | tail -n 5"), ("allow", 0))
                self.assertEqual(self.verdict(f"{command} 2>&1 | tail -n 5"), ("allow", 0))

    def test_stderr_merge_only_accepted_after_allowed_command(self):
        url = "https://example.invalid/x.git"
        subprocess.run(["git", "remote", "add", "origin", url], cwd=self.root, check=True)
        tests = self.root / "tests"
        tests.mkdir()
        (tests / "sample.test.js").touch()
        (self.root / "app.js").touch()
        for command in ("node tests/sample.test.js", "git fetch origin", "git ls-remote origin"):
            with self.subTest(command=command):
                self.assertEqual(self.verdict(command), ("allow", 0))
                self.assertEqual(self.verdict(f"{command} 2>&1"), ("allow", 0))
        for command in (
            "node -e 1 2>&1 | tail -n 5",
            "node 2>&1 -e 1",
            "node app.js 2>&1 | tail -n 5",
            "node tests/sample.test.js 2>&1 < app.js",
            f"git fetch {url} 2>&1 | tail -n 5",
            f"git ls-remote {url} 2>&1 | tail -n 5",
            f"git fetch 2>&1 {url}",
            "git fetch origin 2>&1 --upload-pack=other",
            "git ls-remote origin 2>&1 --upload-pack=other",
        ):
            with self.subTest(command=command):
                self.assertBlocked(command)

    def test_git_requires_configured_remote_names(self):
        url = "https://example.invalid/x.git"
        for remote in ("origin", "upstream"):
            subprocess.run(["git", "remote", "add", remote, url], cwd=self.root, check=True)
        for action in ("fetch", "ls-remote"):
            for remote in ("origin", "upstream"):
                command = f"git {action} {remote}"
                with self.subTest(command=command):
                    self.assertEqual(self.verdict(command), ("allow", 0))
            for command in (
                f"git {action} {url}",
                f"git {action} ../other",
                f"git {action} unknown",
                f"git -c remote.origin.url=https://other.invalid/r {action} origin",
                f"git -cremote.origin.url=https://other.invalid/r {action} origin",
                f"git {action} --upload-pack=other origin",
                f"git {action} --upload-pack other origin",
            ):
                with self.subTest(command=command):
                    self.assertBlocked(command)

    def test_git_rejects_reordered_and_alternate_transport_options(self):
        url = "https://example.invalid/x.git"
        subprocess.run(["git", "remote", "add", "origin", url], cwd=self.root, check=True)
        for command in (
            "git fetch -q origin",
            "git fetch origin main",
            "git ls-remote --heads origin main",
        ):
            with self.subTest(command=command):
                self.assertEqual(self.verdict(command), ("allow", 0))
        for command in (
            f"git fetch -q {url}",
            f"git fetch -- {url}",
            f"git ls-remote --heads {url}",
            "git fetch git@example.invalid:x.git",
            "git fetch origin --upload-pack=other",
            "git fetch --upload-pac=other origin",
            "git ls-remote --exec=other origin",
            "git ls-remote --exec other origin",
            "GIT_SSH_COMMAND=other git fetch origin",
        ):
            with self.subTest(command=command):
                self.assertBlocked(command)

    def test_git_remote_listing_cannot_change_remotes(self):
        self.assertEqual(self.verdict("git remote -v"), ("allow", 0))
        for command in (
            "git remote -v add other https://other.invalid/r",
            "git remote -v set-url origin https://other.invalid/r",
        ):
            with self.subTest(command=command):
                self.assertBlocked(command)

    def test_git_remote_listing_allows_merged_stderr(self):
        self.assertEqual(self.verdict("git remote -v | tail -n 5"), ("allow", 0))
        for command in ("git remote -v 2>&1", "git remote -v 2>&1 | tail -n 5"):
            with self.subTest(command=command):
                self.assertEqual(self.verdict(command), ("allow", 0))
        for command in (
            "git remote -v add other https://other.invalid/r 2>&1 | tail -n 5",
            "git remote -v 2>&1 add other https://other.invalid/r",
        ):
            with self.subTest(command=command):
                self.assertBlocked(command)

    def verdict_as(self, role, command, cwd=None):
        result = subprocess.run(
            [sys.executable, "-I", POLICY, "check-command", "--role", role,
             "--cwd", cwd or self.root, "--worktree", self.root,
             "--box", self.root.parents[2] / ".box", command],
            capture_output=True, text=True,
        )
        return result.stdout.strip(), result.returncode

    def test_other_read_only_roles_have_same_limits(self):
        url = "https://example.invalid/x.git"
        subprocess.run(["git", "remote", "add", "origin", url], cwd=self.root, check=True)
        tests = self.root / "tests"
        tests.mkdir()
        (tests / "sample.test.js").touch()
        for role in ("tester", "researcher"):
            for command in ("node tests/sample.test.js", "git fetch origin", "git ls-remote origin"):
                with self.subTest(role=role, command=command):
                    self.assertEqual(self.verdict_as(role, command), ("allow", 0))
            for command in ("node -e 1", f"git fetch {url}", f"git ls-remote {url}"):
                with self.subTest(role=role, command=command):
                    self.assertIn(self.verdict_as(role, command), (("deny", 2), ("uncovered", 3)))

    def test_git_checks_remote_names_against_repo_config(self):
        url = "https://example.invalid/x.git"
        subprocess.run(["git", "remote", "add", "mirror", url], cwd=self.root, check=True)
        for action in ("fetch", "ls-remote"):
            with self.subTest(action=action, remote="mirror"):
                self.assertEqual(self.verdict(f"git {action} mirror"), ("allow", 0))
            for remote in ("origin", "upstream"):
                with self.subTest(action=action, remote=remote):
                    self.assertBlocked(f"git {action} {remote}")

    def test_git_option_values_do_not_count_as_remote(self):
        url = "https://example.invalid/x.git"
        subprocess.run(["git", "remote", "add", "origin", url], cwd=self.root, check=True)
        for action in ("fetch", "ls-remote"):
            with self.subTest(action=action):
                self.assertEqual(self.verdict(f"git {action} origin"), ("allow", 0))
            for option in ("-o", "--server-option"):
                command = f"git {action} {option} origin {url}"
                with self.subTest(command=command):
                    self.assertBlocked(command)

    def test_git_environment_cannot_replace_repo_or_transport(self):
        url = "https://example.invalid/x.git"
        subprocess.run(["git", "remote", "add", "origin", url], cwd=self.root, check=True)
        for action in ("fetch", "ls-remote"):
            with self.subTest(action=action):
                self.assertEqual(self.verdict(f"git {action} origin"), ("allow", 0))
            for setting in ("GIT_DIR=../other/.git", "GIT_SSH=./other"):
                command = f"{setting} git {action} origin"
                with self.subTest(command=command):
                    self.assertBlocked(command)

    def test_node_resolves_test_path_from_actual_directory(self):
        box = self.root.parents[2] / ".box"
        for base in (self.root, self.root.parent, box):
            (base / "tests").mkdir(parents=True)
            (base / "tests" / "sample.test.js").touch()
        (self.root / "app.js").touch()
        (self.root.parent / "outside.test.js").touch()
        run = "node tests/sample.test.js"
        for command in (run, f"cd {self.root} && {run}"):
            with self.subTest(command=command):
                self.assertEqual(self.verdict_as("reviewer", command), ("allow", 0))
        for name, command, cwd in (
            ("parent segment to app", "node tests/../app.js", self.root),
            ("parent segment outside", "node tests/../../outside.test.js", self.root),
            ("cwd outside", run, self.root.parent),
            ("cd outside", f"cd {box} && {run}", self.root),
        ):
            with self.subTest(name=name):
                self.assertIn(self.verdict_as("reviewer", command, cwd), (("deny", 2), ("uncovered", 3)))

    def test_node_rejects_other_program_entry_points(self):
        tests = self.root / "tests"
        tests.mkdir()
        (tests / "sample.test.js").touch()
        (self.root / "app.js").touch()
        self.assertEqual(self.verdict("node tests/sample.test.js"), ("allow", 0))
        for command in (
            "node --experimental-loader=./app.js tests/sample.test.js",
            "node --env-file=app.env tests/sample.test.js",
            "node --test --test-global-setup=./app.js tests/sample.test.js",
            "node --test --test-reporter=./app.js tests/sample.test.js",
            "node --run build",
            "node -i",
            "node <<< 1",
            "node <<'EOF'\n1\nEOF",
            "node <(echo 1)",
            'node "-e" 1',
        ):
            with self.subTest(command=command):
                self.assertBlocked(command)
