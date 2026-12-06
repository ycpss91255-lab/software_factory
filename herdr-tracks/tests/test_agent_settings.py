"""#117：每個角色可指定 model 與 effort；未指定不傳參數；不支援的設定要報錯，不靜默忽略。"""
import os
import sys
import types
import unittest
from unittest import mock

import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import herdr_drive as hd  # noqa: E402
import preflight  # noqa: E402
import roles  # noqa: E402


class SettingsArgsTest(unittest.TestCase):
    def test_unset_gives_no_args(self):
        for kind in ("claude", "codex", "agy"):
            self.assertEqual(hd.settings_args(kind, None, None), [])
            self.assertEqual(hd.settings_args(kind, "", ""), [])

    def test_claude_model_and_effort(self):
        self.assertEqual(hd.settings_args("claude", "opus", "high"), ["--model", "opus", "--effort", "high"])

    def test_agy_model_and_effort(self):
        self.assertEqual(hd.settings_args("agy", "m1", "low"), ["--model", "m1", "--effort", "low"])

    def test_codex_model_only(self):
        self.assertEqual(hd.settings_args("codex", "m2", None), ["-m", "m2"])

    def test_codex_effort_is_unconfirmed_error(self):
        with self.assertRaises(ValueError) as cm:
            hd.settings_args("codex", None, "high")
        self.assertIn("codex", str(cm.exception))
        self.assertIn("effort", str(cm.exception))

    def test_invalid_effort_level(self):
        with self.assertRaises(ValueError) as cm:
            hd.settings_args("claude", None, "turbo")
        self.assertIn("turbo", str(cm.exception))

    def test_start_args_unchanged_when_unset(self):
        self.assertEqual(hd.start_args("claude", "n"), ["--permission-mode", "auto", "-n", "n", *hd.NO_SUGGEST_ARGS])
        self.assertEqual(hd.start_args("codex", "n"), ["-s", "workspace-write", "-a", "on-request", "--no-daemon"])

    def test_start_args_appends_settings(self):
        self.assertEqual(hd.start_args("claude", "n", model="opus", effort="high"),
                         ["--permission-mode", "auto", "-n", "n", *hd.NO_SUGGEST_ARGS, "--model", "opus", "--effort", "high"])


class EnsureAgentTest(unittest.TestCase):
    def _run(self, **kw):
        a = types.SimpleNamespace(name="i1-x", kind="claude", use_pane="p1", tab=None, split_in=None,
                                  gh_user="u", cwd="/w", workspace="w1", model=None, effort=None)
        for k, v in kw.items():
            setattr(a, k, v)
        calls = []
        with mock.patch.object(hd, "agent_status", return_value=None), \
                mock.patch.object(hd, "herdr", side_effect=lambda *x, **k: calls.append(x) or {}), \
                mock.patch.object(hd.time, "sleep"):
            hd.ensure_agent(a)
        return [c for c in calls if c[:2] == ("agent", "start")][0]

    def test_no_model_effort_args_when_unset(self):
        start = self._run()
        self.assertNotIn("--model", start)
        self.assertNotIn("--effort", start)

    def test_model_effort_passed_to_start(self):
        start = self._run(model="opus", effort="high")
        i = start.index("--")
        self.assertEqual(start[i + 1:][-4:], ("--model", "opus", "--effort", "high"))


class LoadAgentSettingsTest(unittest.TestCase):
    def test_default_all_unset(self):
        s = roles.load_agent_settings({})
        for role in ("coding", "supervise", "review", "triage", "research", "tester"):
            self.assertEqual(s[role], {"model": None, "effort": None})
        self.assertNotIn("driver", s)   # 薄驅動只屬於已移除的 JS 流程腳本（#316）
        self.assertNotIn("driver", roles.AGENT_SETTING_ROLES)

    def test_given_values(self):
        s = roles.load_agent_settings({"agents": {"coding": {"model": "m", "effort": "high"}, "review": {"effort": ""}}})
        self.assertEqual(s["coding"], {"model": "m", "effort": "high"})
        self.assertEqual(s["review"], {"model": None, "effort": None})

    def test_unknown_role_warns_one_line_not_error(self):
        """#316：沒有程式使用的鍵（含移除的 driver）只在標準錯誤警告一行，不是設定錯誤。"""
        import contextlib
        import io
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            s = roles.load_agent_settings({"agents": {"driver": {"model": "sonnet"}, "cooking": {"model": "m"},
                                                      "coding": {"model": "m1"}}})
        lines = err.getvalue().splitlines()
        self.assertEqual(len(lines), 1, lines)
        self.assertIn("driver", lines[0])
        self.assertIn("cooking", lines[0])
        self.assertNotIn("driver", s)
        self.assertNotIn("cooking", s)
        self.assertEqual(s["coding"]["model"], "m1")

    def test_known_roles_only_no_warning(self):
        import contextlib
        import io
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            roles.load_agent_settings({"agents": {"coding": {"model": "m1"}}})
        self.assertEqual(err.getvalue(), "")

    def test_resolve_all_with_driver_key_still_resolves(self):
        import contextlib
        import io
        with contextlib.redirect_stderr(io.StringIO()):
            out = roles.resolve_all({"agents": {"driver": {"model": "sonnet", "effort": "low"}}})
        self.assertNotIn("driver", out["agent_settings"])

    def test_non_string_error(self):
        with self.assertRaises(ValueError):
            roles.load_agent_settings({"agents": {"coding": {"model": 5}}})

    def test_settings_for_builds_args_by_kind(self):
        cfg = {"roles": {"coding": "claude"}, "agents": {"coding": {"model": "opus", "effort": "high"}}}
        out = roles.settings_for(cfg)
        self.assertEqual(out["coding"]["kind"], "claude")
        self.assertEqual(out["coding"]["args"], ["--model", "opus", "--effort", "high"])
        self.assertEqual(out["research"]["args"], [])

    def test_settings_for_unsupported_raises(self):
        cfg = {"agents": {"coding": {"effort": "high"}}}  # coding 預設是 codex
        with self.assertRaises(ValueError):
            roles.settings_for(cfg)

    def test_resolve_all_includes_agent_settings(self):
        out = roles.resolve_all({"agents": {"review": {"model": "sonnet"}}})
        self.assertEqual(out["agent_settings"]["review"]["args"], ["--model", "sonnet"])
        self.assertEqual(out["agent_settings"]["coding"]["args"], [])


class PreflightAgentSettingsTest(unittest.TestCase):
    def _rows(self, cfg):
        rows = []
        preflight.check_agent_settings(lambda ok, name, detail="", fix="": rows.append((ok, name, detail, fix)), cfg)
        return rows

    def test_all_default_is_info_pass(self):
        rows = self._rows({})
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0][0])
        self.assertIn("預設", rows[0][2])

    def test_supported_setting_passes(self):
        rows = self._rows({"agents": {"review": {"model": "opus", "effort": "high"}}})
        self.assertTrue(all(r[0] for r in rows))
        self.assertTrue(any("review" in r[1] for r in rows))

    def test_unsupported_setting_fails_with_fix(self):
        rows = self._rows({"agents": {"coding": {"effort": "high"}}})  # codex 的 effort 未確認
        bad = [r for r in rows if not r[0]]
        self.assertEqual(len(bad), 1)
        self.assertIn("coding", bad[0][1])
        self.assertTrue(bad[0][3])

    def test_invalid_config_fails(self):
        rows = self._rows({"agents": {"coding": {"model": 5}}})   # 未知角色已改為警告（#316），以型別錯誤代表無效設定
        self.assertFalse(rows[0][0])


if __name__ == "__main__":
    unittest.main()
