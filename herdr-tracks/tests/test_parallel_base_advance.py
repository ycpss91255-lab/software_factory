import json
import unittest
from pathlib import Path
from unittest.mock import patch

import _paths
import final_queue
import test_final_gate_queue as queue


class AdvancedForge(queue.Forge):
    def reply(self, cmd, env=None):
        rc, out = super().reply(cmd, env)
        if self.head == "a" * 40 and self.suited and any("/statuses" in a for a in cmd):
            rows = json.loads(out)
            rows[0][0].update(state="error", description="test --all (exit 1) tests=0")
            return rc, json.dumps(rows)
        return rc, out


class FailedForge(AdvancedForge):
    def reply(self, cmd, env=None):
        rc, out = super().reply(cmd, env)
        return rc, out.replace("test --all (exit 1) tests=0", "test --all (exit 1) tests=42").replace(
            '"state": "error"', '"state": "failure"')


class ParallelBaseTest(unittest.TestCase):
    def test_failed_suite_while_behind_still_returns_to_builder(self):
        forge = FailedForge(7, 12, 1)

        def suite(argv):
            forge.suited = queue.val(argv, "--head")
            forge.events.append("suite-" + forge.suited[0])
            code = int(forge.suited == "a" * 40)
            return code, f"test --all (exit {code}) tests=42"

        code, result = queue.execute(_paths.tmpdir(), forge, run_suite=suite)
        events = [e for e in forge.events if e != "compare"]
        self.assertEqual(events, ["suite-a", "builder", "suite-b", "final-b", "merge"], result)
        self.assertEqual(code, 0, result)

    def test_defect_with_behind_base_still_returns_to_builder(self):
        ws = _paths.tmpdir()
        forge = queue.GitForge(ws)
        fixes = dict(verdict="fixes", summary="落後且有缺陷", fixes=["分支落後 agent", "未檢查空字串"],
                     return_reasons=["behind_base", "defect"])
        code, result = queue.execute(ws, forge, verdict=(fixes, queue.FINAL_PASS))
        events = [e.partition("-")[0] for e in forge.events if e != "compare"]
        self.assertEqual(events, ["suite", "final", "builder", "suite", "final", "merge"], result)
        self.assertEqual(code, 0, result)

    def test_base_advance_during_suite_retries_without_builder(self):
        forge = AdvancedForge(7, 12, 0)

        def suite(argv):
            head = queue.val(argv, "--head")
            forge.suited = head
            forge.events.append("suite-" + head[0])
            if head == "a" * 40:
                forge.behind = 1
                return 1, "驗證期間 repo 或 base 已變更"
            return 0, "test --all (exit 0) tests=42"

        code, result = queue.execute(_paths.tmpdir(), forge, run_suite=suite)
        events = [e for e in forge.events if e != "compare"]
        self.assertEqual(events, ["suite-a", "sync", "suite-b", "final-b", "merge"], result)
        self.assertEqual(code, 0, result)

    def test_base_advance_during_suite_does_not_use_review_limit(self):
        ws = _paths.tmpdir()
        forge = AdvancedForge(7, 12, 0)

        def suite(argv):
            forge.suited = queue.val(argv, "--head")
            if forge.suited == "a" * 40:
                forge.behind = 1
                return 1, "驗證期間 repo 或 base 已變更"
            return 0, "test --all (exit 0) tests=42"

        queue.execute(ws, forge, run_suite=suite)
        self.assertTrue(forge.merged)
        state = json.loads(Path(ws, ".box/lead-7.state.json").read_text())
        self.assertEqual(state.get("fix_rounds", 0), 0)

    def test_behind_only_before_admission_syncs_then_reviews_changed_diff(self):
        ws = _paths.tmpdir()
        forge = queue.GitForge(ws)
        reviewed = forge.head
        acquire = final_queue.acquire

        def enter(*args):
            acquire(*args)
            forge.events.append("enter")

        behind = dict(verdict="fixes", summary="僅落後目標分支",
                      fixes=["分支落後 agent"], return_reasons=["behind_base"])
        with patch.object(final_queue, "acquire", enter):
            code, result = queue.execute(ws, forge, verdict=(behind, queue.FINAL_PASS))
        events = [e.partition("-")[0] for e in forge.events if e != "compare"]
        self.assertEqual(events, ["suite", "final", "enter", "sync", "suite", "final", "merge"], result)
        self.assertEqual([head for head, _ in forge.dispatched], [reviewed, forge.head])
        self.assertEqual(code, 0, result)

    def test_behind_only_with_same_diff_still_needs_passing_review(self):
        ws = _paths.tmpdir()
        forge = queue.GitForge(ws)
        behind = dict(verdict="fixes", summary="僅落後目標分支",
                      fixes=["分支落後 agent"], return_reasons=["behind_base"])
        code, result = queue.execute(ws, forge, verdict=(behind, queue.FINAL_PASS), patch_id_fn=lambda: "same")
        events = [e.partition("-")[0] for e in forge.events if e != "compare"]
        self.assertEqual(events, ["suite", "final", "sync", "suite", "final", "merge"], result)
        self.assertEqual(code, 0, result)
        state = json.loads(Path(ws, ".box/lead-7.state.json").read_text())
        self.assertEqual(state.get("fix_rounds", 0), 0)
