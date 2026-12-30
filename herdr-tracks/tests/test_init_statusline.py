import json
from pathlib import Path

from init_helpers import WsCase, init, snapshot


class StatusLineTest(WsCase):
    def setUp(self):
        super().setUp()
        self.personal = Path(self.home, ".claude", "settings.json")
        self.local = Path(self.ws, ".claude", "settings.json")
        self.personal.parent.mkdir()
        self.command = {"type": "command", "command": "sh 'my status.sh'"}
        self.personal.write_text(json.dumps({
            "statusLine": dict(self.command, refreshInterval=37)
        }, indent=4) + "\n")

    def plan(self):
        return init.run(self.ws, home=self.home)

    def status(self):
        rows = [r for r in self.plan()["items"]
                if "statusline" in r["name"].lower().replace("-", "").replace("_", "")]
        self.assertEqual(len(rows), 1, "缺少唯一的 statusLine 計畫項目")
        return rows[0]

    def test_preview_interval_and_destination(self):
        before = snapshot(self.tmp)
        row = self.status()
        self.assertEqual(snapshot(self.tmp), before)
        self.assertEqual(row["state"], "missing")
        self.assertRegex(row["detail"], r"\b37(?!\d)")
        self.assertIn(self.local.as_posix(), row["detail"].replace("\\", "/"))

    def apply(self):
        name = self.status()["name"]
        return init.run(self.ws, home=self.home, only=[name], dry_run=False,
                        consent=True, apply_only={name}, options={"interactive": True})

    def test_apply_preserves_command_hooks_and_personal_bytes(self):
        before = self.personal.read_bytes()
        other = {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "check"}]}]},
                 "env": {"KEEP": "yes"}}
        self.local.parent.mkdir()
        self.local.write_text(json.dumps(other))
        self.assertEqual(init.exit_code(self.apply()), 0)
        expected = dict(self.command, refreshInterval=86400)
        self.assertEqual(json.loads(self.local.read_bytes()), dict(other, statusLine=expected))
        self.assertEqual(self.personal.read_bytes(), before)

    def test_apply_creates_missing_workspace_settings(self):
        before = self.personal.read_bytes()
        self.assertFalse(self.local.exists())
        self.assertEqual(init.exit_code(self.apply()), 0)
        self.assertEqual(json.loads(self.local.read_bytes())["statusLine"],
                         dict(self.command, refreshInterval=86400))
        self.assertEqual(self.personal.read_bytes(), before)

    def test_workspace_interval_updated_only_once(self):
        local_command = dict(self.command, command="local-status")
        self.local.parent.mkdir()
        self.local.write_text(json.dumps({"statusLine": dict(local_command, refreshInterval=83)}))
        self.assertIn("83", self.status()["detail"])
        self.assertEqual(init.exit_code(self.apply()), 0)
        self.assertEqual(json.loads(self.local.read_bytes())["statusLine"],
                         dict(local_command, refreshInterval=86400))
        before = self.local.stat().st_mtime_ns
        self.assertEqual(self.status()["state"], "done")
        self.assertEqual(init.exit_code(self.apply()), 0)
        self.assertEqual(self.local.stat().st_mtime_ns, before)

    def test_workspace_command_without_interval_inherits_personal_interval(self):
        local_command = dict(self.command, command="local-status")
        self.local.parent.mkdir()
        self.local.write_text(json.dumps({"statusLine": local_command}))
        before = self.personal.read_bytes()
        row = self.status()
        self.assertEqual(row["state"], "missing")
        self.assertRegex(row["detail"], r"\b37(?!\d)")
        self.assertEqual(init.exit_code(self.apply()), 0)
        self.assertEqual(json.loads(self.local.read_bytes())["statusLine"],
                         dict(local_command, refreshInterval=86400))
        self.assertEqual(self.personal.read_bytes(), before)

    def test_installed_harness_stays_complete_after_apply(self):
        init.run(self.ws, home=self.home, only=["ws-harness"], dry_run=False, consent=True)
        hooks = json.loads(self.local.read_bytes())["hooks"]
        name = self.status()["name"]
        self.assertEqual(init.exit_code(self.apply()), 0)
        self.assertEqual(json.loads(self.local.read_bytes())["hooks"], hooks)
        before = snapshot(self.tmp)
        both = init.run(self.ws, home=self.home, only=["ws-harness", name], dry_run=False, consent=True)
        self.assertEqual({r["name"]: r["state"] for r in both["items"]}, {"ws-harness": "done", name: "done"})
        self.assertEqual(snapshot(self.tmp), before)

    def test_no_interval_needs_no_workspace_settings(self):
        for settings in ({}, {"statusLine": self.command}):
            with self.subTest(settings=settings):
                before = json.dumps(settings).encode()
                self.personal.write_bytes(before)
                self.assertEqual(self.status()["state"], "done")
                self.assertEqual(init.exit_code(self.apply()), 0)
                self.assertFalse(self.local.exists())
                self.assertEqual(self.personal.read_bytes(), before)

    def test_absent_personal_settings_need_no_write(self):
        self.personal.unlink()
        self.assertEqual(self.status()["state"], "done")
        self.assertEqual(init.exit_code(self.apply()), 0)
        self.assertFalse(self.local.exists())
        self.assertFalse(self.personal.exists())

    def test_invalid_json_stops_without_overwriting(self):
        personal = self.personal.read_bytes()
        self.local.parent.mkdir()
        for path in (self.personal, self.local):
            with self.subTest(path=path.name, personal=path == self.personal):
                self.personal.write_bytes(personal)
                self.local.write_bytes(b"{}")
                path.write_bytes(b"{broken")
                before = (self.personal.read_bytes(), self.local.read_bytes())
                row = self.status()
                self.assertEqual(row["state"], "conflict")
                self.assertIn("json", row["detail"].lower())
                self.assertNotEqual(init.exit_code(self.apply()), 0)
                self.assertEqual((self.personal.read_bytes(), self.local.read_bytes()), before)

    def test_refusal_persists_without_changing_settings(self):
        import io

        class Terminal(io.StringIO):
            def isatty(self):
                return True

        before = self.personal.read_bytes()
        row = self.status()
        self.assertEqual(row["state"], "missing")
        init.interact(self.ws, Terminal("n\ny\n"), Terminal(), home=self.home,
                      only=[row["name"]], env={})
        self.assertNotEqual(self.status()["state"], "missing")
        self.assertFalse(self.local.exists())
        self.assertEqual(self.personal.read_bytes(), before)

    def test_refusal_in_default_flow_is_complete_and_not_asked_again(self):
        import io

        class Terminal(io.StringIO):
            def isatty(self):
                return True

        name = self.status()["name"]
        init.interact_all(self.ws, Terminal("e\nn\ny\n"), Terminal(), home=self.home, only=[name], env={})
        output = Terminal()
        again = init.interact_all(self.ws, Terminal(""), output, home=self.home, only=[name], env={})
        self.assertEqual(again["code"], 0)
        self.assertEqual(again["skipped"], [])
        self.assertNotIn(f"[{name}]", output.getvalue())
        self.assertEqual(init.exit_code(self.apply()), 0)
        self.assertFalse(self.local.exists())
