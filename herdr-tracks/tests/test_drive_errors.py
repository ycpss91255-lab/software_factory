import io
import json
import os
import sys
import unittest
from contextlib import redirect_stdout
from unittest import mock

import _paths  # noqa: F401
import herdr_drive as hd  # noqa: E402


def herdr_error(args, code, message):
    body = json.dumps({"error": {"code": code, "message": message}, "id": "cli:" + ":".join(args[:2])})
    return RuntimeError(f"herdr {' '.join(args)} 失敗：{body}")


class DriveRun:
    def __init__(self, start_errors):
        self.start_errors = list(start_errors)
        self.starts = 0

    def fake_herdr(self, *a, **k):
        if a[:2] == ("agent", "start"):
            self.starts += 1
            if self.start_errors:
                e = self.start_errors.pop(0)
                if e is not None:
                    raise e
            return {}
        return {}

    def main(self, ensure=None):
        d = _paths.tmpdir()
        task, schema = os.path.join(d, "t.md"), os.path.join(d, "s.json")
        open(task, "w").write("x")
        json.dump({"type": "object"}, open(schema, "w"))
        argv = ["x", "--name", "n", "--task-file", task, "--schema-file", schema,
                "--use-pane", "p", "--gh-user", "u", "--cwd", d, "--box", os.path.join(d, "box")]
        out = io.StringIO()
        patches = [mock.patch.object(sys, "argv", argv),
                   mock.patch.object(hd, "agent_status", return_value=None),
                   mock.patch.object(hd, "herdr", side_effect=self.fake_herdr),
                   mock.patch.object(hd, "wait_shell_ready"),
                   mock.patch.object(hd.time, "sleep")]
        if ensure is not None:
            patches.append(mock.patch.object(hd, "ensure_agent", side_effect=ensure))
        for p in patches:
            p.start()
        try:
            with redirect_stdout(out):
                try:
                    hd.main()
                except SystemExit as e:
                    return e.code, out.getvalue()
        finally:
            for p in reversed(patches):
                p.stop()
        raise AssertionError("main() 沒有結束")


class UnexpectedErrorJsonTest(unittest.TestCase):
    def test_start_error_emits_json_with_herdr_code(self):
        run = DriveRun([herdr_error(["agent", "start", "n"], "agent_pane_not_found", "agent target pane p not found")])
        code, out = run.main()
        self.assertNotEqual(code, 0)
        self.assertNotIn(code, (3, 5))
        o = json.loads(out)
        self.assertEqual(o["status"], "failed")
        self.assertEqual(o["code"], "agent_pane_not_found")
        self.assertIn("agent_pane_not_found", o["error"])

    def test_any_exception_emits_json(self):
        code, out = DriveRun([]).main(ensure=ValueError("壞掉的設定"))
        self.assertNotIn(code, (0, 3, 5))
        o = json.loads(out)
        self.assertEqual(o["status"], "failed")
        self.assertIn("壞掉的設定", o["error"])
        self.assertTrue(o["reason"])

    def test_error_json_redacts_secrets_and_home_paths(self):
        tok = "ghp_" + "d" * 36
        home = os.path.join("/home", "someone", "ws", "src")
        win = "C:" + "\\" + "Users" + "\\" + "someone" + "\\" + "box"
        run = DriveRun([herdr_error(["agent", "start", "n", "--cwd", home], "agent_pane_not_found",
                                    f"pane at {home} with {tok} and {win}")])
        _, out = run.main()
        self.assertNotIn(tok, out)
        self.assertNotIn("someone", out)
        self.assertIn("agent_pane_not_found", json.loads(out)["code"])


def unavailable():
    return herdr_error(["agent", "start", "n"], "server_unavailable", "server is restarting")


def ensure(run, status=None):
    a = mock.Mock(name="args", use_pane="p", gh_user="u", cwd="/w", kind="claude")
    a.name = "n"
    with mock.patch.object(hd, "agent_status", side_effect=status or (lambda n: None)), \
            mock.patch.object(hd, "herdr", side_effect=run.fake_herdr), \
            mock.patch.object(hd, "wait_shell_ready"), \
            mock.patch.object(hd.time, "sleep") as sleep:
        hd.ensure_agent(a)
    return sleep


class StartRetryTest(unittest.TestCase):
    def test_server_unavailable_is_retried_until_start_succeeds(self):
        run = DriveRun([unavailable(), unavailable(), None])
        sleep = ensure(run)
        self.assertEqual(run.starts, 3)
        self.assertTrue(sleep.called)

    def test_connection_failure_text_is_retried(self):
        run = DriveRun([RuntimeError("herdr agent start n 失敗：failed to connect to server: connection refused"), None])
        ensure(run)
        self.assertEqual(run.starts, 2)

    def test_retries_are_bounded_and_keep_the_code(self):
        run = DriveRun([unavailable() for _ in range(50)])
        code, out = run.main()
        self.assertGreater(run.starts, 1)
        self.assertLessEqual(run.starts, 5)
        self.assertNotIn(code, (0, 3, 5))
        self.assertEqual(json.loads(out)["code"], "server_unavailable")

    def test_non_retryable_error_is_reported_at_once(self):
        run = DriveRun([herdr_error(["agent", "start", "n"], "agent_pane_not_found", "agent target pane p not found"), None])
        code, out = run.main()
        self.assertEqual(run.starts, 1)
        self.assertEqual(json.loads(out)["code"], "agent_pane_not_found")

    def test_blocked_start_is_never_retried(self):
        run = DriveRun([RuntimeError("herdr agent start n 失敗：agent_not_ready: blocked during startup"), None])
        code, out = run.main()
        self.assertEqual(run.starts, 1)
        self.assertEqual(code, 3)
        self.assertEqual(json.loads(out)["status"], "blocked")

    def test_stops_retrying_once_the_agent_exists(self):
        seen = iter([None, "idle"])
        run = DriveRun([unavailable(), None])
        ensure(run, status=lambda n: next(seen, "idle"))
        self.assertEqual(run.starts, 1)


if __name__ == "__main__":
    unittest.main()
