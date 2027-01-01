import json

from test_lead_parallel_quota import ParallelCase


class ParallelDelayTest(ParallelCase):
    def wait(self, seconds):
        super().wait(seconds)
        if self.calls.count(("review-spec", "codex")) == 1:
            self.assertLessEqual(seconds, 60, self.calls)

    def test_running_spec_is_collected_before_other_limit_resets(self):
        reset = self.now + 600
        rc, result = self.parallel(reset)
        self.assertEqual(rc, 0, (result, self.calls))
        self.assertEqual([k for r, k in self.calls if r == "review-spec"], ["codex", "codex"])
        self.assertEqual([k for r, k in self.calls if r == "review-standards"], ["codex", "claude"])
        self.assertEqual(json.loads((self.box / "quota-codex.json").read_text())["reset_at"], reset)
        self.assertEqual(self.screen.labels, [])
