import subprocess
import unittest
from unittest.mock import patch

import _paths
import lead_run
import test_lead_local_decisions as local
from test_lead_run import GOOD_BUILD, ok
from test_red_by_tester_chain import WROTE, chain_drive, names


class StalledWriterTest(unittest.TestCase):
    def test_classified_stall_with_blockers_continues_same_writer_to_completion(self):
        case = local.LocalDecisionTest()
        case.setUp()
        case.drive = chain_drive([ok(GOOD_BUILD)])
        stalled = dict(WROTE, status="stalled", blockers=["停止"], red_commits=[], needs_decision="none")
        case.drive.on("test-writer", ok(stalled), ok(WROTE))

        def launch(argv, **kwargs):
            self.assertEqual(argv[:2], ["claude", "-p"])
            return subprocess.CompletedProcess(argv, 0, "", "")

        with patch("subprocess.run", launch), patch.object(lead_run.Runner, "autonomous", True):
            result = case.run_issue()
        writers = [name for name in names(case.drive) if "test-writer" in name]
        self.assertEqual(writers[:2], [writers[0]] * 2, result)
        case.assert_completed(result)
