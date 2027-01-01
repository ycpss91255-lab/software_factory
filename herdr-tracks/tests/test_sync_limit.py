import json
import unittest
from pathlib import Path

import _paths
from test_final_gate_queue import GitForge, execute, git, lead


class ConflictForge(GitForge):
    def __init__(self, ws):
        super().__init__(ws)
        self.conflict = True
        self.targets = []
        self.message = ""

    def __call__(self, cmd, env=None, stdin=None):
        if cmd[1:3] == ["issue", "comment"]:
            self.message = stdin
        return super().__call__(cmd, env, stdin)

    def advance(self):
        self.targets.append(git(self.remote, "rev-parse", "agent"))
        super().advance()
        git(self.wt, "fetch", "origin")
        git(self.wt, "merge", "--ff-only", "origin/feat/7-demo")
        git(self.remote, "switch", "agent")
        if len(self.targets) < 5:
            git(self.remote, "commit", "--allow-empty", "-m", "next base")
            git(self.wt, "fetch", "origin")
            self.behind = 1


class SyncLimitTest(unittest.TestCase):
    def setUp(self):
        self.ws = _paths.tmpdir()
        self.forge = ConflictForge(self.ws)
        self.state = Path(self.ws, ".box/lead-7.state.json")

    def execute(self):
        def run(issue, io, **kwargs):
            return lead.run_issue(issue, io, max_failures=3)

        return execute(self.ws, self.forge, run_issue=run)

    def test_five_advancing_targets_reverify_and_merge(self):
        code, result = self.execute()
        self.assertEqual(len(set(self.forge.targets)), 5, self.forge.message)
        self.assertEqual(code, 0, result)
        self.assertEqual(self.forge.suited, self.forge.head)
        self.assertEqual(self.forge.reviewed, self.forge.head)
        self.assertTrue(self.forge.merged)
        state = json.loads(self.state.read_text())
        self.assertEqual(state.get("sync_rounds", 0), 0)
        self.assertEqual(state.get("fix_rounds", 0), 0)
