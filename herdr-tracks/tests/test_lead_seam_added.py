import subprocess
import unittest
from unittest.mock import patch

import _paths
import lead_run
import test_lead_local_decisions as local
from test_lead_restart import lead_decision
from test_lead_run import GOOD_ISSUE


class SeamAddedTest(unittest.TestCase):
    def test_missing_seam_added_by_lead_continues_to_completion(self):
        case = local.LocalDecisionTest()
        case.setUp()
        case.io.body = GOOD_ISSUE.replace("## Test seams\n- 介面：介面X.py｜抓得到：A｜抓不到：B\n\n", "")
        launches = []

        def launch(argv, **kwargs):
            launches.append(argv[:2])
            case.io.body = GOOD_ISSUE
            case.io.comment(7, lead_decision("seam"))
            return subprocess.CompletedProcess(argv, 0, "", "")

        with patch("subprocess.run", launch), patch.object(lead_run.Runner, "autonomous", True):
            result = case.run_issue()
        self.assertEqual(launches, [["claude", "-p"]], result)
        case.assert_completed(result)
