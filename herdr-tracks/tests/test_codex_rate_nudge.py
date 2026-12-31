import io
import json
import os
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import _paths  # noqa: F401
import herdr_drive as hd
from idle_screens import COMPOSER
from test_codex_update_menu import REMOTE, ROLES, configs, started_args

MENU = """• DONE

  Approaching rate limits
  Switch to gpt-6-luna for lower credit usage?

› 1. Switch to gpt-6-luna                   Fast and affordable model for easier tasks.
  2. Keep current model
  3. Keep current model (never show again)  Hide future rate limit reminders about switching models

  enter select · esc back
"""


class CodexRateNudgeTest(unittest.TestCase):
    def test_each_worker_disables_model_nudge_only_for_its_process(self):
        home = Path(_paths.tmpdir())
        config = home / "config.toml"
        original = "[notice]\nhide_rate_limit_model_nudge = false\n"
        config.write_text(original)
        with mock.patch.dict(os.environ, CODEX_HOME=str(home)):
            for extra in ((), REMOTE):
                for role, name in (*ROLES, ("review", "i7-codex-review-standards-r1")):
                    with self.subTest(name=name, remote=bool(extra)):
                        flags = configs(started_args(role, name, extra=extra))
                        self.assertEqual(config.read_text(), original)
                        self.assertIn("notice.hide_rate_limit_model_nudge=true", flags)

    def test_model_menu_stops_without_input_and_names_the_reason(self):
        sent = []
        result = hd.prompt_agent(sent.append, lambda: MENU, "p1", "下一個任務",
                                 kind="codex", sleep=lambda s: None)
        self.assertEqual(sent, [])
        reason = hd.classify_block(MENU, kind="codex")["reason"]
        self.assertEqual(result.get("waiting"), reason)
        self.assertRegex(reason, r"(?i)model|nudge|換模型")

    def test_next_dispatch_restarts_before_prompting(self):
        for extra in ((), REMOTE):
            with self.subTest(remote=bool(extra)):
                code, data, events = self.dispatch(MENU, extra)
                self.assertEqual(events, ["close", "start", "prompt"], data)
                self.assertEqual((code, data["status"]), (5, "running"))

    def test_next_dispatch_restarts_whatever_status_the_menu_reports(self):
        for status in ("idle", "done"):
            for extra in ((), REMOTE):
                with self.subTest(status=status, remote=bool(extra)):
                    code, data, events = self.dispatch(MENU, extra, status=status)
                    self.assertEqual(events, ["close", "start", "prompt"], data)
                    self.assertEqual((code, data["status"]), (5, "running"))

    def test_menu_during_a_running_task_is_reported_without_input(self):
        code, data, events = self.dispatch(COMPOSER["codex"], (), after_prompt=MENU, poll="60")
        self.assertEqual(events, ["prompt"], data)
        self.assertEqual((code, data["status"]), (3, "blocked"))
        self.assertRegex(data["reason"], r"(?i)model|nudge|換模型")

    def test_rerunning_the_same_task_restarts_and_resubmits(self):
        for extra in ((), REMOTE):
            with self.subTest(remote=bool(extra)):
                box = Path(_paths.tmpdir())
                code, _, events = self.dispatch(COMPOSER["codex"], extra, after_prompt=MENU, poll="60", box=box)
                self.assertEqual((code, events), (3, ["prompt"]))
                code, data, events = self.dispatch(MENU, extra, box=box)
                self.assertEqual(events, ["close", "start", "prompt"], data)
                self.assertEqual((code, data["status"]), (5, "running"))

    def test_menu_text_above_a_ready_composer_does_not_restart(self):
        quoted = MENU + "\n" + COMPOSER["codex"]
        for status in ("idle", "working"):
            for extra in ((), REMOTE):
                with self.subTest(status=status, remote=bool(extra)):
                    code, data, events = self.dispatch(quoted, extra, status=status)
                    self.assertEqual(events, ["prompt"], data)
                    self.assertEqual((code, data["status"]), (5, "running"))

    def test_exhausted_quota_still_blocks_without_restart(self):
        code, data, events = self.dispatch("You've hit your usage limit. Try again at 5:30 PM.", ())
        self.assertEqual(events, [])
        self.assertEqual((code, data["status"], data["reason"]), (3, "blocked", "quota"))

    def test_exhausted_quota_above_the_menu_still_blocks_without_restart(self):
        exhausted = "You've hit your usage limit. Try again at 5:30 PM.\n\n" + MENU
        for status in ("blocked", "idle"):
            for extra in ((), REMOTE):
                with self.subTest(status=status, remote=bool(extra)):
                    code, data, events = self.dispatch(exhausted, extra, status=status)
                    self.assertEqual(events, [], data)
                    self.assertEqual((code, data["status"], data["reason"]), (3, "blocked", "quota"))

    def dispatch(self, initial, extra, status="blocked", after_prompt=None, poll="0", box=None):
        box = box or Path(_paths.tmpdir())
        task, schema = box / "task.md", box / "schema.json"
        task.write_text("下一個任務")
        schema.write_text("{}")
        argv = ["herdr_drive.py", "--name", "sf-i7-builder", "--kind", "codex", "--tab", "i7",
                "--gh-user", "u", "--cwd", str(box), "--box", str(box), "--poll-s", poll,
                "--task-file", str(task), "--schema-file", str(schema), *extra]
        events = []

        def visible(*args):
            if after_prompt and "prompt" in events:
                return after_prompt
            return COMPOSER["codex"] if "start" in events else initial

        process = {"pid": 12345, "name": "codex"}
        root = Path("/proc") / str(process["pid"])
        flags = hd.start_args("codex", "sf-i7-builder", worker=True, cwd=str(box))
        files = {
            root / "cmdline": "\0".join(["codex", *flags, ""]).encode(),
            root / "environ": b"HERDR_TRACKS_AGENT=1\0GH_TOKEN=fake\0",
        }
        read_bytes = Path.read_bytes

        def read(path):
            return files[path] if path in files else read_bytes(path)

        def herdr(group, action, *args, **kwargs):
            if (group, action) == ("pane", "process-info"):
                self.assertEqual(args, ("--pane", "old"))
                return {"result": {"process_info": {"foreground_processes": [process]}}}
            if action == "get":
                return {"result": {"agent": {"pane_id": "old", "agent_status": status}}}
            if action == "read":
                return {"raw": visible()}
            if action == "close":
                self.assertEqual((group, args[0]), ("pane", "old"))
            if action in ("close", "start", "prompt", "send", "send-keys", "run"):
                events.append(action)
            return {}

        def agent_status(name):
            if "prompt" in events:
                return status if after_prompt else "working"
            return "idle" if "start" in events else status

        output = io.StringIO()
        with mock.patch.object(sys, "argv", argv), mock.patch.object(hd, "MACHINE", None), \
                mock.patch.dict(hd.SSH), mock.patch.object(hd, "ssh_run"), mock.patch.object(hd, "scp_put"), \
                mock.patch.object(hd, "scp_get", return_value=False), mock.patch.object(hd.time, "sleep"), \
                mock.patch.object(Path, "read_bytes", read), \
                mock.patch.object(hd, "agent_status", side_effect=agent_status), \
                mock.patch.object(hd, "screen", side_effect=visible), mock.patch.object(hd, "herdr", side_effect=herdr), \
                mock.patch.object(hd.team_layout, "rebalance"), mock.patch.object(hd, "wait_shell_ready"), \
                mock.patch.object(hd.team_layout, "ensure_slot", return_value={"pane_id": "new", "created": True}), \
                redirect_stdout(output), self.assertRaises(SystemExit) as exit_info:
            hd.main()
        return exit_info.exception.code, json.loads(output.getvalue()), events
