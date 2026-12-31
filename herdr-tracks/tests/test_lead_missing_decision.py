import subprocess
import unittest
from unittest.mock import patch

import _paths
import lead_run
import test_lead_local_decisions as local
from test_lead_first_outcomes import SEAM
from test_lead_restart import lead_decision
from test_lead_run import GOOD_BUILD, ok
from test_red_by_tester_chain import chain_drive


class MissingDecisionTest(unittest.TestCase):
    def test_seam_requires_a_new_lead_decision_before_resuming(self):
        for old in (False, True):
            with self.subTest(old=old):
                case = local.LocalDecisionTest()
                case.setUp()
                case.drive = chain_drive([ok(SEAM), ok(GOOD_BUILD)])
                if old:
                    case.io.comment(7, lead_decision("seam"))
                launches = []

                def launch(argv, **kwargs):
                    launches.append(argv[:2])
                    return subprocess.CompletedProcess(argv, 0, "", "")

                with patch("subprocess.run", launch), patch.object(lead_run.Runner, "autonomous", True):
                    result = case.run_issue()
                self.assertEqual(launches, [["claude", "-p"]], result)
                case.assert_escalated(result)
