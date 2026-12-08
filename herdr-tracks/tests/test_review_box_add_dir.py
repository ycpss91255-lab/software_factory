import os
import shutil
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

    def test_replay_roles_get_only_box_as_add_dir_for_every_cli(self):
        for role, axis, _ in REPLAY_ROLES:
            for kind in KINDS:
                with self.subTest(role=role, kind=kind):
                    r, argv = self.step(role, axis, kind)
                    self.assertEqual(add_dirs(argv), [r.box])
                    self.assertNotIn(os.path.join(r.ws, "src", ".git"), add_dirs(argv))
                    self.assertNotIn(os.path.join(r.ws, ".box"), add_dirs(argv))
                    self.assertNotIn(r.wt_path, add_dirs(argv))

    def test_replay_roles_box_add_dir_when_box_is_the_workspace_box(self):
        box = os.path.join(self.tmp, "p_ws", ".box")
        for role, axis, _ in REPLAY_ROLES:
            with self.subTest(role=role):
                r, argv = self.step(role, axis, "codex", box=box)
                self.assertEqual(add_dirs(argv), [box])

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
                self.assertNotIn("--shell-guard", argv)

    def test_non_claude_replay_roles_get_no_edit_guard(self):
        for role, axis, _ in REPLAY_ROLES:
            for kind in ("codex", "agy"):
                with self.subTest(role=role, kind=kind):
                    self.assertNotIn("--edit-guard", self.step(role, axis, kind)[1])


if __name__ == "__main__":
    unittest.main()
