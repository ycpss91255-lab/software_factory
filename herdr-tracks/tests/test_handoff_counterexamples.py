import unittest

import _paths
import handoff
import lead
import lead_run
from test_lead_handoff_precheck import MergeInbox, reply_file
from test_lead_run import make, ok
from test_red_by_tester_chain import chain_drive, val
from test_two_stage_review import FINAL_PASS, TWO


class MergeCounterexamples(unittest.TestCase):
    def run_merge(self, roles, mixed=False, repeat=False):
        io, drive = MergeInbox(), chain_drive()
        drive.on("review-final", ok(FINAL_PASS))
        blocks = {}

        def bad(role, index):
            author, block = blocks[role]
            invalid = dict(block, head_sha=io.head, blockers=[f"Codex https://example.org/issues/{index}"])
            body = handoff.render(f"{role}-r1", invalid)
            if mixed:
                body += "\n" + handoff.render("tester-r1", blocks["tester"][1])
            return dict(author=author, body=body)

        def dispatch(argv):
            reply = drive(argv)
            name = val(argv, "--name")
            task = drive.tasks[name][-1]
            role = next((r for r in ("builder", "tester", "final") if r in name), None)
            if "不重做審查" in task or "只補一則合格" in task:
                body = handoff.render(f"結論：{role}-r1 補交 https://example.org/issues/7", handoff.parse(task))
                reply_file(argv, task, reply, body)
            elif role:
                blocks[role] = val(argv, "--gh-user"), handoff.parse(task)
                if role == "final":
                    io.snap = dict(io.snap, comments=[bad(r, 1) for r in roles])
                    if "final" not in roles:
                        author, block = blocks["final"]
                        io.snap["comments"].append(dict(author=author, body=handoff.render("final-r1", block)))
            return reply

        if repeat:
            publish = io.worker_record

            def record(*args, **kwargs):
                publish(*args, **kwargs)
                if len(io.sent) <= 4:
                    io.snap["comments"].append(bad(roles[0], len(io.sent) + 1))

            io.worker_record = record

        runner, _, _ = make(_paths.tmpdir(), drive=dispatch, io=io, resolved=TWO, patch_id_fn=lambda: io.head)
        runner.bind(io)
        code = lead_run.exit_code(lead.run_issue(7, io, max_failures=3)["status"])
        return code, io

    def test_only_invalid_roles_supplement_before_merge(self):
        for roles, mixed in [(("final",), False), (("builder",), False), (("tester",), False),
                             (("final", "builder"), False), (("final",), True)]:
            with self.subTest(roles=roles, mixed=mixed):
                code, io = self.run_merge(roles, mixed)
                self.assertEqual(code, 0, io.records[-1:])
                self.assertCountEqual([body.split("-r1")[0] for body in io.sent],
                                      [f"結論：{role}" for role in roles])
                self.assertFalse(any("合併閘門拒絕" in body for body in io.issue_comments(7)))

    def test_new_bad_comment_after_each_supplement_stops_at_three(self):
        code, io = self.run_merge(("final",), repeat=True)
        self.assertEqual(code, 2, io.records[-1:])
        self.assertEqual(len(io.sent), 3, io.records[-1:])
        self.assertIn("補交接", io.issue_comments(7)[-1])
