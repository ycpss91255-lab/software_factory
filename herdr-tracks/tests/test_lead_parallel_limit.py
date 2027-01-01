import json

from test_lead_parallel_quota import ParallelCase


class ParallelLimitTest(ParallelCase):
    def test_running_and_completed_spec_preserve_other_limit(self):
        self.update(80)
        path = self.root / "settings/role_switch.json"
        data = json.loads(path.read_text())
        data["value"]["priority"].update(coding=["agy", "codex"], final_review=["codex", "claude"])
        path.write_text(json.dumps(data))
        record = self.box / "quota-codex.json"
        answer = self.answer
        observed = []

        def observe(argv):
            if self.calls[-1][0] == "review-final":
                observed.append(record.exists())
            return answer(argv)

        self.answer = observe
        rc, result = self.parallel(None, extra_poll=True)
        self.assertEqual(rc, 0, result)
        self.assertEqual(self.calls[0], ("builder", "agy"))
        self.assertEqual(self.calls.count(("review-spec", "codex")), 3)
        self.assertIn(("review-standards", "agy"), self.calls)
        self.assertEqual(self.calls.count(("review-standards", "codex")), 1, self.calls)
        self.assertEqual(observed, [True], self.calls)
        self.assertTrue(record.exists())
        self.assertEqual([k for r, k in self.calls if r == "review-final"], ["claude"])
