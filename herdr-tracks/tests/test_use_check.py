import json
import os
import shlex
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))
import _paths  # noqa: F401
import init  # noqa: E402
import init_contract  # noqa: E402
import use_check  # noqa: E402
from init_helpers import CHAIN_CFG, WsCase, complete_marker, snapshot  # noqa: E402


class GlobalSkillGateTest(WsCase):
    def test_blocked_payload_prefixes_match_init_and_global_skill_conflicts(self):
        os.makedirs(os.path.join(self.home, ".claude", "skills", "tdd-workflow"))
        item = init.items()[0].name
        init_prefix = "init is not finished"
        conflict_prefix = "personal (global) skill conflicts with a repo skill"

        for missing, expected_prefixes in (
            ([], [conflict_prefix]),
            ([item], [init_prefix, conflict_prefix]),
        ):
            with self.subTest(missing=missing):
                complete_marker(self.ws, drop=missing)
                code, result = use_check.gate(self.ws, CHAIN_CFG, home=self.home, env={})

                self.assertEqual(code, 6)
                error = use_check.blocked_payload(result)["error"]
                prefix, _, _ = error.partition("; not starting the issue team: ")
                self.assertCountEqual(prefix.split("; "), expected_prefixes)

    def test_blocked_payload_prefixes_list_global_skill_conflict_and_accounts_without_init(self):
        os.makedirs(os.path.join(self.home, ".claude", "skills", "tdd-workflow"))
        complete_marker(self.ws)
        accounts = {k: v for k, v in CHAIN_CFG["forge"]["accounts"].items() if k != "acceptance"}
        code, result = use_check.gate(self.ws, {"forge": {"accounts": accounts}}, home=self.home, env={})

        self.assertEqual(code, 6)
        error = use_check.blocked_payload(result)["error"]
        prefix, _, _ = error.partition("; not starting the issue team: ")
        self.assertCountEqual(prefix.split("; "), [
            "personal (global) skill conflicts with a repo skill",
            "account settings are incomplete",
        ])

    def test_removal_guidance_matches_init_state(self):
        skill = "~/.claude/skills/tdd-workflow"
        os.makedirs(os.path.join(self.home, skill[2:]))
        item = init.items()[0].name

        for missing in ([], [item]):
            with self.subTest(missing=missing):
                complete_marker(self.ws, drop=missing)
                code, result = use_check.gate(self.ws, CHAIN_CFG, home=self.home, env={})

                self.assertEqual(code, 6)
                self.assertEqual(result["missing"], missing)
                self.assertIn(skill, " ".join(result["problems"]))
                if missing:
                    self.assertIn(f"Item {item}", " ".join(result["problems"]))
                    self.assertIn("init.py --ws", result["hint"])
                else:
                    self.assertNotIn("init.py --ws", result["hint"])
                    self.assertNotIn("init is not finished", " ".join(result["problems"]).lower())
                self.assertIn(f"rm -r {skill}", result["hint"])

    def test_removal_guidance_uses_claude_config_dir(self):
        config_dir = os.path.join(self.tmp, "cfgdir")
        skill = os.path.join(config_dir, "skills", "tdd-workflow")
        os.makedirs(skill)
        complete_marker(self.ws)

        code, result = use_check.gate(self.ws, CHAIN_CFG, home=self.home, env={"CLAUDE_CONFIG_DIR": config_dir})

        self.assertEqual(code, 6)
        self.assertIn(skill, " ".join(result["problems"]))
        self.assertNotIn("init.py --ws", result["hint"])
        self.assertIn(f"rm -r {skill}", result["hint"])
        self.assertNotIn("rm -r ~/.claude/skills", result["hint"])

    def test_removal_guidance_keeps_config_dir_with_spaces_as_one_argument(self):
        config_dir = os.path.join(self.tmp, "cfg dir")
        skill = os.path.join(config_dir, "skills", "tdd-workflow")
        os.makedirs(skill)
        complete_marker(self.ws)

        code, result = use_check.gate(self.ws, CHAIN_CFG, home=self.home, env={"CLAUDE_CONFIG_DIR": config_dir})

        self.assertEqual(code, 6)
        _, command_start, command_and_note = result["hint"].partition("rm -r ")
        self.assertEqual(command_start, "rm -r ")
        command, _, _ = command_and_note.partition(" (the preflight never deletes it)")
        self.assertEqual(shlex.split(command_start + command), ["rm", "-r", skill])

    def test_removal_guidance_keeps_tilde_unquoted_for_config_dir_with_spaces_under_home(self):
        config_dir = os.path.join(self.home, "cfg dir")
        os.makedirs(os.path.join(config_dir, "skills", "tdd-workflow"))
        complete_marker(self.ws)

        code, result = use_check.gate(self.ws, CHAIN_CFG, home=self.home, env={"CLAUDE_CONFIG_DIR": config_dir})

        self.assertEqual(code, 6)
        self.assertIn("rm -r ~/", result["hint"])
        _, _, after = result["hint"].partition("rm -r ")
        self.assertEqual(shlex.split(after)[0], "~/cfg dir/skills/tdd-workflow")


class CheckTest(WsCase):
    def assertReadOnly(self, fn):
        before = snapshot(self.tmp)
        out = fn()
        self.assertEqual(snapshot(self.tmp), before, "預檢不得寫入任何東西")
        return out

    def check(self):
        return self.assertReadOnly(lambda: use_check.check(self.ws))

    def test_all_done_passes(self):
        complete_marker(self.ws)
        r = self.check()
        self.assertTrue(r["ok"])
        self.assertFalse(r["blocked"])
        self.assertEqual(r["problems"], [])
        self.assertEqual(r["missing"], [])

    def test_absent_marker_blocks_and_says_run_init(self):
        r = self.check()
        self.assertTrue(r["blocked"])
        self.assertFalse(r["ok"])
        self.assertIn("does not exist", "".join(r["problems"]))
        self.assertIn(f"init.py --ws {self.ws}", r["hint"])
        self.assertIn("interactive mode", r["hint"])

    def test_corrupt_marker_blocks_and_is_not_touched(self):
        os.makedirs(os.path.dirname(init.marker_path(self.ws)))
        for raw in ("{不是 json", "[]", json.dumps({"schema": 1}), json.dumps({"schema": 9, "skill_version": "0.1.0", "items": {}})):
            with open(init.marker_path(self.ws), "w", encoding="utf-8") as f:
                f.write(raw)
            r = self.check()
            self.assertTrue(r["blocked"], raw)
            self.assertIn("corrupt", "".join(r["problems"]), raw)
        self.assertEqual(os.listdir(os.path.dirname(init.marker_path(self.ws))), ["init.json"])

    def test_item_missing_from_marker_is_listed(self):
        names = [i.name for i in init.items()]
        complete_marker(self.ws, drop=[names[0]])
        r = self.check()
        self.assertTrue(r["blocked"])
        self.assertEqual(r["missing"], [names[0]])
        self.assertIn(names[0], "".join(r["problems"]))

    def test_not_done_states_are_listed(self):
        names = [i.name for i in init.items()]
        complete_marker(self.ws, states={names[0]: "missing", names[1]: "conflict"})
        r = self.check()
        self.assertTrue(r["blocked"])
        self.assertEqual(sorted(r["missing"]), sorted(names[:2]))

    def test_item_version_lower_than_registry_blocks(self):
        it = init.items()[0]
        complete_marker(self.ws, versions={it.name: it.version - 1 or 0})
        r = self.check()
        self.assertTrue(r["blocked"])
        self.assertIn(it.name, r["missing"])

    def test_invalid_entry_in_marker_blocks(self):
        complete_marker(self.ws)
        d = json.load(open(init.marker_path(self.ws), encoding="utf-8"))
        d["items"][init.items()[0].name] = {"version": "x", "state": "done"}
        json.dump(d, open(init.marker_path(self.ws), "w", encoding="utf-8"))
        r = self.check()
        self.assertTrue(r["blocked"])
        self.assertTrue(r["problems"])

    def test_missing_ws_blocks(self):
        r = use_check.check(os.path.join(self.tmp, "none_ws"))
        self.assertTrue(r["blocked"])
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "none_ws")))

    def test_fail_closed_when_registry_cannot_load(self):
        complete_marker(self.ws)
        with mock.patch.object(init_contract, "items", side_effect=RuntimeError("壞了")):
            r = self.check()
        self.assertTrue(r["blocked"])
        self.assertIn("壞了", "".join(r["problems"]))

    def test_fail_closed_when_marker_loader_raises(self):
        complete_marker(self.ws)
        with mock.patch.object(init_contract, "load_marker", side_effect=PermissionError("讀不到")):
            r = self.check()
        self.assertTrue(r["blocked"])

    def test_never_runs_item_checks(self):
        complete_marker(self.ws)
        with mock.patch.object(init, "evaluate", side_effect=AssertionError("不得執行項目檢查")), \
                mock.patch.object(init, "run", side_effect=AssertionError("不得執行 init")):
            self.assertTrue(use_check.check(self.ws)["ok"])


if __name__ == "__main__":
    unittest.main()
