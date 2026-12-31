import hashlib
import json
from pathlib import Path

import _paths
import team_layout
import test_lead_run_retire_writers as layout
from test_lead_run import make
from test_red_by_tester_chain import CHAIN, WROTE


class PaneRetryTest(layout.Base):
    def test_retry_tester_after_reclaiming_completed_writers_without_finished_marks(self):
        drive = layout.SlotDrive(self.fh, self.box)
        attempts = []

        def dispatch(argv):
            name = layout.val(argv, "--name")
            if "test-writer" in name:
                task = Path(layout.val(argv, "--task-file")).read_text(encoding="utf-8")
                schema = json.loads(Path(layout.val(argv, "--schema-file")).read_text(encoding="utf-8"))
                digest = hashlib.sha256((task + json.dumps(schema, sort_keys=True)).encode()).hexdigest()[:16]
                path = Path(self.box) / f"{name}.{digest}.result.json"
                path.write_text(json.dumps(dict(WROTE, needs_decision="none")), encoding="utf-8")
            if name.endswith("-tester"):
                if not attempts:
                    self.seed(layout.WRITERS[:2])
                    team_layout.save_table(self.box, 7, dict(self.table(), finished=[]))
            response = drive(argv)
            if name.endswith("-tester"):
                attempts.append((list(argv), response[0]))
                if len(attempts) == 1:
                    self.assertIn("tester 未建立", response[1])
            return response

        runner, _, _ = make(self.tmp, drive=dispatch, resolved=CHAIN, herdr_run=self.fh, clock=lambda: 100.0)
        result = runner.verify(7)
        self.assertEqual(len(attempts), 2, result)
        self.assertEqual(attempts[1], (attempts[0][0], 0), result)
