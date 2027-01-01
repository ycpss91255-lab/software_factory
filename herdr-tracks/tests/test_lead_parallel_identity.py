from pathlib import Path

from test_lead_parallel_quota import ParallelCase


class ParallelIdentityTest(ParallelCase):
    def test_running_spec_keeps_its_agent_and_task_after_other_switch(self):
        sent = []
        drive = self.screen.drive

        def record(argv):
            name = argv[argv.index("--name") + 1]
            if name.endswith("-review-spec"):
                task = Path(argv[argv.index("--task-file") + 1]).read_text()
                sent.append((name, argv[argv.index("--kind") + 1], task))
            return drive(argv)

        self.screen.drive = record
        rc, result = self.parallel(None, extra_poll=True)
        self.assertEqual(rc, 0, result)
        self.assertIn(("review-standards", "claude"), self.calls)
        self.assertEqual([(name, kind) for name, kind, _ in sent], [("i7-codex-review-spec", "codex")] * 3)
        self.assertEqual(len({task for _, _, task in sent}), 1)
