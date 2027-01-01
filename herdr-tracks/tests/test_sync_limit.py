import json
import unittest
from pathlib import Path

import _paths
import decisions
from test_final_gate_queue import GitForge, execute, git, lead


class ConflictForge(GitForge):
    clean_syncs = 99
    decision = ""

    def __init__(self, ws):
        super().__init__(ws)
        self.conflict = True
        self.targets = []
        self.message = ""

    def __call__(self, cmd, env=None, stdin=None):
        if cmd[1:3] == ["issue", "comment"]:
            self.message = stdin
        return super().__call__(cmd, env, stdin)

    def reply(self, cmd, env=None):
        if self.decision and cmd[1:3] == ["issue", "view"] and "comments" in cmd:
            return 0, json.dumps([dict(author="lead-acct", body=self.decision)])
        return super().reply(cmd, env)

    def advance(self):
        self.targets.append(git(self.remote, "rev-parse", "agent"))
        if self.target_count and len(self.targets) <= self.clean_syncs:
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

    def execute(self, observe=lambda event: None):
        def run(issue, io, **kwargs):
            return lead.run_issue(issue, io, max_failures=3)

        return execute(self.ws, self.forge, observe, run_issue=run)

    def test_same_target_conflicts_stop_at_limit_with_reason(self):
        self.forge.target_count = 0
        target = git(self.forge.remote, "rev-parse", "agent")
        code, result = self.execute()
        self.assertEqual(self.forge.targets, [target] * 3)
        self.assertEqual(code, 2, result)
        self.assertIn('"cause": "sync_cap"', self.forge.message)
        self.assertIn("Merge conflict", self.forge.message)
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

    def test_limit_restarts_after_clean_syncs_then_stops_on_stuck_target(self):
        self.forge.target_count = 3
        self.forge.clean_syncs = 2
        code, result = self.execute()
        self.assertEqual(code, 2, result)
        targets = self.forge.targets
        self.assertEqual([targets.count(target) for target in dict.fromkeys(targets)], [1, 1, 3], self.forge.message)
        self.assertIn('"cause": "sync_cap"', self.forge.message)
        self.assertFalse(self.forge.merged)

    def test_five_targets_advancing_during_final_review_each_reverify(self):
        self.forge.behind = 0
        self.forge.target_count = 1
        reviewed = []

        def observe(event):
            if event == "final":
                reviewed.append(self.forge.head)
                if len(reviewed) <= 5:
                    git(self.forge.remote, "commit", "--allow-empty", "-m", "merged meanwhile")
                    git(self.forge.wt, "fetch", "origin")
                    self.forge.behind = 1

        code, result = self.execute(observe)
        self.assertEqual(len(set(self.forge.targets)), 5, self.forge.message)
        self.assertEqual(code, 0, result)
        self.assertEqual(len(set(reviewed)), 6)
        self.assertEqual(reviewed[-1], self.forge.head)
        self.assertEqual(self.forge.suited, self.forge.head)
        self.assertTrue(self.forge.merged)

    def stop_on_stuck_target(self):
        self.forge.target_count = 1
        self.forge.clean_syncs = 0
        target = git(self.forge.remote, "rev-parse", "agent")
        code, result = self.execute()
        self.assertEqual((code, self.forge.targets), (2, [target] * 3), result)
        self.forge.targets.clear()
        self.forge.clean_syncs = 1
        self.forge.resumed = True
        return target

    def assert_synced_once_and_merged(self, target):
        code, result = self.execute()
        self.assertEqual(self.forge.targets, [target], self.forge.message)
        self.assertEqual(code, 0, result)
        self.assertEqual(self.forge.reviewed, self.forge.head)
        self.assertTrue(self.forge.merged)

    def test_stopped_team_resumes_without_decision_after_target_advances(self):
        self.stop_on_stuck_target()
        git(self.forge.remote, "commit", "--allow-empty", "-m", "advance")
        git(self.forge.wt, "fetch", "origin")
        self.assert_synced_once_and_merged(git(self.forge.remote, "rev-parse", "agent"))

    def test_decision_on_resumable_review_dispatches_next_conflict(self):
        for kind in ("return", "approve"):
            with self.subTest(kind=kind):
                self.setUp()
                target = self.stop_on_stuck_target()
                self.forge.decision = decisions.coordinator_comment(
                    kind, "#1174", "請再合併一次目標分支", "2027-01-01")
                self.assert_synced_once_and_merged(target)
