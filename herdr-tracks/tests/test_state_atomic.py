import hashlib
import io
import json
import os
import subprocess
import sys
import unittest
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

import _paths
import herdr_drive as drive
from test_no_prompt_suggestion import box_screen

TASK_HASH = hashlib.sha256(b"dispatch{}").hexdigest()[:16]


class StateAtomicTest(unittest.TestCase):
    @contextmanager
    def worker(self, status, prompt=None):
        name = "i840-claude-tester"
        flags = drive.start_args("claude", name, worker=True)
        prompts = []

        def run(argv, **kwargs):
            if argv[0] == "git":
                return subprocess.CompletedProcess(argv, 128, "", "not a git repository")
            self.assertEqual(argv[0], "herdr")
            command = argv[1:3]
            result = {}
            if command in (["agent", "get"], ["agent", "wait"]):
                result = {"agent": {"agent_status": status, "pane_id": "p1"}}
            elif command == ["pane", "process-info"]:
                result = {"process_info": {"foreground_processes": [{"pid": process.pid, "name": "claude"}]}}
            elif command == ["agent", "read"]:
                return subprocess.CompletedProcess(argv, 0, "" if prompts else box_screen(), "")
            elif command == ["agent", "prompt"]:
                prompts.append(argv)
                if prompt:
                    return subprocess.CompletedProcess(argv, 1, "", prompt())
            else:
                self.fail(f"未預期的命令 {command}")
            return subprocess.CompletedProcess(argv, 0, json.dumps({"result": result}), "")

        with (subprocess.Popen(["claude", "-c", "import sys; sys.stdin.read()", *flags],
                               executable=sys.executable, stdin=subprocess.PIPE,
                               env={"HERDR_TRACKS_AGENT": "1", "GH_TOKEN": "dummy"}) as process,
              mock.patch.object(subprocess, "run", side_effect=run)):
            yield prompts

    def dispatch(self, box):
        task = box / "task.md"
        schema = box / "schema.json"
        task.write_text("dispatch")
        schema.write_text("{}")
        argv = ["herdr_drive.py", "--name", "i840-claude-tester", "--task-file", str(task),
                "--schema-file", str(schema), "--use-pane", "p1", "--kind", "claude",
                "--box", str(box), "--cwd", str(box), "--poll-s", "0"]
        err = io.StringIO()
        with (mock.patch.object(sys, "argv", argv), self.worker("working") as prompts,
              mock.patch.object(drive.time, "sleep"), redirect_stdout(io.StringIO()) as out,
              redirect_stderr(err), self.assertRaises(SystemExit) as exit_info):
            drive.main()
        self.assertEqual(exit_info.exception.code, 5, out.getvalue())
        self.assertEqual(len(prompts), 1)
        return err.getvalue()

    def test_corrupt_state_is_preserved_with_warning_and_redispatched(self):
        for data in (b"", b'{"hash":', b"[]", b"\x00" * 32):
            with self.subTest(data=data):
                box = Path(_paths.tmpdir())
                state = box / "i840-claude-tester.state.json"
                state.write_bytes(data)
                original = state.stat()
                warning = self.dispatch(box)
                self.assertIn(state.name, warning)
                self.assertEqual(json.loads(state.read_bytes())["phase"], "submitted")
                self.assertTrue(any(p != state and p.is_file() and os.path.samestat(original, p.stat())
                                    and p.read_bytes() == data for p in box.rglob("*")))

    def test_interrupted_sync_keeps_previous_state(self):
        box = Path(_paths.tmpdir())
        state = box / "i840-claude-tester.state.json"
        previous = {"hash": "old", "phase": "submitted", "fixes": 1}
        state.write_text(json.dumps(previous))
        with mock.patch.object(os, "fsync", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.dispatch(box)
        self.assertEqual(json.loads(state.read_bytes()), previous)

    def test_empty_state_with_existing_result_is_not_treated_as_done(self):
        box = Path(_paths.tmpdir())
        (box / "i840-claude-tester.state.json").write_bytes(b"")
        (box / f"i840-claude-tester.{TASK_HASH}.result.json").write_text("{}")
        self.dispatch(box)

    def interrupt(self, box, fsync, prompt=None):
        (box / "task.md").write_text("dispatch")
        (box / "schema.json").write_text("{}")
        argv = ["herdr_drive.py", "--name", "i840-claude-tester", "--task-file", str(box / "task.md"),
                "--schema-file", str(box / "schema.json"), "--use-pane", "p1", "--kind", "claude",
                "--box", str(box), "--cwd", str(box), "--poll-s", "20", "--max-fixes", "1"]
        with (mock.patch.object(sys, "argv", argv), self.worker("idle", prompt),
              mock.patch.object(drive.time, "sleep"), mock.patch.object(os, "fsync", side_effect=fsync),
              redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()),
              self.assertRaises(KeyboardInterrupt), self.assertRaises(SystemExit)):
            drive.main()

    def test_interrupted_completion_keeps_submitted_state(self):
        box = Path(_paths.tmpdir())
        state = box / "i840-claude-tester.state.json"
        submitted = {"hash": TASK_HASH, "phase": "submitted", "fixes": 0}
        state.write_text(json.dumps(submitted))
        (box / f"i840-claude-tester.{TASK_HASH}.result.json").write_text("{}")
        self.interrupt(box, KeyboardInterrupt)
        self.assertEqual(json.loads(state.read_bytes()), submitted)

    def test_interrupted_fix_count_keeps_submitted_state(self):
        box = Path(_paths.tmpdir())
        state = box / "i840-claude-tester.state.json"
        submitted = {"hash": TASK_HASH, "phase": "submitted", "fixes": 0}
        state.write_text(json.dumps(submitted))
        self.interrupt(box, KeyboardInterrupt)
        self.assertEqual(json.loads(state.read_bytes()), submitted)

    def test_interrupted_restore_after_rejected_prompt_keeps_readable_state(self):
        box = Path(_paths.tmpdir())
        state = box / "i840-claude-tester.state.json"
        state.write_text(json.dumps({"hash": "old", "phase": "submitted", "fixes": 1}))
        before = []

        def reject():
            before.append(json.loads(state.read_bytes()))
            return json.dumps({"error": {"code": "agent_blocked", "message": "agent is blocked"}})

        def fsync(fd):
            if before:
                raise KeyboardInterrupt

        self.interrupt(box, fsync, reject)
        self.assertEqual([json.loads(state.read_bytes())], before)


class OutboxAtomicTest(unittest.TestCase):
    def setUp(self):
        from test_lead_offline import OfflineLead

        self.forge = OfflineLead()
        self.forge.setUp()
        self.addCleanup(self.forge.doCleanups)

    def test_flush_reports_corruption_in_both_queues_and_delivers_valid_item(self):
        with redirect_stderr(io.StringIO()):
            self.forge.client.comment(840, "valid message")
        pending, = self.forge.pending()
        failed = self.forge.box / "failed-outbox"
        failed.mkdir(exist_ok=True)
        damaged = [pending.with_name("000-empty.json"), failed / "partial.json",
                   failed / "array.json", failed / "nul.json"]
        for path, content in zip(damaged, (b"", b'{"key":', b"[]", bytes(32))):
            path.write_bytes(content)
        self.forge.online = True
        with redirect_stderr(io.StringIO()) as warnings:
            self.forge.connect().flush()
        self.assertEqual(len(self.forge.sent), 1)
        self.assertIn("valid message", self.forge.sent[0])
        for path in damaged:
            with self.subTest(path=path.name):
                self.assertIn(path.name, warnings.getvalue())

    def test_flush_reports_partial_file_without_json_suffix_and_delivers_valid_item(self):
        with redirect_stderr(io.StringIO()):
            self.forge.client.comment(840, "valid message")
        pending, = self.forge.pending()
        partial = pending.with_name("interrupted-write")
        partial.write_bytes(b'{"issue": 840,')
        self.forge.online = True
        with redirect_stderr(io.StringIO()) as warnings:
            self.forge.connect().flush()
        self.assertEqual(len(self.forge.sent), 1)
        self.assertIn("valid message", self.forge.sent[0])
        self.assertIn(partial.name, warnings.getvalue())

    def test_recorded_comments_warns_on_partial_json_and_reads_pending(self):
        from lead_io import recorded_comments

        with redirect_stderr(io.StringIO()):
            self.forge.client.comment(840, "valid message")
        pending, = self.forge.pending()
        partial = pending.with_name("000-partial.json")
        partial.write_bytes(b'{"issue":')
        self.forge.online = True
        with redirect_stderr(io.StringIO()) as warnings:
            bodies = recorded_comments(self.forge.connect(), 840, bodies=True)
        self.assertEqual(["valid message"], bodies)
        self.assertIn(partial.name, warnings.getvalue())

    def test_recorded_comments_warns_on_non_object_json_and_reads_pending(self):
        from lead_io import recorded_comments

        with redirect_stderr(io.StringIO()):
            self.forge.client.comment(840, "valid message")
        pending, = self.forge.pending()
        damaged = pending.with_name("000-array.json")
        damaged.write_bytes(b"[]")
        self.forge.online = True
        with redirect_stderr(io.StringIO()) as warnings:
            bodies = recorded_comments(self.forge.connect(), 840, bodies=True)
        self.assertEqual(["valid message"], bodies)
        self.assertIn(damaged.name, warnings.getvalue())

    def test_flush_preserves_complete_unpublished_message_without_sending(self):
        with redirect_stderr(io.StringIO()):
            self.forge.client.comment(840, "unpublished message")
        pending, = self.forge.pending()
        original = pending.read_bytes()
        unpublished = pending.rename(pending.with_name("unpublished"))
        self.forge.online = True
        with redirect_stderr(io.StringIO()) as warnings:
            self.forge.connect().flush()
        self.assertEqual([], self.forge.sent)
        self.assertIn(unpublished.name, warnings.getvalue())
        self.assertEqual(original, (self.forge.box / "failed-outbox" / unpublished.name).read_bytes())

    def test_pending_message_synced_before_publication(self):
        synced = []
        sync = os.fsync

        def record(fd):
            sync(fd)
            synced.append((os.fstat(fd), self.forge.pending()))

        with mock.patch.object(os, "fsync", side_effect=record), redirect_stderr(io.StringIO()):
            self.forge.client.comment(840, "offline message")
        pending, = self.forge.pending()
        self.assertIn("offline message", json.loads(pending.read_bytes())["body"])
        self.assertTrue(any(os.path.samestat(info, pending.stat()) and info.st_size == pending.stat().st_size
                            and pending not in visible for info, visible in synced), synced)
