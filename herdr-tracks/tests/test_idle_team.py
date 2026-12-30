import fcntl
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(__file__))
from test_team_layout import Base, tl  # noqa: E402
import coordinator  # noqa: E402


class IdleTeam(Base):
    def setUp(self):
        super().setUp()
        root = Path(self.box)
        self.state = str(root / "state.json")
        work = root / "worktree" / "7" / "demo"
        work.mkdir(parents=True)
        self.files = {
            work / "draft": "未提交",
            root / "lead-7.state.json": '{"round":2,"pr":17,"branch":"fix/7-demo"}',
            root / "i7-claude-tester.1234567890abcdef.result.json": '{"status":"done"}',
        }
        for path, content in self.files.items():
            path.write_text(content)
        config = str(root / "sf.toml")
        Path(config).touch()
        table = coordinator.StatusTable()
        table.dispatched(7, 1000, config=config, box=self.box)
        self.command = coordinator.lead_run_command(config, 7, "demo", self.box, str(work))
        table.rows[7]["lead_command"] = self.command
        table.save(self.state)

    def start_team(self):
        self.slots = self.team(("builder", "tester"))
        for role, pane in self.slots.items():
            self.fh.add_agent(f"i7-claude-{role}", pane)
            self.fh.agents[-1]["agent_status"] = "idle"

    def cli(self, *args):
        self.assertEqual(coordinator.main([*args, "--state", self.state], run=self.fh), 0)

    def pause(self):
        self.cli("pause", "--issue", "7", "--reason", "等待決定")

    def preserved(self):
        for path, content in self.files.items():
            self.assertEqual(path.read_text(), content)

    def released(self):
        self.preserved()
        self.assertFalse(self.fh.tabs)
        self.assertFalse(self.fh.agents)
        table = tl.load_table(self.box, 7)[0] or {}
        self.assertFalse(table.get("slots"))
        self.assertFalse(table.get("column"))

    def test_pause_releases_entire_team_and_preserves_work(self):
        self.start_team()
        self.pause()
        self.released()

    def test_close_after_work(self):
        self.defer("builder")

    def test_close_after_lead_lock(self):
        self.defer("lead_run")

    def defer(self, busy):
        self.start_team()
        with open(Path(self.box) / "lead-7.lock", "w") as lock:
            if busy == "lead_run":
                fcntl.flock(lock, fcntl.LOCK_EX)
            else:
                self.fh.agents[1]["agent_status"] = "working"
            self.pause()
            self.cli("sweep", "--close", "--box", self.box)
            self.assertEqual(self.table()["slots"], self.slots)
            self.assertCountEqual(self.fh.rects(self.tid())[0], self.slots.values())
        self.fh.agents[1]["agent_status"] = "idle"
        self.cli("sweep", "--close", "--box", self.box)
        self.released()

    def test_resume_recreates_lead_with_saved_command(self):
        self.pause()
        self.cli("resume", "--issue", "7")
        self.preserved()
        self.assertIn("i7", [tab["label"] for tab in self.fh.tabs.values()])
        lead = self.table()["slots"]["lead"]
        self.assertIn(lead, self.fh.rects(self.tid())[0])
        self.assertEqual(sum(lead in call and self.command in " ".join(call)
                             for call in self.fh.calls), 1)

    def test_finished_review_releases_slots_and_reuses_builder(self):
        slots = self.team(("builder", "tester", "reviewer-spec", "reviewer-standards", "reviewer-final"))
        roles = list(slots)[2:]
        for role, pane in slots.items():
            self.fh.add_agent(f"i7-claude-{role}", pane)
            self.fh.agents[-1]["agent_status"] = "done" if role in roles else "idle"
        tl.mark_finished("i7", self.box, roles, run=self.fh)
        kept = {key: slots[key] for key in ("lead", "builder")}
        self.assertEqual(self.table()["slots"], kept)
        self.assertCountEqual(self.fh.rects(self.tid())[0], kept.values())
        self.assertEqual(self.ens("builder")["pane_id"], slots["builder"])
        self.assertEqual(len(self.fh.agents), 2)
        log = Path(tl.log_path(self.box, 7)).read_text()
        for role in roles:
            self.assertIn(role, log)
            self.assertIn(slots[role], log)
            kept[role] = self.ens(role)["pane_id"]
            self.assertNotEqual(kept[role], slots[role])
        self.assert_review_columns(kept, ("reviewer-final",))
