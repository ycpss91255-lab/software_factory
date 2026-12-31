import subprocess
import unittest
from unittest.mock import patch

import _paths
import lead_run
import test_lead_local_decisions as local
from test_lead_run import GOOD_ISSUE


class SeamChangeTest(unittest.TestCase):
    def test_only_adding_a_missing_seam_launches_lead(self):
        section = "## Test seams\n- 介面：介面X.py｜抓得到：A｜抓不到：B\n\n"
        for replacement, expected in [("", 1), ("## Test seams\n- 介面：介面X.py\n\n", 0)]:
            with self.subTest(replacement=replacement):
                case = local.LocalDecisionTest()
                case.setUp()
                case.io.body = GOOD_ISSUE.replace(section, replacement)
                launches = []

                def launch(argv, **kwargs):
                    launches.append(argv[:2])
                    return subprocess.CompletedProcess(argv, 1, "", "")

                with patch("subprocess.run", launch), patch.object(lead_run.Runner, "autonomous", True):
                    result = case.run_issue()
                self.assertIn(lead_run.exit_code(result["status"]), (2, 3), result)
                self.assertEqual(launches, [["claude", "-p"]] * expected, result)
