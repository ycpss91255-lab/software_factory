import unittest
from unittest.mock import patch

import _paths
import lead
import test_approve_in_process as approvals
import test_lead_run as tlr
from test_lead_run_sync_limit import BehindIO
from test_major_ack import Delivery
from test_red_by_tester_chain import CHAIN, chain_drive
from test_team_fills_sections import EXAMPLE, ROOT, verify


class QuietTasksTest(unittest.TestCase):
    def test_shared_chat_rule_preserves_evidence(self):
        io = BehindIO()
        io.conflicts = 0
        stopped = dict(tlr.GOOD_BUILD, status="tests_wrong", needs_decision="seam",
                       pr="", blockers=["新增 Test seam"])
        runner, _, _ = tlr.make(_paths.tmpdir(), io=io, resolved=CHAIN,
                                drive=chain_drive([tlr.ok(stopped)]), patch_id_fn=lambda: io.head)
        runner.autonomous = True
        runner.bind(io)
        with patch("subprocess.run") as launch:
            launch.return_value.returncode = 1
            lead.run_issue(7, io, max_failures=1)
        launch.assert_called_once()
        argv = launch.call_args.args[0]
        self.assertEqual(argv[:2], ["claude", "-p"])
        case = approvals.ApprovalCase()
        tmp = case.scenario({})
        case.screen = Delivery(case.audit, 127)
        case.cli(tmp)
        self.assertEqual(len(case.screen.launches), 1)
        _, drive, _ = verify(tlr.GOOD_ISSUE + ROOT, EXAMPLE)
        research = [items[0] for name, items in drive.tasks.items() if "research" in name]
        self.assertEqual(len(research), 1)
        runner.ctx.update(pr=12, round=2, head="a" * 40)
        tasks = {
            "lead-stop": argv[2],
            "lead-major": case.screen.launches[0][1],
            "researcher": research[0],
            "writer": runner.writer_task({"order": 1, "gh_user": "tw"}, None),
            "builder": runner.build_task(),
            "final": runner.final_task(2, [], {}),
        }
        for axis in ("spec", "standards", "tester"):
            tasks[axis] = runner.review_task(axis, 12)
        rule = ("- 對話：不寫開場、計畫、進度說明、逐步解說與結尾摘要，不重貼指令輸出、檔案內容或交接全文。"
                "照常核對，發現與根據寫入結果檔欄位，不在對話重述。結束時只回覆 DONE。")
        for role, task in tasks.items():
            with self.subTest(role=role):
                lines = [line for line in task.splitlines() if "DONE" in line]
                self.assertEqual(lines, [rule])
                self.assertLessEqual(len(lines[0]), 200)
                self.assertNotIn("i-have-adhd", task.lower())
