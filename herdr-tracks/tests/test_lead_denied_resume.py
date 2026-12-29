from test_approve_in_process import ApprovalCase


class DeniedResumeTest(ApprovalCase):
    def test_denied_command_is_cancelled_and_worker_can_continue(self):
        self.completed(self.scenario({"builder": ["git push origin HEAD", "git status"]}))
        self.assertEqual(self.screen.keys, [("i7-codex-builder", "esc"), ("i7-codex-builder", "y")])

    def test_builder_repeated_denial_waits_without_resending(self):
        tmp = self.scenario({"builder": ["git push origin HEAD"] * 2 + ["git status"]})
        self.completed(tmp)
        self.assertEqual(self.screen.keys, [("i7-codex-builder", "esc"), ("i7-codex-builder", "y")])
        self.assertGreater(self.screen.waited, 0)
