import json
from unittest import mock

from test_approve_in_process import ApprovalCase, Screens


class ReviewTimeline(Screens):
    def __init__(self, prompts):
        super().__init__(prompts)
        self.now = 1000

    def drive(self, argv):
        name = argv[argv.index("--name") + 1]
        pending = self.prompts.get(name.split("-", 2)[2])
        event = pending[0] if pending else None
        rc, out = super().drive(argv)
        if rc != 3:
            return rc, out
        data = json.loads(out)
        if isinstance(event, int):
            self.now += event
            data.update(reason="unknown", screen="正在處理")
        else:
            data["screen"] = f"第 {self.polls} 次執行\n" + data["screen"]
        next(a for a in self.agents if a["name"] == name)["screen"] = data["screen"]
        return rc, json.dumps(data)


class ReviewerResumeTest(ApprovalCase):
    def check_review(self, events, count):
        tmp = self.scenario({})
        self.screen = ReviewTimeline({"review-spec": events})
        with mock.patch("time.time", lambda: self.screen.now):
            self.completed(tmp)
        self.assertEqual(self.screen.keys, [("i7-codex-review-spec", "y")] * count)
        entries = [json.loads(line) for line in self.audit.read_text().splitlines()]
        self.assertEqual([(e["action"], e["role"], e["target"]) for e in entries],
                         [("approved", "reviewer", "git status")] * count)

    def test_reviewer_same_command_again_is_approved_and_finishes(self):
        self.check_review(["git status"] * 2, 2)

    def test_reviewer_unknown_after_approval_recovers_and_finishes(self):
        self.check_review(["git status", 0, 89], 1)
