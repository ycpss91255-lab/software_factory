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


if __name__ == "__main__":
    unittest.main()
