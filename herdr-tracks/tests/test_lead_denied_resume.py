from test_approve_in_process import ApprovalCase


class DeniedResumeTest(ApprovalCase):
    def test_denied_command_is_cancelled_and_worker_can_continue(self):
        self.completed(self.scenario({"builder": ["git push origin HEAD", "git status"]}))
        self.assertEqual(self.screen.keys, [("i7-codex-builder", "esc"), ("i7-codex-builder", "y")])
