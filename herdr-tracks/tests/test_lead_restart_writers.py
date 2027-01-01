import json
from pathlib import Path

from test_lead_run_retire_writers import Base, WROTE, rr


class RestartWritersTest(Base):
    def save(self, key, content, digest="0123456789abcdef"):
        name = self.name_of(key)
        state = Path(self.box, f"{name}.state.json")
        state.write_text(json.dumps({"hash": digest, "phase": "done"}), encoding="utf-8")
        path = Path(self.box, f"{name}.{digest}.result.json")
        if content is not None:
            path.write_text(content, encoding="utf-8")
        return path

    def resume(self):
        rr.update_state(self.box, 7, writer_cycle=2)
        runner = self.runner()
        runner.ctx.update(pr=12, built=True)
        return runner.verify(7)

    def test_release_both_idle_writers_before_review_after_restart(self):
        keys = ("tester#2", "tester#5")
        self.seed(("builder", *keys))
        panes = {self.table()["slots"][key] for key in keys}
        paths = [self.save(key, json.dumps(WROTE)) for key in keys]
        result = self.resume()
        self.assertNotIn("blocker", result, result)
        self.assertIn("i7-claude-tester", self.drive.finished_at_start)
        for slots in self.drive.slots_at.values():
            self.assertTrue(set(keys).isdisjoint(slots), slots)
        self.assertTrue(panes.isdisjoint(self.live()))
        for path in paths:
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), WROTE)

    def check_retained(self, content, working=False):
        self.seed(("builder", "tester#4", "tester#5"))
        pane = self.table()["slots"]["tester#4"]
        self.save("tester#4", json.dumps(WROTE), "fedcba9876543210")
        self.save("tester#4", content)
        self.save("tester#5", json.dumps(WROTE))
        if working:
            next(a for a in self.fh.agents if a["pane_id"] == pane)["agent_status"] = "working"
        result = self.resume()
        self.assertEqual(self.table()["slots"].get("tester#4"), pane)
        self.assertIn(pane, self.live())
        self.assertNotIn("tester#5", self.table()["slots"])
        self.assertNotIn("blocker", result, result)

    def test_missing_result_ignores_old_success(self):
        self.check_retained(None)

    def test_invalid_result_ignores_old_success(self):
        self.check_retained("{")

    def test_blocked_writer_keeps_slot(self):
        self.check_retained(json.dumps(dict(WROTE, status="blocked_real")))

    def test_working_writer_keeps_slot_despite_done_result(self):
        self.check_retained(json.dumps(WROTE), working=True)

    def test_previous_cycle_writer_without_result_keeps_slot(self):
        self.seed(("builder", "tester#2", "tester#5"))
        pane = self.table()["slots"]["tester#2"]
        self.save("tester#2", None)
        self.save("tester#5", json.dumps(WROTE))
        result = self.resume()
        self.assertEqual(self.table()["slots"].get("tester#2"), pane)
        self.assertIn(pane, self.live())
        self.assertNotIn("tester#5", self.table()["slots"])
        self.assertNotIn("blocker", result, result)

    def test_writer_awaiting_approval_keeps_slot_despite_done_result(self):
        self.seed(("builder", "tester#4", "tester#5"))
        pane = self.table()["slots"]["tester#4"]
        for key in ("tester#4", "tester#5"):
            self.save(key, json.dumps(WROTE))
        next(a for a in self.fh.agents if a["pane_id"] == pane)["agent_status"] = "blocked"
        result = self.resume()
        self.assertEqual(self.table()["slots"].get("tester#4"), pane)
        self.assertIn(pane, self.live())
        self.assertNotIn("tester#5", self.table()["slots"])
        self.assertNotIn("blocker", result, result)
