import io
import json
import os
import subprocess
import sys
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import _paths
import herdr_drive as hd
import lead_run
from test_drive_login_screen import AGY_IDLE

FALLBACK = {"agent": "agy", "state": "idle", "matched_rule": None,
            "fallback_reason": "default_known_agent_idle_fallback"}
MATCHED = {"agent": "agy", "state": "idle", "fallback_reason": None,
           "matched_rule": {"id": "live_prompt_box", "priority": 100, "region": "whole_recent", "state": "idle"}}


class IdleFallbackTest(unittest.TestCase):
    def git(self, *args):
        stamp = f"{int(self.now)} +0000"
        env = {**os.environ, "GIT_AUTHOR_DATE": stamp, "GIT_COMMITTER_DATE": stamp}
        subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *args],
                       cwd=self.tree, env=env, check=True, capture_output=True)

    def commit(self):
        self.git("commit", "--allow-empty", "-m", "progress")

    def edit(self, text="edited"):
        path = self.tree / "draft.txt"
        path.write_text(text)
        os.utime(path, (self.now, self.now))

    def write_result(self, text='{"ok":true}'):
        digest = json.loads(self.state.read_text())["hash"]
        (self.box / f"worker.{digest}.result.json").write_text(text)

    def drive(self, explain, events=(), status="done", timeout_s=10, poll_s=30, calls=1,
              working=(0, 0), result_schema='{"type":"object","required":["ok"]}'):
        root = Path(_paths.tmpdir())
        self.start = self.now = int(time.time())
        self.box = root / "box"
        self.state = self.box / "worker.state.json"
        task = root / "task.md"
        task.write_text("task")
        schema = root / "schema.json"
        schema.write_text(result_schema)
        self.tree = root / "work"
        self.tree.mkdir()
        self.git("init")
        self.commit()
        self.edit("draft")
        argv = ["drive", "--kind", "agy", "--name", "worker", "--use-pane", "p",
                "--box", str(self.box), "--task-file", str(task), "--schema-file", str(schema),
                "--cwd", str(self.tree), "--timeout-s", str(timeout_s), "--poll-s", str(poll_s)]
        prompts = []
        pending = list(events)
        real_run = hd.bounded_run.run

        def is_working():
            return working[0] <= self.now - self.start < working[1]

        def run(args, **kwargs):
            if args[0] != "herdr":
                return real_run(args, **kwargs)
            out = "{}"
            if args[1:3] == ["agent", "prompt"]:
                prompts.append(args[4])
            elif args[1:3] == ["agent", "read"]:
                out = AGY_IDLE
            elif args[1:3] == ["agent", "explain"]:
                out = json.dumps(explain) if "json" in args or "--json" in args else "state: idle"
            elif args[1:5] == ["pane", "process-info", "--pane", "p"]:
                processes = [{"name": "agy", "pid": worker.pid}]
                out = json.dumps({"result": {"process_info": {"foreground_processes": processes}}})
            elif args[1:3] in (["agent", "get"], ["agent", "wait"]):
                if args[2] == "wait" and is_working():
                    limit = int(args[args.index("--timeout") + 1]) / 1000
                    remaining = self.start + working[1] - self.now
                    self.now += min(limit, remaining)
                    if remaining > limit:
                        return subprocess.CompletedProcess(args, 1, "", "timeout")
                if args[2] == "wait" and pending and self.now - self.start >= pending[0][0]:
                    pending.pop(0)[1]()
                current = "working" if is_working() else status
                out = json.dumps({"result": {"agent": {"agent_status": current, "pane_id": "p"}}})
            return subprocess.CompletedProcess(args, 0, out, "")

        def advance(seconds):
            self.now += seconds

        clock = mock.Mock()
        clock.time.side_effect = clock.monotonic.side_effect = lambda: self.now
        clock.sleep.side_effect = advance
        env = {"GH_TOKEN": "dummy", "HERDR_TRACKS_AGENT": "1"}
        with subprocess.Popen(["cat"], stdin=subprocess.PIPE, env=env) as worker, \
                mock.patch.object(sys, "argv", argv), mock.patch.object(hd, "time", clock), \
                mock.patch.object(hd.bounded_run, "run", side_effect=run):
            for _ in range(calls):
                out = io.StringIO()
                with redirect_stdout(out), self.assertRaises(SystemExit) as stop:
                    hd.main()
                if stop.exception.code != 5:
                    break
        self.elapsed = self.now - self.start
        return stop.exception.code, json.loads(out.getvalue()), prompts, json.loads(self.state.read_text())["fixes"]

    def test_matched_idle_retries_missing_result(self):
        code, output, prompts, fixes = self.drive(MATCHED, [(2, self.commit), (4, self.write_result)], status="idle")
        self.assertEqual(code, 0)
        self.assertEqual(output["result"], {"ok": True})
        self.assertEqual((len(prompts), fixes), (2, 1))
        self.assertIn("結果不合格", prompts[1])

    def test_fallback_waits_for_result_after_commit(self):
        for status in ("done", "idle"):
            with self.subTest(status=status):
                code, output, prompts, fixes = self.drive(
                    FALLBACK, [(2, self.commit), (4, self.write_result)], status=status)
                self.assertEqual(code, 0)
                self.assertEqual(output["result"], {"ok": True})
                self.assertEqual((len(prompts), fixes), (1, 0))

    def test_fallback_does_not_reject_unfinished_result(self):
        code, output, prompts, fixes = self.drive(
            FALLBACK, [(2, lambda: self.write_result("{}")), (6, self.write_result)])
        self.assertEqual((len(prompts), fixes), (1, 0))
        self.assertEqual(code, 0)
        self.assertEqual(output["result"], {"ok": True})

    def test_fallback_waits_for_matching_return_reasons(self):
        items = [{"issue": issue, "needs_decision": "none"} for issue in ("落後", "測試失敗")]
        draft = {"verdict": "fixes", "summary": "退回", "fixes": items, "return_reasons": ["behind_base"]}
        final = {**draft, "return_reasons": ["behind_base", "full_suite"]}
        code, output, prompts, fixes = self.drive(
            FALLBACK, [(2, lambda: self.write_result(json.dumps(draft))),
                       (8, lambda: self.write_result(json.dumps(final)))],
            result_schema=json.dumps(lead_run.FINAL_SCHEMA))
        self.assertEqual((len(prompts), fixes), (1, 0))
        self.assertEqual(code, 0)
        self.assertEqual(output["result"], final)

    def test_fallback_keeps_running_when_only_poll_slice_ends(self):
        code, output, prompts, fixes = self.drive(FALLBACK, poll_s=4)
        self.assertEqual((len(prompts), fixes), (1, 0))
        self.assertEqual((code, output["status"]), (5, "running"))

    def test_fallback_with_progress_outlasts_timeout(self):
        for name, progress in (("commit", self.commit), ("file", self.edit)):
            with self.subTest(progress=name):
                code, output, prompts, fixes = self.drive(
                    FALLBACK, [(4, progress), (12, self.write_result)], calls=10)
                self.assertEqual((len(prompts), fixes), (1, 0))
                self.assertEqual(code, 0)
                self.assertEqual(output["result"], {"ok": True})

    def test_fallback_after_recognized_work_gets_full_timeout(self):
        code, output, prompts, fixes = self.drive(
            FALLBACK, [(18, self.write_result)], calls=10, working=(4, 16))
        self.assertEqual(output.get("error"), None)
        self.assertEqual(code, 0)
        self.assertEqual(output["result"], {"ok": True})
        self.assertEqual((len(prompts), fixes), (1, 0))

    def test_fallback_after_work_within_one_wait_gets_full_timeout(self):
        code, output, prompts, fixes = self.drive(
            FALLBACK, [(14, self.write_result)], calls=10, working=(4, 9))
        self.assertEqual(output.get("error"), None)
        self.assertEqual(code, 0)
        self.assertEqual(output["result"], {"ok": True})
        self.assertEqual((len(prompts), fixes), (1, 0))

    def test_fallback_after_retry_gets_full_timeout(self):
        explain = dict(MATCHED)
        code, output, prompts, fixes = self.drive(
            explain, [(6, lambda: explain.update(FALLBACK)), (12, self.write_result)], status="idle", calls=10)
        self.assertEqual(output.get("error"), None)
        self.assertEqual(code, 0)
        self.assertEqual(output["result"], {"ok": True})
        self.assertEqual((len(prompts), fixes), (3, 2))

    def test_fallback_without_progress_stops_across_poll_slices(self):
        code, output, prompts, fixes = self.drive(FALLBACK, poll_s=4, calls=10)
        self.assertNotIn(code, (0, 5))
        self.assertIn("無法判斷狀態", json.dumps(output, ensure_ascii=False))
        self.assertGreaterEqual(self.elapsed, 10)
        self.assertEqual((len(prompts), fixes), (1, 0))

    def test_fallback_without_progress_stops_at_timeout(self):
        code, output, prompts, fixes = self.drive(FALLBACK)
        self.assertNotIn(code, (0, 5))
        self.assertIn("無法判斷狀態", json.dumps(output, ensure_ascii=False))
        self.assertGreaterEqual(self.elapsed, 10)
        self.assertEqual((len(prompts), fixes), (1, 0))
