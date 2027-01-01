import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))
import _paths  # noqa: F401
import coordinator  # noqa: E402
import use_check  # noqa: E402
from init_helpers import complete_marker, state_file, topic_record  # noqa: E402

CFG = ('[roles]\ncoding="codex"\nsupervise="claude"\nreview="claude"\ntriage="claude"\nresearch="agy"\n'
       '[coordinator]\nname="coord-main"\n[forge]\nrepo="o/r"\n[forge.accounts]\nadmin="adm"\nlead="lead-acct"\nbuilder="bld"\ntest_writer="tw"\nacceptance="acc"\nfinal_reviewer="fin"\nreviewer="rev"\n')


def setUpModule():
    from init_helpers import fake_gh_login
    fake_gh_login()


class Env(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.ws = os.path.join(self.tmp, "p_ws")
        os.makedirs(self.ws)
        complete_marker(self.ws)
        topic_record(self.ws)
        self.cfg = os.path.join(self.tmp, "c.toml")
        with open(self.cfg, "w", encoding="utf-8") as f:
            import launch_env
            self.config_text = launch_env.prepare(self, CFG, self.ws)
            f.write(self.config_text)
        self.state = state_file(self.ws)
        self.calls = []
        self.launcher = mock.Mock(return_value="i7-claude-lead")

    def herdr(self, argv):
        self.calls.append(list(argv))
        return 0, json.dumps({"result": {"agents": []}})

    def dispatch(self, *extra):
        out, err = io.StringIO(), io.StringIO()
        argv = ["dispatch", "--config", self.cfg, "--issue", "7", "--slug", "demo", "--ws", self.ws, "--cwd", self.tmp,
                "--state", self.state, *extra]
        with redirect_stdout(out), redirect_stderr(err):
            rc = coordinator.main(argv, run=self.herdr, launcher=self.launcher, now=100)
        return rc, out.getvalue(), err.getvalue()


class WorkspaceNameTest(Env):
    def herdr(self, argv):
        return 0, json.dumps({"result": {"agents": [], "panes": []}})

    def configure(self, name):
        settings = os.path.join(self.ws, ".herdr-tracks", "settings")
        os.makedirs(settings, exist_ok=True)
        with open(os.path.join(settings, "workspace_code.json"), "w", encoding="utf-8") as f:
            json.dump({"key": "workspace_code", "value": "sf"}, f)
        section = '[coordinator]\nname="coord-main"\n'
        with open(self.cfg, "w", encoding="utf-8") as f:
            f.write(self.config_text.replace(section, section.replace("coord-main", name) if name else ""))

    def precheck(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = use_check.main(["--config", self.cfg, "--ws", self.ws])
        return rc, out.getvalue(), err.getvalue()

    def test_mismatch_reports_both_names_and_remedy(self):
        self.configure("claude_workflow")
        for entry in (self.precheck, self.dispatch):
            with self.subTest(entry=entry.__name__):
                _, out, err = entry()
                message = "\n".join(line for line in (out + err).splitlines()
                                    if not line.startswith('{"names":'))
                self.assertIn("claude_workflow", message)
                self.assertIn("sf-coordinator", message)
                self.assertRegex(message, r"(?i)claude -n|改|修正|移除|刪除|啟動|設定為|更正|fix|change|remove|set |start|update")

    def check_success(self):
        for entry in (self.precheck, self.dispatch):
            with self.subTest(entry=entry.__name__):
                rc, out, err = entry()
                self.assertEqual(rc, 0, out + err)
                self.assertNotIn("[coordinator]", out + err)

    def test_matching_name(self):
        self.configure("sf-coordinator")
        self.check_success()

    def test_code_without_coordinator_section(self):
        self.configure(None)
        self.check_success()

    def test_configured_name_without_code(self):
        self.check_success()


class IgnoredNameTest(Env):
    def test_any_name_dispatches_warns_and_is_not_passed_to_lead(self):
        for name in ("boss", "nobody", "", " "):
            with self.subTest(name=repr(name)):
                self.setUp()
                rc, out, err = self.dispatch("--coordinator", name)
                self.assertEqual(rc, 0, out + err)
                self.launcher.assert_called_once()
                self.assertNotIn("--coordinator", self.launcher.call_args.kwargs["cmd"])
                self.assertEqual(err.count("--coordinator 已不使用"), 1, err)
                self.assertNotIn(["agent", "list"], self.calls)
                row = coordinator.StatusTable.load(self.state).rows[7]
                self.assertEqual(row["state"], "進行中")
                self.assertEqual(row["config"], os.path.abspath(self.cfg))

    def test_without_coordinator_no_warning(self):
        rc, out, err = self.dispatch()
        self.assertEqual(rc, 0, out + err)
        self.assertNotIn("--coordinator", err)

    def test_use_precheck_still_first(self):
        shutil.rmtree(os.path.join(self.ws, ".herdr-tracks"))
        rc, _, _ = self.dispatch("--coordinator", "nobody")
        self.assertEqual(rc, 6)
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
