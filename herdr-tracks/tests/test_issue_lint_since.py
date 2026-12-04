"""既有 issue 豁免 issue 格式閘門（#228 追加）：[gates] issue_lint_since 之前的 issue 不套用 body_lint issue 與 lead 啟動前的格式檢查；
--skip-issue-lint 明確略過並在 issue 留一則留言記錄原因（同一原因不重複）。全部以假 gh、臨時檔測試，不連 GitHub。"""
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
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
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
CFG_TAIL = '[forge]\nrepo="o/r"\n[forge.accounts]\nadmin="adm"\nlead="lead-acct"\nbuilder="bld"\nreviewer="rev"\n'


class SinceConfigTest(unittest.TestCase):
    def test_default_is_the_first_number_after_the_gate_landed(self):
        self.assertEqual(body_lint.DEFAULT_ISSUE_LINT_SINCE, 231)
        self.assertEqual(body_lint.issue_lint_since({}), 231)
        self.assertEqual(body_lint.issue_lint_since({"gates": {}}), 231)

    def test_config_value_wins(self):
        self.assertEqual(body_lint.issue_lint_since({"gates": {"issue_lint_since": 300}}), 300)

    def test_bad_values_rejected(self):
        for bad in ("300", -1, 0, True, 1.5):
            with self.assertRaises(ValueError, msg=repr(bad)):
                body_lint.issue_lint_since({"gates": {"issue_lint_since": bad}})

    def test_exempt_only_below_since(self):
        cfg = {}
        self.assertTrue(body_lint.is_exempt(230, cfg))
        self.assertTrue(body_lint.is_exempt(1, cfg))
        self.assertFalse(body_lint.is_exempt(231, cfg))
        self.assertFalse(body_lint.is_exempt(900, cfg))
        self.assertFalse(body_lint.is_exempt(None, cfg))   # 建立前還沒有編號：一律檢查


class CliExemptionTest(unittest.TestCase):
    def run_cli(self, text, *extra):
        with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8") as f:
            f.write(text)
        self.addCleanup(os.unlink, f.name)
        return subprocess.run([sys.executable, "-I", os.path.join(GATES, "body_lint.py"), "issue", f.name, *extra],
                              capture_output=True, text=True)

    def config(self, since):
        d = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(d, ignore_errors=True))
        p = os.path.join(d, "c.toml")
        with open(p, "w", encoding="utf-8") as f:
            f.write(f"[gates]\nissue_lint_since = {since}\n")
        return p

    def test_existing_issue_is_exempt_with_a_notice(self):
        p = self.run_cli(SEAMS_ONLY, "--issue", "100")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("豁免", p.stdout)
        self.assertIn("231", p.stdout)

    def test_new_issue_number_is_checked(self):
        self.assertEqual(self.run_cli(SEAMS_ONLY, "--issue", "231").returncode, 1)

    def test_no_number_is_checked(self):
        self.assertEqual(self.run_cli(SEAMS_ONLY).returncode, 1)

    def test_config_since_moves_the_boundary(self):
        c = self.config(50)
        self.assertEqual(self.run_cli(SEAMS_ONLY, "--issue", "49", "--config", c).returncode, 0)
        self.assertEqual(self.run_cli(SEAMS_ONLY, "--issue", "50", "--config", c).returncode, 1)

    def test_bad_config_value_is_an_error_not_a_pass(self):
        c = self.config('"x"')
        self.assertEqual(self.run_cli(SEAMS_ONLY, "--issue", "1", "--config", c).returncode, 2)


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

    def test_issue_below_since_skips_the_format_gate(self):
        res, d = self.verify(issue_lint_since=100)
        self.assertNotIn("decision", res)
        self.assertTrue(d.calls)

    def test_issue_at_or_above_since_is_checked(self):
        for since in (7, 1):
            res, d = self.verify(issue_lint_since=since)
            self.assertEqual(res.get("decision", {}).get("kind"), "scope_change", since)
            self.assertEqual(d.calls, [])

    def test_seam_gate_still_applies_to_existing_issues(self):
        res, d = self.verify(issue_lint_since=100, body="沒有 seams 的舊 issue")
        self.assertEqual(res.get("decision", {}).get("kind"), "seam_change")
        self.assertEqual(d.calls, [])

    def test_skip_flag_bypasses_the_format_gate_for_a_new_issue(self):
        res, d = self.verify(issue_lint_since=1, skip_issue_lint=True)
        self.assertNotIn("decision", res)
        self.assertTrue(d.calls)


class MainWiringTest(unittest.TestCase):
    def plan(self, cfg_extra, *args, issue="7"):
        tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp, ignore_errors=True))
        p = os.path.join(tmp, "c.toml")
        with open(p, "w", encoding="utf-8") as f:
            f.write(CFG_HEAD + cfg_extra + CFG_TAIL)
        buf = _io.StringIO()
        with redirect_stdout(buf):
            complete_marker(tmp + "/p_ws")
            rc = lead_run.main(["--config", p, "--issue", issue, "--slug", "demo", "--ws", tmp + "/p_ws", "--cwd", tmp, "--dry-run", *args])
        return rc, json.loads(buf.getvalue())

    def test_plan_reports_exemption_from_the_default(self):
        rc, out = self.plan("", issue="230")
        self.assertEqual((rc, out.get("issue_lint")), (0, {"since": 231, "applies": False, "skipped": False}))
        rc, out = self.plan("", issue="231")
        self.assertEqual(out.get("issue_lint"), {"since": 231, "applies": True, "skipped": False})

    def test_plan_reads_gates_section(self):
        rc, out = self.plan("[gates]\nissue_lint_since = 5\n", issue="7")
        self.assertEqual(out.get("issue_lint"), {"since": 5, "applies": True, "skipped": False})

    def test_skip_flag_shows_in_plan(self):
        rc, out = self.plan("", "--skip-issue-lint", issue="300")
        self.assertEqual(out.get("issue_lint"), {"since": 231, "applies": True, "skipped": True})

    def test_bad_since_is_a_config_error(self):
        rc, out = self.plan("[gates]\nissue_lint_since = \"x\"\n")
        self.assertEqual(rc, 1)
        self.assertIn("issue_lint_since", out.get("error", ""))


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
