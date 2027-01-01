import hashlib
import json
import unittest
from pathlib import Path

import _paths
import handoff
import lead
import lead_run
from test_handoff_precheck import BROKEN, PROSE
from test_lead_local_decisions import CleanupIO
from test_lead_run import make
from test_red_by_tester_chain import CHAIN, chain_drive, val


def reply_file(argv, task, reply, body):
    schema = json.loads(Path(val(argv, "--schema-file")).read_text())
    digest = hashlib.sha256((task + json.dumps(schema, sort_keys=True)).encode()).hexdigest()[:16]
    stem = Path(val(argv, "--box")) / (val(argv, "--name") + "." + digest)
    Path(f"{stem}.comment.md").write_text(body)
    Path(f"{stem}.result.json").write_text(json.dumps(json.loads(reply[1])["result"]))


class Inbox(CleanupIO):
    unknown = 0

    def __init__(self):
        super().__init__()
        self.sent = []

    def worker_record(self, issue, pr, body, head, **kwargs):
        self.sent.append(body)


class LeadPrecheck(unittest.TestCase):
    def run_flow(self, io, dispatch):
        runner, _, _ = make(_paths.tmpdir(), drive=dispatch, io=io, resolved=CHAIN,
                            patch_id_fn=lambda: io.head)
        runner.bind(io)
        return lead_run.exit_code(lead.run_issue(7, io, max_failures=3)["status"])

    def test_only_corrected_review_reaches_publication(self):
        for bad in ("tool", PROSE, BROKEN):
            with self.subTest(bad=bad):
                io, drive = Inbox(), chain_drive()
                valid = []

                def dispatch(argv):
                    reply = drive(argv)
                    name = val(argv, "--name")
                    if "review-spec" in name:
                        task = drive.tasks[name][-1]
                        block = handoff.parse(task)
                        valid.append(handoff.render(PROSE, block))
                        invalid = handoff.render(PROSE, dict(block, next="Codex")) if bad == "tool" else bad
                        reply_file(argv, task, reply, invalid if len(valid) == 1 else valid[-1])
                    return reply

                code = self.run_flow(io, dispatch)
                self.assertEqual(io.sent, [valid[-1]])
                self.assertEqual(code, 0, io.records[-1:])
