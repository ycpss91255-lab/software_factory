import tempfile
import unittest

import _paths
import lead_run
import test_lead_run as fixture


class ProbeAcceptance(unittest.TestCase):
    def test_task_gives_probe_command(self):
        with tempfile.TemporaryDirectory() as box:
            runner, _, _ = fixture.make(box)
            runner.ctx.update(round=1, head="a" * 40, pr=12)
            task = runner.review_task("tester", 12)
            self.assertTrue(any("tools/probe.py" in line and "--head " + "a" * 40 in line
                                for line in task.splitlines()), "缺少指定 head 的反例指令")
