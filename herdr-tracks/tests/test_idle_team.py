import fcntl
import io
import os
import shlex
import sys
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

sys.path.insert(0, os.path.dirname(__file__))
from test_team_layout import Base, tl  # noqa: E402
import coordinator  # noqa: E402
from init_helpers import complete_marker, fake_gh_login, state_file  # noqa: E402
from test_expand import CFG  # noqa: E402
from test_ws_code_names import configure_code  # noqa: E402


def setUpModule():
    fake_gh_login()


class IdleTeam(Base):
    def setUp(self):
        super().setUp()
        self.ws = str(Path(self.box) / "p_ws")
        self.box = str(Path(self.ws) / ".box")
        root = Path(self.box)
        root.mkdir(parents=True)
        complete_marker(self.ws)
        self.launched = []
        self.state = state_file(self.ws)
        work = Path(self.ws) / "worktree" / "7" / "demo"
        work.mkdir(parents=True)
        self.files = {
            work / "draft": "未提交",
            root / "lead-7.state.json": '{"round":2,"pr":17,"branch":"fix/7-demo"}',
            root / "i7-claude-tester.1234567890abcdef.result.json": '{"status":"done"}',
        }
        for path, content in self.files.items():
            path.write_text(content)
        self.config = str(Path(self.ws) / "sf.toml")
        Path(self.config).write_text(CFG)
        table = coordinator.StatusTable()
        table.dispatched(7, 1000, config=self.config, box=self.box)
        self.command = (f"python3 -I lead_run.py --config {self.config} --issue 7 --slug demo --ws {self.ws} --cwd {self.ws}"
                        " --base milestone/v1.2.0 --test-host=h1")
        table.rows[7]["lead_command"] = self.command
        table.save(self.state)

    def launch(self, issue, config_path, workspace, cwd, gh_user, cmd=None, box=None, **kwargs):
        self.launched.append((issue, config_path, cwd, gh_user, cmd, box))
        self.fh.add_agent("i7-claude-lead", self.ens("lead")["pane_id"])
        self.fh.agents[-1]["agent_status"] = "idle"
        return "i7-claude-lead"

    def start_team(self):
        self.slots = self.team(("builder", "tester"))
        for role, pane in self.slots.items():
            self.fh.add_agent(f"i7-claude-{role}", pane)
            self.fh.agents[-1]["agent_status"] = "idle"

    def cli(self, *args, **kwargs):
        self.assertEqual(coordinator.main([*args, "--state", self.state], run=self.fh, launcher=self.launch, **kwargs), 0)

    def refreshed_state(self, report):
        self.cli("status", "--refresh", forge=lambda n, **kwargs: report)
        return coordinator.StatusTable.load(self.state).rows[7]["state"]

    def pause(self):
        self.cli("pause", "--issue", "7", "--reason", "等待決定")

    def test_pause_reports_stopped_for_idle_team(self):
        self.start_team()
        rc, output = self.capture_action("pause", "--reason", "資源不足")
        self.assertEqual(rc, 0, output)
        self.released()
        self.assertRegex(output, r"已停|已暫停|stopped|paused")

    def test_pause_identifies_working_builder_before_stop(self):
        self.start_team()
        for agent in self.fh.agents:
            if agent["pane_id"] == self.slots["builder"]:
                agent["agent_status"] = "working"
        with open(Path(self.box) / "lead-7.lock", "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            rc, output = self.capture_action("pause", "--reason", "資源不足")
        self.assertEqual(rc, 0, output)
        self.assertRegex(output, r"等待|等候|waiting|pending|pausing")
        self.assertIn("builder", output)
        self.assertNotRegex(output, r"已停下|已暫停|\"stopped\"\s*:\s*true")

    def test_pause_waits_while_flow_runs_between_roles(self):
        self.start_team()
        with open(Path(self.box) / "lead-7.lock", "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            rc, output = self.capture_action("pause", "--reason", "資源不足")
        self.assertEqual(rc, 0, output)
        self.assertRegex(output, r"等待|等候|waiting|pending|pausing")
        self.assertNotRegex(output, r"已停下|已暫停|\"stopped\"\s*:\s*true")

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

    def remove_command(self):
        table = coordinator.StatusTable.load(self.state)
        del table.rows[7]["lead_command"]
        table.save(self.state)

    def capture_action(self, action, *options):
        output = io.StringIO()
        args = [action, "--state", self.state, "--issue", "7", *options]
        with redirect_stdout(output), redirect_stderr(output):
            try:
                result = coordinator.main(args, run=self.fh, launcher=self.launch)
            except SystemExit as exc:
                result = exc.code
        return result, output.getvalue()

    def test_pause_keeps_team_without_command(self):
        self.start_team()
        self.remove_command()
        _, message = self.capture_action("pause", "--reason", "等待決定")
        self.assertCountEqual([a["pane_id"] for a in self.fh.agents], self.slots.values())
        self.assertEqual(self.table()["slots"], self.slots)
        self.assertRegex(message, "lead_command|啟動指令|接回|--slug")
        self.preserved()

    def test_pause_keeps_team_without_config(self):
        self.start_team()
        table = coordinator.StatusTable.load(self.state)
        del table.rows[7]["config"]
        table.save(self.state)
        _, message = self.capture_action("pause", "--reason", "等待決定")
        self.assertCountEqual([a["pane_id"] for a in self.fh.agents], self.slots.values())
        self.assertEqual(self.table()["slots"], self.slots)
        self.assertIn("config", message)
        self.preserved()

    def test_pause_releases_entire_team_and_preserves_work(self):
        self.start_team()
        self.pause()
        self.released()

    def test_pause_records_released_agents_and_positions(self):
        self.start_team()
        self.pause()
        layout = Path(tl.table_path(self.box, 7))
        saved = "\n".join(path.read_text() for path in Path(self.box).iterdir() if path.is_file() and path != layout)
        for role, pane in self.slots.items():
            self.assertIn(role, saved)
            self.assertRegex(saved, rf"\b{pane}\b")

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

    def test_watch_closes_paused_team_after_work(self):
        self.start_team()
        self.fh.agents[1]["agent_status"] = "working"
        self.pause()
        watch = ("watch", "--all", "--stuck", "--once", "--ws", self.ws)
        self.cli(*watch, forge=lambda n, **kwargs: {})
        self.assertEqual(self.table()["slots"], self.slots)
        self.assertCountEqual(self.fh.rects(self.tid())[0], self.slots.values())
        self.fh.agents[1]["agent_status"] = "idle"
        self.cli(*watch, forge=lambda n, **kwargs: {})
        self.released()

    def test_pause_retries_release_after_agent_list_failure(self):
        self.check_release_retry("agent list")

    def test_pause_retries_release_after_tab_close_failure(self):
        self.check_release_retry("tab close")

    def check_release_retry(self, command):
        self.start_team()
        self.fh.fail.add(command)
        self.pause()
        self.assertIn(command.split(), [call[:2] for call in self.fh.calls])
        self.assertEqual(self.table()["slots"], self.slots)
        self.assertCountEqual([agent["pane_id"] for agent in self.fh.agents], self.slots.values())
        self.preserved()
        self.fh.fail.clear()
        self.cli("sweep", "--close", "--box", self.box)
        self.released()

    def test_coded_workspace_waits_for_work_and_closes_only_its_own_team(self):
        self.slots = self.team(("builder",))
        table = self.table()
        table["workspace"] = "w1"
        tl.save_table(self.box, 7, table)
        configure_code(self.ws, "sf")
        for role, pane in self.slots.items():
            self.fh.add_agent(f"sf-i7-{role}", pane)
            self.fh.agents[-1]["agent_status"] = "idle"
        self.fh.agents[-1]["agent_status"] = "working"
        other = self.fh.add_tab("i7")[1]
        self.fh.add_agent("base-i7-builder", other)
        self.pause()
        self.assertEqual(self.table()["slots"], self.slots)
        self.assertEqual(len(self.fh.agents), 3)
        self.fh.agents[1]["agent_status"] = "idle"
        self.cli("sweep", "--close", "--box", self.box)
        self.preserved()
        self.assertEqual([agent["name"] for agent in self.fh.agents], ["base-i7-builder"])
        self.assertEqual(self.fh._leaves(next(iter(self.fh.tabs.values()))["root"]), [other])

    def test_sweep_closes_team_restored_while_paused(self):
        self.pause()
        self.start_team()
        self.cli("sweep", "--close", "--box", self.box)
        self.released()
        self.start_team()
        self.cli("sweep", "--close", "--box", self.box)
        self.released()

    def test_resume_recreates_lead_with_saved_command(self):
        self.start_team()
        self.pause()
        self.assertFalse(self.launched)
        self.cli("resume", "--issue", "7")
        self.preserved()
        self.assertEqual(self.launched, [(7, self.config, self.ws, "lead-acct", self.command, self.box)])
        slots = self.table()["slots"]
        self.assertEqual(list(slots), ["lead"])
        self.assertCountEqual(self.fh.rects(self.tid())[0], slots.values())
        self.assertEqual(coordinator.StatusTable.load(self.state).rows[7]["lead_command"], self.command)

    def test_paused_team_is_not_abnormal_and_is_tracked_after_resume(self):
        self.pause()
        self.assertNotEqual(self.refreshed_state({}), "疑似異常")
        self.cli("resume", "--issue", "7")
        self.assertEqual(self.refreshed_state({"kind": "needs-decision"}), "需要決定")

    def test_resume_rebuilds_and_reuses_command(self):
        self.start_team()
        self.pause()
        self.remove_command()
        (Path(self.ws) / "worktree" / "7" / "another").mkdir()
        result, message = self.capture_action("resume", "--slug", "demo", "--branch-type", "fix")
        self.assertEqual(result, 0, message)
        self.assertEqual(len(self.launched), 1)
        command = self.launched[0][4]
        self.assertEqual(coordinator.StatusTable.load(self.state).rows[7]["lead_command"], command)
        tokens = shlex.split(command)
        self.assertTrue(any(Path(token).name == "lead_run.py" for token in tokens))
        for key, value in [("--issue", "7"), ("--slug", "demo"), ("--branch-type", "fix"),
                           ("--config", self.config), ("--ws", self.ws)]:
            self.assertIn(key, tokens)
            self.assertEqual(tokens[tokens.index(key) + 1], value)
        self.pause()
        self.released()
        self.cli("resume", "--issue", "7")
        self.assertEqual([entry[4] for entry in self.launched], [command, command])

    def test_resume_rebuilds_command_with_working_directory(self):
        self.pause()
        self.remove_command()
        result, message = self.capture_action("resume", "--slug", "demo", "--branch-type", "fix")
        self.assertEqual(result, 0, message)
        tokens = shlex.split(self.launched[0][4])
        self.assertIn("--cwd", tokens)
        self.assertTrue(Path(tokens[tokens.index("--cwd") + 1]).is_dir())

    def test_resume_lists_missing_options(self):
        self.start_team()
        self.pause()
        self.remove_command()
        for options, missing in [
            ((), ("--slug", "--branch-type")),
            (("--slug", "demo"), ("--branch-type",)),
            (("--branch-type", "fix"), ("--slug",)),
        ]:
            result, message = self.capture_action("resume", *options)
            self.assertNotEqual(result, 0)
            self.assertFalse(self.launched)
            for option in missing:
                self.assertIn(option, message)

    def test_resume_requires_options_after_pause_rejected_without_command(self):
        self.start_team()
        self.remove_command()
        result, message = self.capture_action("pause", "--reason", "等待決定")
        self.assertNotEqual(result, 0, message)
        result, message = self.capture_action("resume")
        self.assertFalse(self.launched)
        self.assertEqual(self.table()["slots"], self.slots)
        self.assertCountEqual(self.fh.rects(self.tid())[0], self.slots.values())
        self.assertNotEqual(result, 0, message)
        self.assertIn("--slug", message)
        self.assertIn("--branch-type", message)

    def test_resume_rejects_invalid_slug_then_accepts_correction(self):
        self.start_team()
        self.remove_command()
        self.capture_action("pause", "--reason", "等待決定")
        result, message = self.capture_action("resume", "--slug", "Bad_Slug", "--branch-type", "fix")
        self.assertNotEqual(result, 0, message)
        self.assertIn("slug", message)
        self.assertFalse(coordinator.StatusTable.load(self.state).rows[7].get("lead_command"))
        result, message = self.capture_action("resume", "--slug", "demo", "--branch-type", "fix")
        self.assertEqual(result, 0, message)
        self.assertFalse(self.launched)
        self.assertEqual(self.table()["slots"], self.slots)
        command = coordinator.StatusTable.load(self.state).rows[7]["lead_command"]
        tokens = shlex.split(command)
        self.assertEqual(tokens[tokens.index("--slug") + 1], "demo")
        self.pause()
        self.released()
        self.cli("resume", "--issue", "7")
        self.assertEqual([entry[4] for entry in self.launched], [command])

    def test_resume_without_lead_command(self):
        self.check_missing_launch_field("lead_command")

    def test_resume_without_config(self):
        self.check_missing_launch_field("config")

    def check_missing_launch_field(self, field):
        self.start_team()
        self.pause()
        self.released()
        table = coordinator.StatusTable.load(self.state)
        saved = table.rows[7].pop(field)
        table.save(self.state)
        args = ["resume", "--issue", "7", "--state", self.state]
        result = coordinator.main(args, run=self.fh, launcher=self.launch)
        self.assertFalse(self.launched)
        self.assertNotEqual(result, 0)
        table = coordinator.StatusTable.load(self.state)
        table.rows[7][field] = saved
        table.save(self.state)
        self.cli("resume", "--issue", "7")
        self.assertEqual(self.launched, [(7, self.config, self.ws, "lead-acct", self.command, self.box)])
        self.preserved()

    def test_resume_retries_saved_command_after_slot_creation_failure(self):
        self.start_team()
        self.pause()
        panes = []

        def fail_before_command(*args, **kwargs):
            panes.append(self.ens("lead")["pane_id"])
            raise RuntimeError("尚未送出命令")

        args = ["resume", "--issue", "7", "--state", self.state]
        self.assertEqual(coordinator.main(args, run=self.fh, launcher=fail_before_command), 1)
        self.assertEqual(panes, [self.table()["slots"]["lead"]])
        self.cli("resume", "--issue", "7")
        self.assertEqual([call[4] for call in self.launched], [self.command])
        self.assertEqual(self.table()["slots"]["lead"], panes[0])
        self.assertCountEqual(self.fh.rects(self.tid())[0], panes)
        self.preserved()

    def test_resume_after_lock_release_before_sweep_runs_saved_command(self):
        self.start_team()
        with open(Path(self.box) / "lead-7.lock", "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.pause()
        self.assertEqual(self.table()["slots"], self.slots)
        self.cli("resume", "--issue", "7")
        self.assertEqual([call[4] for call in self.launched], [self.command])
        self.preserved()

    def test_resume_after_lead_exit_keeps_working_builder(self):
        self.start_team()
        with open(Path(self.box) / "lead-7.lock", "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.pause()
        self.fh.agents[1]["agent_status"] = "working"
        self.cli("resume", "--issue", "7")
        self.assertEqual([call[4] for call in self.launched], [self.command])
        builder = self.slots["builder"]
        self.assertEqual(self.table()["slots"]["builder"], builder)
        self.assertIn(builder, self.fh.rects(self.tid())[0])
        self.assertEqual([a["agent_status"] for a in self.fh.agents if a["pane_id"] == builder], ["working"])
        self.preserved()

    def test_resume_keeps_pause_when_launch_state_is_unknown(self):
        self.pause()
        layout = Path(tl.table_path(self.box, 7))
        layout.write_text("{")
        args = ["resume", "--issue", "7", "--state", self.state]
        result = coordinator.main(args, run=self.fh, launcher=self.launch)
        self.assertFalse(self.launched)
        layout.unlink()
        self.cli("resume", "--issue", "7")
        self.assertEqual([call[4] for call in self.launched], [self.command])
        self.assertNotEqual(result, 0)

    def test_resume_before_release_keeps_running_team(self):
        self.start_team()
        with open(Path(self.box) / "lead-7.lock", "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.pause()
            self.cli("resume", "--issue", "7")
        self.cli("sweep", "--close", "--box", self.box)
        self.assertFalse(self.launched)
        self.assertEqual(self.table()["slots"], self.slots)
        self.assertCountEqual(self.fh.rects(self.tid())[0], self.slots.values())

    def test_resume_without_lead_command_keeps_running_team(self):
        self.check_running_team_without_field("lead_command")

    def test_resume_without_config_keeps_running_team(self):
        self.check_running_team_without_field("config")

    def check_running_team_without_field(self, field):
        self.start_team()
        with open(Path(self.box) / "lead-7.lock", "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.pause()
            table = coordinator.StatusTable.load(self.state)
            table.rows[7].pop(field)
            table.save(self.state)
            self.cli("resume", "--issue", "7")
        self.cli("sweep", "--close", "--box", self.box)
        self.assertFalse(self.launched)
        self.assertEqual(self.table()["slots"], self.slots)
        self.assertCountEqual(self.fh.rects(self.tid())[0], self.slots.values())
        self.preserved()

    def test_finished_researcher_releases_pane_and_slot(self):
        slots = self.team(("researcher", "builder"), research=True)
        pane = slots.pop("researcher")
        self.fh.add_agent("i7-claude-researcher", pane)
        self.fh.agents[-1]["agent_status"] = "done"
        tl.mark_finished("i7", self.box, ["researcher"], run=self.fh)
        self.assertEqual(self.table()["slots"], slots)
        self.assertCountEqual(self.fh.rects(self.tid())[0], slots.values())
        self.assertFalse(self.fh.agents)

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

    def test_reclaim_restored_writers_before_new_split(self):
        self.fh.w, self.fh.h = 203, 59
        kept = self.team(("builder",))
        for instance, status in ((9, "blocked"), (10, "done")):
            pane = self.ens("tester", instance=instance)["pane_id"]
            self.fh.add_agent(f"i7-claude-test-writer-r{instance}", pane)
            self.fh.agents[-1]["agent_status"] = status
        table = self.table()
        table["finished"] = ["tester#9", "tester#10"]
        tl.save_table(self.box, 7, table)
        self.fh.calls.clear()
        try:
            kept["tester#11"] = self.ens("tester", instance=11)["pane_id"]
        except tl.TeamLayoutError as exc:
            self.fail(str(exc))
        self.assertEqual(self.table()["slots"], kept)
        self.assertCountEqual(self.fh.rects(self.tid())[0], kept.values())
        self.assertFalse(self.fh.agents)
        split = self.fh.calls.index(self.fh.split_calls()[0])
        for key in table["finished"]:
            self.assertTrue(any(call[:3] == ["pane", "close", table["slots"][key]]
                                for call in self.fh.calls[:split]))

    def test_reclaim_blocked_first_tester_before_new_tester(self):
        kept = self.team(("builder", "tester"))
        old = kept.pop("tester")
        self.fh.add_agent("i7-claude-tester", old)
        self.fh.agents[-1]["agent_status"] = "blocked"
        table = self.table()
        table["finished"] = ["tester"]
        tl.save_table(self.box, 7, table)
        kept["tester#2"] = self.ens("tester", instance=2)["pane_id"]
        self.assertEqual(self.table()["slots"], kept)
        self.assertCountEqual(self.fh.rects(self.tid())[0], kept.values())
        self.assertFalse(self.fh.agents)

    def test_reclaim_idle_writer_even_with_spare_room(self):
        self.team(("builder",))
        old = self.ens("tester", instance=2)["pane_id"]
        self.fh.add_agent("i7-claude-test-writer-r2", old)
        self.fh.agents[-1]["agent_status"] = "idle"
        table = self.table()
        table["finished"] = ["tester#2"]
        tl.save_table(self.box, 7, table)
        self.ens("tester", instance=3)
        self.assertNotIn(old, self.fh.rects(self.tid())[0])
        self.assertNotIn("tester#2", self.table()["slots"])

    def test_sweep_restored_finished_role_preserves_waiting_builder(self):
        self.start_team()
        table = self.table()
        table["finished"] = ["tester"]
        tl.save_table(self.box, 7, table)
        self.cli("sweep", "--close", "--box", self.box)
        self.preserved()
        slots = self.table()["slots"]
        self.assertNotIn("tester", slots)
        self.assertNotIn(self.slots["tester"], self.fh.rects(self.tid())[0])
        self.assertEqual(slots["builder"], self.slots["builder"])
        self.assertIn(self.slots["builder"], [a["pane_id"] for a in self.fh.agents])
