from pathlib import Path
from types import SimpleNamespace
import subprocess
import unittest

import _paths
import herdr_drive
import test_codex_role_policy as fixtures


class GitdirTest(unittest.TestCase):
    def test_only_verified_writers_get_their_gitdir(self):
        ws = Path(_paths.tmpdir()).resolve()
        hooks, guard = fixtures.RolePolicyTest().register_hook(ws)
        config = ws / "config.toml"
        config.write_text('[codex.approval]\nbuilder="policy"\ntest_writer="policy"\nreviewer="policy"\n')
        repo = ws / "src"
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        git = ["git", "-C", str(repo)]
        subprocess.run(git + ["-c", "user.name=test", "-c", "user.email=test@example.invalid",
                              "commit", "-qm", "base", "--allow-empty"], check=True)
        wt = ws / "worktree/7/demo"
        for path in (wt, ws / "worktree/8/other"):
            subprocess.run(git + ["worktree", "add", "-q", "--detach", str(path)], check=True)
        common = repo / ".git"
        own = Path((wt / ".git").read_text().split(": ", 1)[1].strip())
        for state in ("verified", "changed", "missing"):
            if state == "changed":
                guard.write_bytes(guard.read_bytes() + b"\n")
            if state == "missing":
                hooks.unlink()
            for role in ("builder", "test-writer", "reviewer-spec"):
                with self.subTest(state=state, role=role):
                    args = herdr_drive.worker_args(SimpleNamespace(
                        kind="codex", name=f"sf-i7-{role}", ws=str(ws), cwd=str(wt),
                        config=str(config), add_dirs=[str(common), str(ws / ".box")]))
                    dirs = {Path(v).resolve() for k, v in zip(args, args[1:]) if k == "--add-dir"}
                    expected = {own} if state == "verified" and role != "reviewer-spec" else set()
                    self.assertEqual({d for d in dirs if common in d.parents}, expected)
