import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(__file__)
sys.path.insert(0, HERE)
import _paths  # noqa: F401
import test_lead_run  # noqa: E402

REPLAY_ROLES = (("review", "spec", "reviewer"), ("tester", "tester", "tester"), ("final_review", "final", "reviewer"))
KINDS = ("codex", "claude", "agy")


def add_dirs(argv):
    return [argv[i + 1] for i, x in enumerate(argv) if x == "--add-dir"]


def flag(argv, name):
    return argv[argv.index(name) + 1] if name in argv else None


class ReplayRoleBoxAccessTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def step(self, role, axis, kind, **kw):
        r, drive, _ = test_lead_run.make(self.tmp, **kw)
        drive.on("i7", test_lead_run.ok(test_lead_run.finding("spec")))
        r._step(f"i7-{kind}-{axis}-r1", kind, "rev", role, "t", test_lead_run.lead_run.FIND_SCHEMA)
        return r, drive.calls[-1]

    def test_replay_roles_get_only_the_box_replay_dir_as_add_dir_for_every_cli(self):
        for role, axis, _ in REPLAY_ROLES:
            for kind in KINDS:
                with self.subTest(role=role, kind=kind):
                    r, argv = self.step(role, axis, kind)
                    self.assertEqual(add_dirs(argv), [os.path.join(r.box, "replay")])
                    self.assertTrue(os.path.isdir(os.path.join(r.box, "replay")))
                    self.assertNotIn(r.box, add_dirs(argv))
                    self.assertNotIn(os.path.join(r.ws, "src", ".git"), add_dirs(argv))
                    self.assertNotIn(os.path.join(r.ws, ".box"), add_dirs(argv))
                    self.assertNotIn(r.wt_path, add_dirs(argv))

    def test_replay_dir_holds_codex_protected_metadata_dirs_for_every_cli(self):
        for role, axis, _ in REPLAY_ROLES:
            for kind in KINDS:
                with self.subTest(role=role, kind=kind):
                    r, _ = self.step(role, axis, kind)
                    replay = os.path.join(r.box, "replay")
                    for name in (".git", ".agents", ".codex", ".aws"):
                        self.assertTrue(os.path.isdir(os.path.join(replay, name)), name)

    def test_replay_dir_metadata_dirs_come_back_after_removal(self):
        r, _ = self.step("tester", "tester", "codex")
        replay = os.path.join(r.box, "replay")
        shutil.rmtree(replay)
        r2, _ = self.step("tester", "tester", "codex")
        self.assertEqual(r2.box, r.box)
        for name in (".git", ".agents", ".codex", ".aws"):
            self.assertTrue(os.path.isdir(os.path.join(replay, name)), name)

    def test_replay_roles_get_the_replay_dir_when_box_is_the_workspace_box(self):
        box = os.path.join(self.tmp, "p_ws", ".box")
        for role, axis, _ in REPLAY_ROLES:
            with self.subTest(role=role):
                r, argv = self.step(role, axis, "codex", box=box)
                self.assertEqual(add_dirs(argv), [os.path.join(box, "replay")])

    def test_claude_replay_roles_get_edit_guard_with_their_policy_role(self):
        for role, axis, guard_role in REPLAY_ROLES:
            with self.subTest(role=role):
                r, argv = self.step(role, axis, "claude")
                guard = flag(argv, "--edit-guard")
                self.assertIsNotNone(guard)
                self.assertIn("edit_scope_guard.py", guard)
                self.assertIn(f"--role {guard_role}", guard)
                self.assertIn(f"--box {r.box}", guard)
                self.assertIn(f"--agent i7-claude-{axis}-r1", guard)
                shell = flag(argv, "--shell-guard")
                self.assertIsNotNone(shell)
                g = shlex.split(shell)
                self.assertEqual(os.path.basename(g[2]), "edit_scope_guard.py")
                self.assertEqual(flag(g, "--role"), guard_role)
                self.assertNotIn(flag(g, "--role"), ("builder", "test_writer"))
                self.assertEqual(flag(g, "--role"), flag(shlex.split(guard), "--role"))
                self.assertEqual(flag(g, "--worktree"), r.wt_path)
                self.assertEqual(flag(g, "--box"), r.box)
                self.assertEqual(flag(g, "--agent"), f"i7-claude-{axis}-r1")
                self.assertEqual(flag(g, "--repo"), "o/r")

    def test_non_claude_replay_roles_get_no_shell_guard(self):
        for role, axis, _ in REPLAY_ROLES:
            for kind in ("codex", "agy"):
                with self.subTest(role=role, kind=kind):
                    self.assertNotIn("--shell-guard", self.step(role, axis, kind)[1])

    def test_non_claude_replay_roles_get_no_edit_guard(self):
        for role, axis, _ in REPLAY_ROLES:
            for kind in ("codex", "agy"):
                with self.subTest(role=role, kind=kind):
                    self.assertNotIn("--edit-guard", self.step(role, axis, kind)[1])

    def test_replay_roles_keep_their_cwd_and_get_no_git_identity(self):
        for role, axis, _ in REPLAY_ROLES:
            with self.subTest(role=role):
                r, argv = self.step(role, axis, "codex")
                self.assertEqual(flag(argv, "--cwd"), r.cwd)
                self.assertNotIn("--git-name", argv)
                self.assertNotIn("--git-email", argv)


class ReplayRoleEditPolicyTest(unittest.TestCase):
    HASH = "0123456789abcdef"

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def guard(self, role, axis):
        r, drive, _ = test_lead_run.make(self.tmp)
        drive.on("i7", test_lead_run.ok(test_lead_run.finding("spec")))
        name = f"i7-claude-{axis}-r1"
        r._step(name, "claude", "rev", role, "t", test_lead_run.lead_run.FIND_SCHEMA)
        argv = drive.calls[-1]
        with open(os.path.join(r.box, f"{name}.state.json"), "w", encoding="utf-8") as f:
            json.dump({"hash": self.HASH}, f)
        os.makedirs(r.wt_path, exist_ok=True)
        return r, name, shlex.split(flag(argv, "--edit-guard"))

    def write(self, cmd, path):
        data = json.dumps({"tool_name": "Write", "tool_input": {"file_path": path}, "cwd": self.tmp})
        return subprocess.run(cmd, input=data, capture_output=True, text=True).returncode

    def denied(self, r):
        return (os.path.join(r.box, "approvals-7.jsonl"),
                os.path.join(r.box, f"i7-codex-other-r1.{self.HASH}.result.json"),
                os.path.join(r.ws, "src", "calc.py"))

    def test_replay_roles_may_write_their_own_result_and_comment(self):
        for role, axis, _ in REPLAY_ROLES:
            with self.subTest(role=role):
                r, name, cmd = self.guard(role, axis)
                self.assertEqual(self.write(cmd, os.path.join(r.box, f"{name}.{self.HASH}.result.json")), 0)
                self.assertEqual(self.write(cmd, os.path.join(r.box, f"{name}.{self.HASH}.comment.md")), 0)

    def test_reviewers_may_not_write_anything_else(self):
        for role, axis, _ in (x for x in REPLAY_ROLES if x[2] == "reviewer"):
            with self.subTest(role=role):
                r, name, cmd = self.guard(role, axis)
                for path in (os.path.join(r.wt_path, "calc.py"), os.path.join(r.box, "notes.md"), *self.denied(r)):
                    self.assertEqual(self.write(cmd, path), 2, path)

    def test_acceptance_tester_may_not_write_control_files_others_results_or_src(self):
        r, name, cmd = self.guard("tester", "tester")
        for path in self.denied(r):
            self.assertEqual(self.write(cmd, path), 2, path)

    def test_acceptance_tester_may_not_write_worktree_or_box_files(self):
        r, name, cmd = self.guard("tester", "tester")
        for path in (os.path.join(r.wt_path, "calc.py"), os.path.join(r.wt_path, "tests", "test_calc.py"),
                     os.path.join(r.box, "notes.md"), os.path.join(r.box, "replay", "notes.md")):
            self.assertEqual(self.write(cmd, path), 2, path)


WRITER_ROLES = ("coding", "test_writer")
CODEX_STABLE = (".git", ".agents", ".codex", ".aws")


class WriterRoleWritableRootStableDirsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.ws = os.path.join(self.tmp, "p_ws")
        os.makedirs(os.path.join(self.ws, "src", ".git"))
        os.makedirs(os.path.join(self.ws, ".box"))

    def step(self, role, kind, **kw):
        r, drive, _ = test_lead_run.make(self.tmp, **kw)
        os.makedirs(r.wt_path, exist_ok=True)
        drive.on("i7", test_lead_run.ok(test_lead_run.GOOD_BUILD))
        r._step(f"i7-{kind}-builder", kind, "bld", role, "t", test_lead_run.lead_run.BUILD_SCHEMA)
        return r, drive.calls[-1]

    def assert_stable(self, root):
        for name in CODEX_STABLE:
            self.assertTrue(os.path.isdir(os.path.join(root, name)), os.path.join(root, name))

    def test_every_writer_writable_root_holds_codex_protected_metadata_dirs_for_every_cli(self):
        for role in WRITER_ROLES:
            for kind in KINDS:
                with self.subTest(role=role, kind=kind):
                    r, argv = self.step(role, kind)
                    roots = add_dirs(argv)
                    self.assertEqual(roots, [os.path.join(r.ws, "src", ".git"), os.path.join(r.ws, ".box"), r.box])
                    for root in roots:
                        self.assert_stable(root)

    def test_writer_roots_hold_metadata_dirs_when_box_is_the_workspace_box(self):
        box = os.path.join(self.ws, ".box")
        for role in WRITER_ROLES:
            with self.subTest(role=role):
                r, argv = self.step(role, "codex", box=box)
                self.assertEqual(add_dirs(argv), [os.path.join(r.ws, "src", ".git"), box])
                for root in add_dirs(argv):
                    self.assert_stable(root)

    def test_writer_metadata_dirs_come_back_after_removal(self):
        r, argv = self.step("coding", "codex")
        for root in add_dirs(argv):
            for name in CODEX_STABLE:
                shutil.rmtree(os.path.join(root, name), ignore_errors=True)
        _, argv2 = self.step("test_writer", "codex")
        self.assertEqual(add_dirs(argv2), add_dirs(argv))
        for root in add_dirs(argv2):
            self.assert_stable(root)

    def test_missing_common_git_dir_is_not_fabricated(self):
        shutil.rmtree(os.path.join(self.ws, "src"))
        for role in WRITER_ROLES:
            with self.subTest(role=role):
                r, argv = self.step(role, "codex")
                self.assertIn(os.path.join(r.ws, "src", ".git"), add_dirs(argv))
                self.assertFalse(os.path.exists(os.path.join(r.ws, "src", ".git")))


if __name__ == "__main__":
    unittest.main()
