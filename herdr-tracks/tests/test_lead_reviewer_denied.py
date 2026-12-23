from test_approve_in_process import ApprovalCase


class ReviewerDeniedTest(ApprovalCase):
    def test_denied_reviewer_changes_command_and_the_round_finishes(self):
        self.completed(self.scenario({"review-spec": ["git push origin HEAD", "git status"],
                                      "review-standards": ["git diff"]}))
        self.assertEqual([key for name, key in self.screen.keys if name == "i7-codex-review-spec"], ["esc", "y"])
        self.assertEqual([key for name, key in self.screen.keys if name == "i7-codex-review-standards"], ["y"])

    def test_review_spec_repeated_denial_waits_without_resending(self):
        tmp = self.scenario({"review-spec": ["git push origin HEAD"] * 2 + ["git status"]})
        self.completed(tmp)
        self.assertEqual(self.screen.keys, [("i7-codex-review-spec", "esc"), ("i7-codex-review-spec", "y")])
        self.assertGreater(self.screen.waited, 0)
