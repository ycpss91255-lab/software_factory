import io
import os
import sys
import unittest
from contextlib import redirect_stdout
from unittest import mock

import _paths  # noqa: F401
import herdr_drive as hd  # noqa: E402


class DispatchReturnsTest(unittest.TestCase):
    TURN_S = 600

    def test_poll_zero_dispatch_returns_once_the_agent_has_started(self):
        tmp = _paths.tmpdir()
        paths = {k: os.path.join(tmp, k) for k in ("task.md", "schema.json")}
        for path in paths.values():
            with open(path, "w", encoding="utf-8") as f:
                f.write("{}")
        spent = []

        def fake_herdr(*a, **k):
            if a[:2] == ("agent", "prompt"):
                states = [a[i + 1] for i, x in enumerate(a) if x == "--until"] or ["idle", "done", "blocked"]
                spent.append(1 if "working" in states else self.TURN_S)
            return {}
        argv = ["herdr_drive.py", "--name", "i7-claude-tester", "--task-file", paths["task.md"], "--schema-file",
                paths["schema.json"], "--tab", "i7", "--kind", "claude", "--box", tmp, "--cwd", tmp, "--poll-s", "0"]
        out = io.StringIO()
        with mock.patch.object(sys, "argv", argv), mock.patch.object(hd, "ensure_agent"), \
                mock.patch.object(hd, "herdr", side_effect=fake_herdr), \
                mock.patch.object(hd, "agent_status", return_value="working"), \
                mock.patch.object(hd, "screen", return_value=""), \
                mock.patch.object(hd, "box_in_worktree", return_value=False), \
                mock.patch.object(hd.time, "sleep"), redirect_stdout(out), self.assertRaises(SystemExit) as cm:
            hd.main()
        self.assertEqual(cm.exception.code, 5, out.getvalue())
        self.assertEqual(len(spent), 1)
        self.assertLess(spent[0], self.TURN_S)


if __name__ == "__main__":
    unittest.main()
