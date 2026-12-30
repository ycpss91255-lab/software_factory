import io
import json
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import _paths
import herdr_drive as hd


class IdleFallbackTest(unittest.TestCase):
    def drive(self, fallback, finish=True, status="done"):
        root = Path(_paths.tmpdir())
        box = root / "box"
        task = root / "task.md"
        task.write_text("task")
        schema = root / "schema.json"
        schema.write_text('{"type":"object","required":["ok"]}')
        tree = root / "work"
        tree.mkdir()

        def git(*args):
            subprocess.run(["git", *args], cwd=tree, check=True, capture_output=True)

        def commit(label):
            git("-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                "commit", "--allow-empty", "-m", label)

        git("init")
        commit("initial")
        argv = ["drive", "--kind", "agy", "--name", "worker", "--use-pane", "p",
                "--box", str(box), "--task-file", str(task), "--schema-file", str(schema),
                "--worktree", str(tree), "--cwd", str(tree), "--timeout-s", "10", "--poll-s", "30"]
        prompts = []
        waits = 0
        state = box / "worker.state.json"

        def herdr(*args, **kwargs):
            nonlocal waits
            if args[:2] == ("agent", "prompt"):
                prompts.append(args[3])
            if args[:2] == ("agent", "explain"):
                return {"result": {"state": "idle", "matched_rule": None if fallback else "prompt",
                                   "fallback_reason": "default_known_agent_idle_fallback" if fallback else None}}
            if args[:2] == ("agent", "wait"):
                waits += 1
                if finish and waits == 1:
                    commit("progress")
                if finish and waits == 2:
                    h = json.loads(state.read_text())["hash"]
                    (box / f"worker.{h}.result.json").write_text('{"ok":true}')
                return {"result": {"agent": {"agent_status": status}}}
            return {}

        clock = mock.Mock()
        clock.time.return_value = 1000

        def advance(seconds):
            clock.time.return_value += seconds

        clock.sleep.side_effect = advance
        out = io.StringIO()
        with mock.patch.object(sys, "argv", argv), mock.patch.object(hd, "time", clock), \
                mock.patch.object(hd, "ensure_agent", return_value=False), \
                mock.patch.object(hd, "agent_status", return_value=status), \
                mock.patch.object(hd, "screen", return_value=""), \
                mock.patch.object(hd, "herdr", side_effect=herdr), \
                redirect_stdout(out), self.assertRaises(SystemExit) as stop:
            hd.main()
        self.elapsed = clock.time.return_value - 1000
        return stop.exception.code, json.loads(out.getvalue()), prompts, json.loads(state.read_text())["fixes"]

    def test_matched_idle_retries_missing_result(self):
        code, output, prompts, fixes = self.drive(False, status="idle")
        self.assertEqual(code, 0)
        self.assertEqual(output["result"], {"ok": True})
        self.assertEqual((len(prompts), fixes), (2, 1))
        self.assertIn("結果不合格", prompts[1])

    def test_fallback_waits_for_result_after_commit(self):
        for status in ("done", "idle"):
            with self.subTest(status=status):
                code, output, prompts, fixes = self.drive(True, status=status)
                self.assertEqual(code, 0)
                self.assertEqual(output["result"], {"ok": True})
                self.assertEqual((len(prompts), fixes), (1, 0))

    def test_fallback_without_progress_stops_at_timeout(self):
        code, output, prompts, fixes = self.drive(True, finish=False)
        self.assertNotIn(code, (0, 5))
        self.assertIn("無法判斷狀態", json.dumps(output, ensure_ascii=False))
        self.assertGreaterEqual(self.elapsed, 10)
        self.assertEqual((len(prompts), fixes), (1, 0))
