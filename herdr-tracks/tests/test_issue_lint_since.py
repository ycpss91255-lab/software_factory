"""既有 issue 豁免（#228、#242）：編號小於 issue_lint_since（init 寫入 <ws>/.herdr-tracks/settings/）的 issue，
不套用 body_lint issue、lead 啟動前的格式檢查與 Test seams 檢查；兩處共用 body_lint.is_exempt 這一個判斷函式。
缺設定＝不豁免並警告；--skip-issue-lint 只略過格式檢查（不略過 Test seams）並留言記錄原因（同一原因不重複）。全部以假 gh、臨時檔測試，不連 GitHub。"""
import io as _io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

HERE = os.path.dirname(__file__)
GATES = os.path.join(HERE, "..", "gates")
sys.path.insert(0, HERE)
sys.path.insert(0, GATES)
import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
from init_helpers import complete_marker  # noqa: E402
import body_lint  # noqa: E402
import lead_io  # noqa: E402
import lead_run  # noqa: E402
import test_lead_run as tlr  # noqa: E402
from test_coordinator_cli import Env, cli  # noqa: E402
from test_lead_io import FakeRun, mk  # noqa: E402

SEAMS_ONLY = "## Test seams\n- 介面X｜抓得到：A｜抓不到：B\n"   # 有 seams、缺其他四段：只有格式閘門會擋
CFG_HEAD = ('[roles]\ncoding="codex"\nsupervise="claude"\nreview="claude"\ntriage="claude"\nresearch="agy"\n'
            '[workspace]\ndefault_branch="main"\n')
CFG_TAIL = '[coordinator]\nname="coord-main"\n[forge]\nrepo="o/r"\n[forge.accounts]\nadmin="adm"\nlead="lead-acct"\nbuilder="bld"\ntest_writer="tw"\nacceptance="acc"\nfinal_reviewer="fin"\nreviewer="rev"\n'


def write_since(ws, value, raw=None):
    """寫一份 init／guided 風格的設定檔：{key, value}，value 是字串。"""
    d = os.path.join(ws, ".herdr-tracks", "settings")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "issue_lint_since.json"), "w", encoding="utf-8") as f:
        f.write(raw if raw is not None else json.dumps({"key": "issue_lint_since", "value": str(value)}))


def setUpModule():
    from init_helpers import fake_gh_login
    fake_gh_login()


class SinceConfigTest(unittest.TestCase):
    def setUp(self):
        self.ws = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(self.ws, ignore_errors=True))

    def test_missing_setting_is_none_not_a_hardcoded_default(self):
        self.assertIsNone(body_lint.issue_lint_since(self.ws))
        self.assertFalse(hasattr(body_lint, "DEFAULT_ISSUE_LINT_SINCE"))

    def test_value_comes_from_the_settings_file(self):
        write_since(self.ws, 242)
        self.assertEqual(body_lint.issue_lint_since(self.ws), 242)

    def test_bad_files_are_errors_not_passes(self):
        for raw in ("not json", "[]", json.dumps({"key": "other", "value": "5"}), json.dumps({"key": "issue_lint_since", "value": 5}),
                    json.dumps({"key": "issue_lint_since", "value": "0"}), json.dumps({"key": "issue_lint_since", "value": "-3"}),
                    json.dumps({"key": "issue_lint_since", "value": "abc"}), json.dumps({"key": "issue_lint_since", "value": "1.5"})):
            write_since(self.ws, 0, raw=raw)
            with self.assertRaises(ValueError, msg=raw):
                body_lint.issue_lint_since(self.ws)

    def test_validate_accepts_positive_integers_only(self):
        self.assertEqual(body_lint.validate_since(" 242 "), "242")
        for bad in ("", "0", "-1", "1.5", "abc", "1e3", "0x10"):
            with self.assertRaises(ValueError, msg=bad):
                body_lint.validate_since(bad)

    def test_exempt_only_below_since(self):
        self.assertTrue(body_lint.is_exempt(241, 242))
        self.assertTrue(body_lint.is_exempt(1, 242))
        self.assertFalse(body_lint.is_exempt(242, 242))      # 等於門檻：照常檢查
        self.assertFalse(body_lint.is_exempt(900, 242))
        self.assertFalse(body_lint.is_exempt(None, 242))     # 建立前還沒有編號：一律檢查
        self.assertFalse(body_lint.is_exempt(1, None))       # 缺設定：不豁免

    def test_legacy_toml_key_is_reported(self):
        self.assertIn("init", body_lint.legacy_config_problem({"gates": {"issue_lint_since": 231}}))
        self.assertIsNone(body_lint.legacy_config_problem({}))
        self.assertIsNone(body_lint.legacy_config_problem({"gates": {}}))


class CliExemptionTest(unittest.TestCase):
    def setUp(self):
        self.ws = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(self.ws, ignore_errors=True))

    def run_cli(self, text, *extra):
        with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8") as f:
            f.write(text)
        self.addCleanup(os.unlink, f.name)
        return subprocess.run([sys.executable, "-I", os.path.join(GATES, "body_lint.py"), "issue", f.name, *extra],
                              capture_output=True, text=True)

    def test_existing_issue_is_exempt_with_a_notice(self):
        write_since(self.ws, 242)
        p = self.run_cli(SEAMS_ONLY, "--issue", "100", "--ws", self.ws)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("豁免", p.stdout)
        self.assertIn("242", p.stdout)

    def test_issue_at_since_and_above_are_checked(self):
        write_since(self.ws, 242)
        self.assertEqual(self.run_cli(SEAMS_ONLY, "--issue", "242", "--ws", self.ws).returncode, 1)
        self.assertEqual(self.run_cli(SEAMS_ONLY, "--issue", "243", "--ws", self.ws).returncode, 1)

    def test_missing_setting_checks_and_warns_pointing_at_init(self):
        p = self.run_cli(SEAMS_ONLY, "--issue", "100", "--ws", self.ws)
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("issue_lint_since", p.stderr)
        self.assertIn("init", p.stderr)

    def test_no_number_is_checked(self):
        write_since(self.ws, 242)
        self.assertEqual(self.run_cli(SEAMS_ONLY, "--ws", self.ws).returncode, 1)

    def test_bad_setting_is_an_error_not_a_pass(self):
        write_since(self.ws, 0, raw="not json")
        self.assertEqual(self.run_cli(SEAMS_ONLY, "--issue", "1", "--ws", self.ws).returncode, 2)


class LeadVerifyExemptionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))

    def drive(self):
        d = tlr.FakeDrive()
        d.on("builder", tlr.ok(tlr.GOOD_BUILD))
        d.on("review-spec", tlr.ok(tlr.finding("spec")))
        d.on("review-standards", tlr.ok(tlr.finding("standards")))
        d.on("tester", tlr.ok(tlr.finding("tester")))
        return d

    def verify(self, **kw):
        r, d, _ = tlr.make(self.tmp, drive=self.drive(), io=tlr.FakeIO(body=kw.pop("body", SEAMS_ONLY)), **kw)
        return r.verify(7), d

    NO_SEAMS = "沒有 seams 的舊 issue"

    def test_issue_below_since_skips_the_format_gate(self):
        res, d = self.verify(issue_lint_since=100)
        self.assertNotIn("decision", res)
        self.assertTrue(d.calls)

    def test_issue_below_since_also_skips_the_seams_gate(self):       # #242：Test seams 檢查一併豁免
        res, d = self.verify(issue_lint_since=100, body=self.NO_SEAMS)
        self.assertNotIn("decision", res)
        self.assertTrue(d.calls)

    def test_issue_at_or_above_since_is_checked(self):
        for since in (7, 1):
            res, d = self.verify(issue_lint_since=since)
            self.assertEqual(res.get("decision", {}).get("kind"), "scope_change", since)
            self.assertEqual(d.calls, [])
            res, d = self.verify(issue_lint_since=since, body=self.NO_SEAMS)
            self.assertEqual(res.get("decision", {}).get("kind"), "seam_change", since)
            self.assertEqual(d.calls, [])

    def test_missing_setting_exempts_nothing(self):
        res, d = self.verify(issue_lint_since=None, body=self.NO_SEAMS)
        self.assertEqual(res.get("decision", {}).get("kind"), "seam_change")
        res, d = self.verify(issue_lint_since=None)
        self.assertEqual(res.get("decision", {}).get("kind"), "scope_change")

    def test_skip_flag_does_not_skip_the_seams_gate(self):
        res, d = self.verify(issue_lint_since=1, skip_issue_lint=True, body=self.NO_SEAMS)
        self.assertEqual(res.get("decision", {}).get("kind"), "seam_change")
        self.assertEqual(d.calls, [])

    def test_skip_flag_bypasses_the_format_gate_for_a_new_issue(self):
        res, d = self.verify(issue_lint_since=1, skip_issue_lint=True)
        self.assertNotIn("decision", res)
        self.assertTrue(d.calls)

    def test_both_gates_use_the_one_shared_decision_function(self):
        from unittest import mock
        with mock.patch.object(body_lint, "is_exempt", return_value=True) as m:
            res, d = self.verify(issue_lint_since=1, body=self.NO_SEAMS)     # 編號 7 >= 1 本來會擋；共用函式說豁免就豁免
        self.assertTrue(m.called)
        self.assertNotIn("decision", res)
        with mock.patch.object(body_lint, "is_exempt", return_value=False):
            res, d = self.verify(issue_lint_since=100, body=self.NO_SEAMS)   # 編號 7 < 100 本來會豁免；共用函式說不豁免就檢查
        self.assertEqual(res.get("decision", {}).get("kind"), "seam_change")

    def test_cli_uses_the_same_shared_function(self):
        from unittest import mock
        ws = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(ws, ignore_errors=True))
        write_since(ws, 1)
        f = os.path.join(ws, "b.md")
        with open(f, "w", encoding="utf-8") as fh:
            fh.write(SEAMS_ONLY)
        with mock.patch.object(body_lint, "is_exempt", return_value=True) as m, redirect_stdout(_io.StringIO()):
            rc = body_lint.main(["issue", f, "--issue", "7", "--ws", ws])
        self.assertTrue(m.called)
        self.assertEqual(rc, 0)


class MainWiringTest(unittest.TestCase):
    def plan(self, since, *args, issue="7", cfg_extra=""):
        tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp, ignore_errors=True))
        p = os.path.join(tmp, "c.toml")
        with open(p, "w", encoding="utf-8") as f:
            f.write(CFG_HEAD + cfg_extra + CFG_TAIL)
        ws = tmp + "/p_ws"
        complete_marker(ws)
        if since is not None:
            write_since(ws, since)
        buf = _io.StringIO()
        with redirect_stdout(buf):
            rc = lead_run.main(["--config", p, "--issue", issue, "--slug", "demo", "--ws", ws, "--cwd", tmp, "--dry-run", *args])
        return rc, json.loads(buf.getvalue())

    def test_plan_reports_exemption_around_the_boundary(self):
        rc, out = self.plan(242, issue="241")
        self.assertEqual((rc, out["issue_lint"]["since"], out["issue_lint"]["applies"], out["issue_lint"]["exempt"]), (0, 242, False, True))
        rc, out = self.plan(242, issue="242")
        self.assertEqual((out["issue_lint"]["applies"], out["issue_lint"]["exempt"]), (True, False))

    def test_plan_without_setting_exempts_nothing_and_warns(self):
        rc, out = self.plan(None, issue="3")
        self.assertEqual(rc, 0)
        il = out["issue_lint"]
        self.assertEqual((il["since"], il["applies"], il["exempt"]), (None, True, False))
        self.assertIn("init", il["warning"])
        self.assertIn("issue_lint_since", il["warning"])

    def test_skip_flag_shows_in_plan(self):
        rc, out = self.plan(1, "--skip-issue-lint", issue="300")
        self.assertEqual(out["issue_lint"]["skipped"], True)

    def test_bad_setting_is_a_config_error(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp, ignore_errors=True))
        p = os.path.join(tmp, "c.toml")
        with open(p, "w", encoding="utf-8") as f:
            f.write(CFG_HEAD + CFG_TAIL)
        ws = tmp + "/p_ws"
        complete_marker(ws)
        write_since(ws, 0, raw="not json")
        buf = _io.StringIO()
        with redirect_stdout(buf):
            rc = lead_run.main(["--config", p, "--issue", "7", "--slug", "demo", "--ws", ws, "--cwd", tmp, "--dry-run"])
        self.assertEqual(rc, 1)
        self.assertIn("issue_lint_since", json.loads(buf.getvalue()).get("error", ""))

    def test_legacy_toml_key_is_rejected_with_a_pointer_to_init(self):
        rc, out = self.plan(5, cfg_extra="[gates]\nissue_lint_since = 5\n")
        self.assertEqual(rc, 1)
        self.assertIn("init", out.get("error", ""))


class RecordSkipTest(unittest.TestCase):
    def setUp(self):
        self.run = FakeRun()
        self.io, _ = mk(self.run)

    def comments(self, bodies):
        self.run.on("gh", "issue", "view", out=json.dumps(bodies))

    def posted(self):
        return [c for c in self.run.cmds() if c[:3] == ["gh", "issue", "comment"]]

    def test_reason_is_recorded_once_with_a_machine_marker(self):
        self.comments([])
        self.assertTrue(self.io.record_skip_issue_lint(7, "既有 issue，內文早於新格式"))
        self.assertEqual(len(self.posted()), 1)

    def test_same_reason_is_not_posted_twice(self):
        marker = lead_io.skip_lint_marker("既有 issue")
        self.assertIn("herdr-tracks:skip-issue-lint:", marker)
        self.comments(["lead 略過 issue 格式檢查\n\n" + marker + "\n"])
        self.assertFalse(self.io.record_skip_issue_lint(7, "既有 issue"))
        self.assertEqual(self.posted(), [])

    def test_different_reason_is_posted_again(self):
        self.comments(["x\n" + lead_io.skip_lint_marker("原因甲") + "\n"])
        self.assertTrue(self.io.record_skip_issue_lint(7, "原因乙"))

    def test_apply_helper_reports_gh_failure_as_a_message(self):
        class IO:
            def record_skip_issue_lint(self, issue, reason):
                raise lead_io.GhError("gh 失敗")
        self.assertIn("gh 失敗", lead_run.apply_skip_issue_lint(IO(), 7, "r"))

        class OK:
            def record_skip_issue_lint(self, issue, reason):
                return True
        self.assertIsNone(lead_run.apply_skip_issue_lint(OK(), 7, "r"))


class RecordExemptTest(unittest.TestCase):
    def setUp(self):
        self.run = FakeRun()
        self.io, _ = mk(self.run)

    def comments(self, bodies):
        self.run.on("gh", "issue", "view", out=json.dumps(bodies))

    def posted(self):
        return [c for c in self.run.cmds() if c[:3] == ["gh", "issue", "comment"]]

    def test_exemption_is_recorded_once_with_a_machine_marker(self):
        self.comments([])
        self.assertTrue(self.io.record_lint_exempt(7, 242))
        self.assertEqual(len(self.posted()), 1)
        self.assertIn("herdr-tracks:lint-exempt:", lead_io.lint_exempt_marker(242))

    def test_same_threshold_is_not_posted_twice(self):
        self.comments(["lead 豁免\n\n" + lead_io.lint_exempt_marker(242) + "\n"])
        self.assertFalse(self.io.record_lint_exempt(7, 242))
        self.assertEqual(self.posted(), [])

    def test_a_different_threshold_is_posted_again(self):
        self.comments(["x\n" + lead_io.lint_exempt_marker(100) + "\n"])
        self.assertTrue(self.io.record_lint_exempt(7, 242))

    def test_apply_helper_only_records_when_exempt(self):
        calls = []

        class IO:
            def record_lint_exempt(self, issue, since):
                calls.append((issue, since))
                return True
        self.assertIsNone(lead_run.apply_lint_exempt(IO(), 7, 242))
        self.assertIsNone(lead_run.apply_lint_exempt(IO(), 242, 242))
        self.assertIsNone(lead_run.apply_lint_exempt(IO(), 7, None))
        self.assertEqual(calls, [(7, 242)])

    def test_apply_helper_reports_gh_failure_as_a_message(self):
        class IO:
            def record_lint_exempt(self, issue, since):
                raise lead_io.GhError("gh 失敗")
        self.assertIn("gh 失敗", lead_run.apply_lint_exempt(IO(), 7, 242))


class CoordinatorPassThroughTest(Env):
    def _cmd(self, extra):
        seen = {}

        def launcher(issue, config_path, workspace, cwd, gh_user, **kw):
            seen["cmd"] = kw.get("cmd")
            return f"i{issue}-claude-lead"
        complete_marker(self.tmp + "/p_ws")
        rc, _ = cli(["dispatch", "--config", self.cfg, "--issue", "7", "--slug", "demo", "--ws", self.tmp + "/p_ws",
                     "--cwd", self.tmp, "--state", self.state, *extra], launcher=launcher, now=1)
        self.assertEqual(rc, 0)
        return seen["cmd"]

    def test_default_adds_nothing(self):
        self.assertNotIn("--skip-issue-lint", self._cmd([]))

    def test_flag_and_reason_are_passed_through_quoted(self):
        cmd = self._cmd(["--skip-issue-lint", "舊 issue; 不補"])
        self.assertIn("--skip-issue-lint", cmd)
        self.assertIn("'舊 issue; 不補'", cmd)


if __name__ == "__main__":
    unittest.main()
