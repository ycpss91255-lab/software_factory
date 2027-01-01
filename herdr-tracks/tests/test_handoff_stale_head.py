import hashlib
import json
from pathlib import Path
import unittest

import _paths  # noqa: F401
import lead_io
import lead_run
from _snapshot_gh import snapshot_reply
from test_lead_run import GOOD_BODY, GOOD_ISSUE, make
from test_review_handoff_gate import BAD, HEAD
from test_two_stage_review import FINAL_FIXES, FINAL_PASS, TWO, two_stage


class HandoffHeadTest(unittest.TestCase):
    def setUp(self):
        self.head = HEAD
        self.reviews = []
        self.sent = []
        self.moves = []
        self.team = two_stage(final=(FINAL_FIXES, FINAL_PASS))
        client = lead_io.LeadIO("o/r", "lead-acct", run=self.gh, box=self.team.box)
        client.pr_snapshot = lambda pr: lead_run.fetch_snapshot(client, "o/r", pr)
        self.runner, _, _ = make(self.team.tmp, io=client, resolved=TWO, drive=self.worker,
                                 herdr_run=self.team.fh, patch_id_fn=lambda: self.head)

    def gh(self, cmd, env=None, stdin=None):
        op = cmd[1:3]
        if op == ["auth", "token"]:
            return 0, cmd[-1]
        if op == ["api", "user"]:
            return 0, env["GH_TOKEN"]
        if op == ["issue", "view"]:
            return 0, json.dumps(dict(body=GOOD_ISSUE, comments=[], labels=[], state="OPEN", title="demo"))
        if op == ["pr", "diff"]:
            return 0, ""
        if op == ["pr", "view"]:
            return 0, json.dumps(dict(title="demo", body=GOOD_BODY, headRefOid=self.head, number=12,
                                      state="OPEN", baseRefName="agent", headRefName=self.runner.branch))
        if any("/compare/" in part for part in cmd):
            return 0, json.dumps(dict(behind_by=0))
        if op == ["api", "graphql"]:
            return 0, snapshot_reply(op, dict(commits=[dict(oid=self.head)], reviews=self.reviews))
        if f"repos/o/r/commits/{self.head}" in cmd:
            author = dict(email="bld@users.noreply.github.com")
            return 0, json.dumps(dict(commit=dict(message="docs(x): 說明（#7）", author=author), files=[]))
        if any("/statuses" in part for part in cmd):
            return 0, self.team.io.gh(*cmd[1:])
        if op == ["pr", "review"]:
            self.sent.append((self.head, stdin))
            self.review(stdin, "fin-acct" if "final-r1" in stdin else "rev")
        if op == ["issue", "comment"]:
            return 0, "https://example.org/issues/7#issuecomment-1"
        return 0, "[]"

    def review(self, body, login):
        self.reviews.append(dict(body=body, author=dict(login=login), state="COMMENTED",
                                 submittedAt=f"2026-12-08T02:00:{len(self.reviews):02d}Z"))

    def worker(self, argv):
        answer = self.team.drive(argv)
        name = argv[argv.index("--name") + 1]
        task = Path(argv[argv.index("--task-file") + 1]).read_text()
        if "不重做審查" in task:
            schema = json.loads(Path(argv[argv.index("--schema-file") + 1]).read_text())
            digest = hashlib.sha256((task + json.dumps(schema, sort_keys=True)).encode()).hexdigest()[:16]
            record = json.loads(task.rsplit("```json", 1)[1].split("```")[0])
            record.update(status="ok", next="交給 lead")
            axis = "final" if "final" in name else "spec"
            body = f"結論：{axis}-r1 https://example.org/issues/7\n\n```json\n{json.dumps(record)}\n```"
            (Path(self.team.box) / f"{name}.{digest}.comment.md").write_text(body)
            if self.moves:
                self.head = self.moves.pop(0)
        return answer

    def repair(self, axes):
        first = self.runner.verify(7)
        self.assertIn("IndexError", first.get("feedback", ""), first)
        self.runner.fix(7, first["feedback"])
        self.head = "d" * 40
        for axis in axes:
            self.review(f"## {axis}-r1\n\n```json\n{json.dumps(BAD)}\n```", "fin-acct" if axis == "final" else "rev")
        gate = self.runner.verify(7)
        self.assertIn("handoff_schema", gate["feedback"])
        self.runner.fix(7, gate["feedback"])
        return self.runner.verify(7)

    def test_both_reviewers_repair_on_builder_head_and_start_next_round(self):
        result = self.repair(["spec", "final"])
        self.assertEqual(len(self.sent), 2, result)
        for axis in ("spec", "final"):
            head, body = next(pair for pair in self.sent if f"{axis}-r1" in pair[1])
            self.assertEqual(head, "d" * 40)
            self.assertIn(head, body)
        self.assertEqual(result.get("review"), "pass", result)
