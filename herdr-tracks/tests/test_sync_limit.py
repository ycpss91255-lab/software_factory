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
        if self.target_count:
            super().advance()
        else:
            git(self.remote, "switch", "feat/7-demo")
            git(self.remote, "commit", "--allow-empty", "-m", "still conflicting")
            self.head = git(self.remote, "rev-parse", "HEAD")
        git(self.wt, "fetch", "origin")
        git(self.wt, "merge", "--ff-only", "origin/feat/7-demo")
        git(self.remote, "switch", "agent")
        if len(self.targets) < self.target_count:
            git(self.remote, "commit", "--allow-empty", "-m", "next base")
            git(self.wt, "fetch", "origin")
            self.behind = 1


class SyncLimitTest(unittest.TestCase):
    def setUp(self):
        self.ws = _paths.tmpdir()
        self.forge = ConflictForge(self.ws)
        self.forge.target_count = 5
        self.state = Path(self.ws, ".box/lead-7.state.json")

    def execute(self, observe=lambda event: None, patch_id_fn=None):
        def run(issue, io, **kwargs):
            return lead.run_issue(issue, io, max_failures=3)

        return execute(self.ws, self.forge, observe, run_issue=run, patch_id_fn=patch_id_fn)

    def test_same_target_conflicts_stop_even_with_identical_patch(self):
        self.forge.target_count = 0
        target = git(self.forge.remote, "rev-parse", "agent")

        def observe(event):
            if event == "builder":
                self.assertLess(len(self.forge.targets), 3, "第四次仍派 builder")

        code, result = self.execute(observe, lambda: "a" * 40)
        self.assertEqual(self.forge.targets, [target] * 3)
        self.assertEqual(code, 2, result)
        self.assertIn('"cause": "sync_cap"', self.forge.message)
        self.assertFalse(self.forge.merged)

    def test_legacy_limit_dispatches_after_base_advances(self):
        self.forge.target_count = 1
        self.state.parent.mkdir(exist_ok=True)
        self.state.write_text(json.dumps(dict(sync_rounds=3, fix_rounds=1)))
        git(self.forge.remote, "commit", "--allow-empty", "-m", "advance")
        git(self.forge.wt, "fetch", "origin")
        target = git(self.forge.remote, "rev-parse", "agent")
        self.execute()
        self.assertEqual(self.forge.targets[:1], [target], self.forge.message)
        self.assertEqual(json.loads(self.state.read_text())["fix_rounds"], 1)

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
