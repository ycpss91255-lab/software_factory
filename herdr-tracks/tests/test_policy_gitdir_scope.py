from pathlib import Path
from types import SimpleNamespace
import subprocess
import tomllib
import unittest

import _paths
import herdr_drive
import test_codex_role_policy as fixtures


def writable_roots(args):
    roots = [value for flag, value in zip(args, args[1:]) if flag == "--add-dir"]
    for flag, value in zip(args, args[1:]):
        if flag == "-c" and "writable_roots" in value:
            roots += tomllib.loads(value)["sandbox_workspace_write"]["writable_roots"]
    return {Path(root).resolve() for root in roots}


class GitdirScopeTest(unittest.TestCase):
    def test_verified_writers_cannot_write_hooks_config_or_other_worktrees(self):
        ws = Path(_paths.tmpdir()).resolve()
        fixtures.RolePolicyTest().register_hook(ws)
        config = ws / "config.toml"
        config.write_text('[codex.approval]\nbuilder="policy"\ntest_writer="policy"\n')
        repo = ws / "src"
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        git = ["git", "-C", str(repo)]
        subprocess.run(git + ["-c", "user.name=test", "-c", "user.email=test@example.invalid",
                              "commit", "-qm", "base", "--allow-empty"], check=True)
        wt = ws / "worktree/7/demo"
        for path in (wt, ws / "worktree/8/other"):
            subprocess.run(git + ["worktree", "add", "-q", "--detach", str(path)], check=True)
        common = repo / ".git"
        protected = (common / "hooks", common / "config", common / "worktrees/other")
        needed = (common / "worktrees/demo", common / "objects", common / "refs/heads",
                  common / "logs/refs/heads", ws / ".box")
        for role in ("builder", "test-writer"):
            args = herdr_drive.worker_args(SimpleNamespace(
                kind="codex", name=f"sf-i7-{role}", ws=str(ws), cwd=str(wt),
                config=str(config), add_dirs=[str(common), str(ws / ".box")]))
            roots = writable_roots(args)
            for path in protected:
                with self.subTest(role=role, protected=path.name):
                    self.assertFalse(roots & {path, *path.parents})
            for path in needed:
                with self.subTest(role=role, needed=path.name):
                    self.assertTrue(roots & {path, *path.parents})
