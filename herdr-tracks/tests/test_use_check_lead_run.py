import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))
import _paths  # noqa: F401
import init  # noqa: E402
import lead  # noqa: E402
import lead_io  # noqa: E402
import lead_run  # noqa: E402
import team_layout  # noqa: E402
from init_helpers import complete_marker, dispatched, snapshot  # noqa: E402
from test_lead_run import GOOD_ISSUE, unknown_quota  # noqa: E402
from test_ws_code_names import configure_code  # noqa: E402

CFG = ('[roles]\ncoding="codex"\nsupervise="claude"\nreview="claude"\ntriage="claude"\nresearch="agy"\n'
       '[workspace]\ndefault_branch="main"\n'
       '[forge]\nrepo="o/r"\n[forge.accounts]\nadmin="adm"\nlead="lead-acct"\nbuilder="bld"\ntest_writer="tw"\nacceptance="acc"\nfinal_reviewer="fin"\nreviewer="rev"\n')


def setUpModule():
    from init_helpers import fake_gh_login
    fake_gh_login()


class Workspace(unittest.TestCase):
    EXTRA_CFG = ""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.ws = os.path.join(self.tmp, "p_ws")
        os.makedirs(self.ws)
        self.home = os.path.join(self.tmp, "home")
        os.makedirs(self.home)
        self.cfg = os.path.join(self.tmp, "c.toml")
        with open(self.cfg, "w", encoding="utf-8") as f:
            f.write(CFG + self.EXTRA_CFG)

    def run_main(self, *extra, env=None):
        out, err = io.StringIO(), io.StringIO()
        argv = ["--config", self.cfg, "--issue", "7", "--slug", "demo", "--ws", self.ws, "--cwd", self.tmp, *extra]
        with redirect_stdout(out), redirect_stderr(err), mock.patch.dict(os.environ, env or {}):
            rc = lead_run.main(argv, home=self.home)
        return rc, out.getvalue(), err.getvalue()


class Env(Workspace):
    def setUp(self):
        super().setUp()
        self.started = self.enterContext(mock.patch.object(lead, "run_issue_safe",
                                                          side_effect=AssertionError("init 未完成卻啟動了 workflow")))
        self.io = self.enterContext(mock.patch.object(lead_io, "LeadIO"))


class ConflictReportTest(Workspace):
    def test_exit_8_reports_conflict_on_issue(self):
        complete_marker(self.ws, home=self.home)
        unknown_quota(self.ws)
        configure_code(self.ws, "sf")
        dispatched(self, ["--config", self.cfg, "--issue", "7", "--slug", "demo", "--ws", self.ws, "--cwd", self.tmp],
                   home=self.home)
        worktree = os.path.join(self.ws, "worktree", "7", "demo")
        subprocess.run(["git", "init", "-q", worktree], check=True)
        table = team_layout.new_table(7, "t1", "w1", None, False, 0.5)
        table["slots"]["lead"] = "p1"
        team_layout.save_table(os.path.join(self.ws, ".box"), 7, table)
        own = {"workspace_id": "w1", "tab_id": "t0", "pane_id": "p0",
               "cwd": worktree}
        other = {"workspace_id": "w1", "tab_id": "t8", "pane_id": "p8"}
        agents = [dict(own, name="sf-coordinator"), dict(other, name="sf-i7-builder")]
        panes = [dict(own, label="sf-coordinator"), other,
                 {"workspace_id": "w1", "tab_id": "t1", "pane_id": "p1", "label": "sf-i7-lead"}]

        def herdr(argv):
            data = {("agent", "list"): {"agents": agents}, ("pane", "list"): {"panes": panes}}
            return 0, json.dumps({"result": data[tuple(argv[:2])]})

        self.enterContext(mock.patch.object(team_layout, "subprocess_run", herdr))
        forge = lead_io.LeadIO("o/r", "lead-acct", box=os.path.join(self.ws, ".box"))
        self.enterContext(mock.patch.object(lead_io, "LeadIO", return_value=forge))
        forge.issue_body = mock.Mock(return_value=GOOD_ISSUE)
        forge.issue_comments = mock.Mock(return_value=[])
        forge.issue_comment_records = mock.Mock(return_value=[])
        forge.labels = mock.Mock(return_value=[])
        forge.pr_state = mock.Mock(return_value=None)
        labels, comments = set(), []
        forge.add_label = lambda issue, label: labels.add((issue, label))
        forge.comment = lambda issue, body: comments.append((issue, body)) or "url"
        rc, out, err = self.run_main("--workspace", "w1", env={"HERDR_PANE_ID": "p0", "HERDR_WORKSPACE_ID": "w1"})
        self.assertEqual(rc, 8, out + err)
        self.assertIn((7, "needs-coordinator"), labels)
        self.assertTrue(any(issue == 7 and "sf-i7-builder" in body for issue, body in comments), comments)
        for issue, body in comments:
            if issue == 7 and "sf-i7-builder" in body:
                self.assertNotIn("sf-coordinator", body)


class BlockedTest(Env):
    def write_corrupt(self):
        os.makedirs(os.path.dirname(init.marker_path(self.ws)))
        with open(init.marker_path(self.ws), "w", encoding="utf-8") as f:
            f.write("{壞掉")

    def scenarios(self):
        names = [i.name for i in init.items()]
        yield "無標記", lambda: None
        yield "損毀", self.write_corrupt
        yield "缺項", lambda: complete_marker(self.ws, drop=[names[0]])
        yield "未完成", lambda: complete_marker(self.ws, states={names[0]: "missing"})

    def test_blocked_exit_6_with_json_and_nothing_started(self):
        for label, setup in self.scenarios():
            for extra in ([], ["--dry-run"]):
                with self.subTest(label, extra=extra):
                    shutil.rmtree(os.path.join(self.ws, ".herdr-tracks"), ignore_errors=True)
                    setup()
                    before = snapshot(self.tmp)
                    rc, out, _ = self.run_main(*extra)
                    self.assertEqual(rc, 6)
                    res = json.loads(out)
                    self.assertEqual(res["status"], "init-incomplete")
                    self.assertIn("init.py --ws " + self.ws, res["hint"])
                    self.assertIn("interactive mode", res["hint"])
                    self.assertEqual(snapshot(self.tmp), before)
                    self.started.assert_not_called()
                    self.io.assert_not_called()

    def test_missing_items_are_listed(self):
        name = init.items()[0].name
        complete_marker(self.ws, drop=[name])
        rc, out, _ = self.run_main()
        self.assertEqual(json.loads(out)["missing"], [name])

    def test_no_bypass_flag_or_env_unblocks(self):
        combos = [["--no-behavior"], ["--skip-issue-lint"], ["--skip-issue-lint", "因為測試"], ["--ignore-pr", "5"],
                  ["--base", "main"], ["--box", os.path.join(self.tmp, "box")], ["--dry-run", "--no-behavior"],
                  ["--max-failures", "99"], ["--branch-type", "fix"]]
        envs = [{}, {"HERDR_SKIP_INIT_CHECK": "1"}, {"SKIP_INIT_CHECK": "1"}, {"HERDR_TRACKS_FORCE": "1"}, {"CI": "1"}]
        for extra in combos:
            for env in envs:
                with self.subTest(extra=extra, env=env):
                    rc, out, _ = self.run_main(*extra, env=env)
                    self.assertEqual(rc, 6)
                    self.assertEqual(json.loads(out)["status"], "init-incomplete")
        self.started.assert_not_called()
        self.io.assert_not_called()

    def test_skip_flags_for_the_check_do_not_exist(self):
        for flag in ("--skip-init-check", "--no-init-check", "--force", "--skip-init", "--no-precheck", "--skip-precheck"):
            with self.subTest(flag):
                with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as cm:
                    lead_run.main(["--config", self.cfg, "--issue", "7", "--slug", "demo", "--ws", self.ws, "--cwd", self.tmp, flag])
                self.assertEqual(cm.exception.code, 2)
        out = io.StringIO()
        with redirect_stdout(out), self.assertRaises(SystemExit):
            lead_run.main(["--help"])
        for word in ("skip-init", "no-init", "skip-precheck"):
            self.assertNotIn(word, out.getvalue())


class PassTest(Env):
    def test_complete_marker_passes_dry_run(self):
        complete_marker(self.ws, home=self.home)
        rc, out, err = self.run_main("--dry-run", env={"HOME": self.home})
        self.assertEqual(rc, 0)
        self.assertTrue(json.loads(out)["dry_run"])
        self.assertEqual(err, "警告：code_review 與 coding 同廠牌（codex）\n")

    def test_outdated_marker_warns_on_stderr_but_runs_by_default(self):
        complete_marker(self.ws, skill_version="0.0.1")
        rc, out, err = self.run_main("--dry-run")
        self.assertEqual(rc, 0)
        json.loads(out)
        self.assertIn("rerun init", err)


class OutdatedBlockTest(Env):
    EXTRA_CFG = '[init]\noutdated = "block"\n'

    def test_outdated_marker_blocks_when_configured(self):
        complete_marker(self.ws, skill_version="0.0.1")
        rc, out, _ = self.run_main("--dry-run")
        self.assertEqual(rc, 6)
        self.assertIn("0.0.1", json.loads(out)["error"])


class BadConfigTest(Env):
    EXTRA_CFG = '[init]\noutdated = "maybe"\n'

    def test_invalid_setting_is_a_config_error(self):
        complete_marker(self.ws)
        rc, out, _ = self.run_main("--dry-run")
        self.assertEqual(rc, 1)
        self.assertIn("outdated", json.loads(out)["error"])


if __name__ == "__main__":
    unittest.main()
