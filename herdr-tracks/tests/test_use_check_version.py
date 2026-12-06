"""use 預檢的版本落後（#251）：標記的 skill 版本低於目前 VERSION 就提示重跑 init；預設警告，可由設定檔改成阻擋。"""
import io
import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))
import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import init  # noqa: E402
import init_contract  # noqa: E402
import use_check  # noqa: E402
from init_helpers import CHAIN_CFG, WsCase, complete_marker, snapshot  # noqa: E402


class OutdatedModeTest(unittest.TestCase):
    def test_default_is_warn(self):
        self.assertEqual(use_check.DEFAULT_OUTDATED, "warn")
        self.assertEqual(use_check.outdated_mode({}), "warn")
        self.assertEqual(use_check.outdated_mode({"init": {}}), "warn")

    def test_block_and_warn_are_accepted(self):
        self.assertEqual(use_check.outdated_mode({"init": {"outdated": "block"}}), "block")
        self.assertEqual(use_check.outdated_mode({"init": {"outdated": "warn"}}), "warn")

    def test_anything_else_is_a_config_error(self):
        for bad in ("off", "BLOCK", "", True, 1, None, ["block"]):
            with self.assertRaises(ValueError, msg=repr(bad)):
                use_check.outdated_mode({"init": {"outdated": bad}})
        with self.assertRaises(ValueError):
            use_check.outdated_mode({"init": "block"})


class LagTest(WsCase):
    def test_older_marker_warns_but_passes_by_default(self):
        complete_marker(self.ws, skill_version="0.0.1")
        before = snapshot(self.tmp)
        r = use_check.check(self.ws)
        self.assertTrue(r["ok"])
        self.assertTrue(r["outdated"])
        self.assertIn("0.0.1", r["warnings"][0])
        self.assertIn(init.skill_version(), r["warnings"][0])
        self.assertIn("interactive mode", r["hint"])
        self.assertEqual(snapshot(self.tmp), before)

    def test_older_marker_blocks_when_configured(self):
        complete_marker(self.ws, skill_version="0.0.1")
        r = use_check.check(self.ws, outdated="block")
        self.assertTrue(r["blocked"])
        self.assertIn("0.0.1", "".join(r["problems"]))
        self.assertIn(f"init.py --ws {self.ws}", r["hint"])

    def test_same_or_newer_marker_has_no_warning(self):
        for v in (init.skill_version(), "99.0.0"):
            complete_marker(self.ws, skill_version=v)
            r = use_check.check(self.ws, outdated="block")
            self.assertTrue(r["ok"], v)
            self.assertEqual(r["warnings"], [])
            self.assertFalse(r["outdated"])

    def test_unparseable_versions_fail_closed(self):
        complete_marker(self.ws, skill_version="v1-beta")
        self.assertTrue(use_check.check(self.ws)["blocked"])
        complete_marker(self.ws)
        with mock.patch.object(init_contract, "skill_version", return_value="not-a-version"):
            self.assertTrue(use_check.check(self.ws)["blocked"])
        with mock.patch.object(init_contract, "skill_version", side_effect=OSError("VERSION 讀不到")):
            self.assertTrue(use_check.check(self.ws)["blocked"])

    def test_invalid_mode_blocks(self):
        complete_marker(self.ws)
        self.assertTrue(use_check.check(self.ws, outdated="off")["blocked"])

    def test_missing_items_still_block_when_version_is_current(self):
        complete_marker(self.ws, drop=[init.items()[0].name])
        self.assertTrue(use_check.check(self.ws, outdated="warn")["blocked"])


class GateTest(WsCase):
    def test_pass_returns_none_and_warning_goes_to_stderr_only(self):
        complete_marker(self.ws, skill_version="0.0.1")
        err = io.StringIO()
        rc, res = use_check.gate(self.ws, CHAIN_CFG, err=err)
        self.assertIsNone(rc)
        self.assertTrue(res["ok"])
        self.assertIn("rerun init", err.getvalue())

    def test_block_returns_fixed_exit_code(self):
        self.assertEqual(use_check.USE_BLOCKED_EXIT, 6)
        rc, res = use_check.gate(self.ws, {})
        self.assertEqual(rc, 6)
        payload = use_check.blocked_payload(res)
        self.assertEqual(payload["status"], "init-incomplete")
        self.assertIn("interactive mode", payload["hint"])
        json.dumps(payload, ensure_ascii=False)

    def test_configured_block_on_lag(self):
        complete_marker(self.ws, skill_version="0.0.1")
        rc, _ = use_check.gate(self.ws, {"init": {"outdated": "block"}, **CHAIN_CFG})
        self.assertEqual(rc, 6)

    def test_bad_config_raises_value_error(self):
        with self.assertRaises(ValueError):
            use_check.gate(self.ws, {"init": {"outdated": "maybe"}})


if __name__ == "__main__":
    unittest.main()
