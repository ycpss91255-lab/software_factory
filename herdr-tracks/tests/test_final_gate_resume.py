import unittest
from pathlib import Path

import _paths
import test_final_gate_queue as queue


class ResumeTest(unittest.TestCase):
    def test_resume_fast_forwards_before_dispatch(self):
        ws = _paths.tmpdir()
        forge = queue.GitForge(ws)
        forge.advance()
        code, result = queue.execute(ws, forge)
        self.assertEqual(forge.dispatched, [(forge.head, forge.head)], result)
        self.assertNotIn("sync", forge.events)
        self.assertEqual(code, 0, result)

    def test_resume_stops_before_dispatch_if_unreachable(self):
        ws = _paths.tmpdir()
        forge = queue.GitForge(ws)
        forge.advance()
        queue.git(forge.wt, "remote", "set-url", "origin", str(Path(ws, "missing")))
        try:
            code, result = queue.execute(ws, forge)
        except queue.lead_run.Waiting as wait:
            code, result = 5, wait.reason
        self.assertFalse([e for e in forge.events if e != "compare"])
        self.assertNotEqual(code, 0, result)
