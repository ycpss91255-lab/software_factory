import io
import json
import os
import sys
import unittest
from contextlib import redirect_stdout

import _paths  # noqa: F401
from init_helpers import complete_marker, state_file, topic_record  # noqa: E402
import coordinator  # noqa: E402
import report  # noqa: E402

CFG = ('[roles]\ncoding="codex"\nsupervise="claude"\nreview="claude"\ntriage="claude"\nresearch="agy"\n'
       '[coordinator]\nname="coord-main"\n[forge]\nrepo="o/r"\n[forge.accounts]\nadmin="adm"\nlead="lead-acct"\nbuilder="bld"\ntest_writer="tw"\nacceptance="acc"\nfinal_reviewer="fin"\nreviewer="rev"\n')
URL = "https://example.invalid/o/r/issues/7#issuecomment-9"


def cli(argv, **kw):
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = coordinator.main(argv, **kw)
    return rc, buf.getvalue()


def setUpModule():
    from init_helpers import fake_gh_login
    fake_gh_login()


class Env(unittest.TestCase):
    workspace_suffix = "/p_ws"

    def setUp(self):
        self.tmp = _paths.tmpdir()
        self.cfg = os.path.join(self.tmp, "c.toml")
        complete_marker(self.tmp)
        self.configure_workspace(self.tmp + self.workspace_suffix)
        topic_record(self.tmp + "/p_ws")
        self.state = state_file(self.tmp + "/p_ws")

    def configure_workspace(self, ws, home=None):
        with open(self.cfg, "w", encoding="utf-8") as f:
            import launch_env
            f.write(launch_env.prepare(self, CFG, ws, home))


class DispatchTest(Env):
    def test_dispatch_launches_lead_with_lead_run_command_and_saves_state(self):
        seen = {}

        def launcher(issue, config_path, workspace, cwd, gh_user, **kw):
            seen.update(issue=issue, config=config_path, workspace=workspace, cwd=cwd, gh_user=gh_user, cmd=kw.get("cmd"))
            return f"i{issue}-claude-lead"
        rc, out = cli(["dispatch", "--config", self.cfg, "--issue", "7", "--slug", "demo", "--ws", self.tmp + "/p_ws",
                       "--cwd", self.tmp, "--state", self.state, "--workspace", "w2"], launcher=launcher, now=100)
        self.assertEqual(rc, 0)
        self.assertEqual(seen["gh_user"], "lead-acct")
        self.assertEqual(seen["workspace"], "w2")
        self.assertIn("lead_run.py", seen["cmd"])
        self.assertIn("--issue 7", seen["cmd"])
        self.assertIn("--slug demo", seen["cmd"])
        self.assertEqual(json.loads(out)["agent"], "i7-claude-lead")
        t = coordinator.StatusTable.load(self.state)
        self.assertEqual(t.rows[7]["state"], "進行中")

    def test_dispatch_expands_tilde_in_lead_ws_and_default_box(self):
        import shlex
        from unittest.mock import patch

        seen = {}

        def launcher(issue, config_path, workspace, cwd, gh_user, **kw):
            seen.update(cwd=cwd, cmd=kw["cmd"], box=kw["box"])
            return f"i{issue}-claude-lead"

        home = _paths.tmpdir()
        ws = os.path.join(home, "p_ws")
        complete_marker(ws, home=home)
        self.configure_workspace(ws, home)
        topic_record(ws)
        with patch.dict(os.environ, HOME=home):
            rc, out = cli(["dispatch", "--config", self.cfg, "--issue", "7", "--slug", "demo",
                           "--ws", "~/p_ws", "--cwd", self.tmp, "--state", state_file(ws)], launcher=launcher, now=1)
        self.assertEqual(rc, 0, out)
        args = shlex.split(seen["cmd"])
        self.assertIn("--ws", args)
        self.assertEqual((args[args.index("--ws") + 1], seen["cwd"], seen["box"]),
                         (ws, ws, os.path.join(ws, ".box")))

    def test_exempt_issue_is_dispatched_when_its_content_is_unreadable(self):
        from test_expand import FakeGh, issue

        calls = []

        def launcher(issue, config_path, workspace, cwd, gh_user, **kw):
            calls.append("launch")
            return "x"

        def gh(*args):
            if "graphql" in args:
                return FakeGh({7: issue(7)})(*args)
            raise RuntimeError("gh 失敗")
        rc, out = cli(["dispatch", "--config", self.cfg, "--issue", "7", "--slug", "demo", "--ws", self.tmp + "/p_ws",
                       "--cwd", self.tmp, "--state", self.state], launcher=launcher, now=1, gh=gh)
        self.assertEqual(rc, 0, out)
        self.assertEqual(calls, ["launch"])

    def test_exempt_issue_is_dispatched_with_current_topic_record(self):
        from test_expand import FakeGh, issue

        body = "舊格式"
        topic_record(self.tmp + "/p_ws", body=body)
        calls = []

        def launcher(issue, config_path, workspace, cwd, gh_user, **kw):
            calls.append("launch")
            return "x"

        def gh(*args):
            if "graphql" in args:
                return FakeGh({7: issue(7, body=body)})(*args)
            return json.dumps({"body": body, "labels": [], "comments": []})
        rc, out = cli(["dispatch", "--config", self.cfg, "--issue", "7", "--slug", "demo", "--ws", self.tmp + "/p_ws",
                       "--cwd", self.tmp, "--state", self.state], launcher=launcher, now=1, gh=gh)
        self.assertEqual(rc, 0, out)
        self.assertEqual(calls, ["launch"])

    def test_bad_config_exit_1(self):
        rc, out = cli(["dispatch", "--config", self.tmp + "/none.toml", "--issue", "7", "--slug", "demo", "--ws", self.tmp,
                       "--cwd", self.tmp, "--state", state_file(self.tmp)], launcher=lambda *a, **k: "x", now=1)
        self.assertEqual(rc, 1)
        self.assertIn("error", json.loads(out))


class ReportTest(Env):
    def test_report_lines_are_refused_and_table_untouched(self):
        t = coordinator.StatusTable()
        t.dispatched(7, 1)
        t.save(self.state)
        for line in (f"done #7 {URL}", f"needs-decision #7 {URL}", f"{report.LEGACY_LABELS[0]} #7 {URL}", "亂寫"):
            rc, out = cli(["report", "--state", self.state, "--line", line], now=50)
            self.assertEqual(rc, 1, line)
            self.assertIn("status --refresh", json.loads(out)["error"])
            self.assertEqual(coordinator.StatusTable.load(self.state).rows[7]["state"], "進行中")


class StatusTest(Env):
    def test_status_prints_table(self):
        t = coordinator.StatusTable()
        t.dispatched(7, 1)
        t.save(self.state)
        rc, out = cli(["status", "--state", self.state], now=2)
        self.assertEqual(rc, 0)
        self.assertIn("| #7 | 進行中 |", out)

    def test_status_marks_stale(self):
        t = coordinator.StatusTable()
        t.dispatched(7, 0)
        t.save(self.state)
        rc, out = cli(["status", "--state", self.state, "--stale-timeout", "60"], now=1000)
        self.assertIn("疑似卡住", out)
        self.assertEqual(coordinator.StatusTable.load(self.state).rows[7]["state"], "疑似卡住")

    def test_empty_state_ok(self):
        rc, out = cli(["status", "--state", self.state], now=1)
        self.assertEqual(rc, 0)


class WatchTest(Env):
    def test_watch_records_agent_status(self):
        t = coordinator.StatusTable()
        t.dispatched(7, 1)
        t.save(self.state)
        calls = []

        def run(argv):
            calls.append(argv)
            return 0, json.dumps({"result": {"agent": {"agent_status": "blocked"}}})
        rc, out = cli(["watch", "--issue", "7", "--state", self.state, "--timeout-ms", "5000"], run=run, now=9)
        self.assertEqual(rc, 0)
        self.assertEqual(calls[0][:3], ["agent", "wait", "i7-claude-lead"])
        self.assertEqual(coordinator.StatusTable.load(self.state).rows[7]["state"], "被擋")
        self.assertIn("#7 被擋", out)

    def test_watch_timeout_keeps_state(self):
        t = coordinator.StatusTable()
        t.dispatched(7, 1)
        t.save(self.state)
        rc, out = cli(["watch", "--issue", "7", "--state", self.state], run=lambda a: (1, "timeout"), now=9)
        self.assertEqual(rc, 0)
        self.assertEqual(coordinator.StatusTable.load(self.state).rows[7]["state"], "進行中")

    def test_machine_forwarded(self):
        calls = []

        def run(argv):
            calls.append(argv)
            return 0, "{}"
        cli(["watch", "--issue", "7", "--state", self.state, "--machine", "M"], run=run, now=1)
        self.assertEqual(calls[0][:2], ["--machine", "M"])


class SourceTest(unittest.TestCase):
    def test_cli_does_not_call_gh_issue_or_pr_content(self):
        src = open(os.path.join(os.path.dirname(__file__), "..", "use", "coordinator.py"), encoding="utf-8").read()
        for bad in ("issue view", "pr view", "pr diff", "issue_body"):
            self.assertNotIn(bad, src)


class DispatchPassThroughTest(Env):
    def _cmd(self, extra):
        seen = {}

        def launcher(issue, config_path, workspace, cwd, gh_user, **kw):
            seen["cmd"] = kw.get("cmd")
            return f"i{issue}-claude-lead"
        rc, _ = cli(["dispatch", "--config", self.cfg, "--issue", "7", "--slug", "demo", "--ws", self.tmp + "/p_ws",
                     "--cwd", self.tmp, "--state", self.state, *extra], launcher=launcher, now=1)
        self.assertEqual(rc, 0)
        return seen["cmd"]

    def test_defaults_add_nothing(self):
        cmd = self._cmd([])
        self.assertNotIn("--branch-type", cmd)
        self.assertNotIn("--no-behavior", cmd)

    def test_branch_type_passed_through(self):
        self.assertIn("--branch-type docs", self._cmd(["--branch-type", "docs"]))

    def test_no_behavior_passed_through(self):
        self.assertIn("--no-behavior", self._cmd(["--no-behavior"]))

    def test_bad_branch_type_rejected(self):
        with self.assertRaises(SystemExit):
            self._cmd(["--branch-type", "weird"])


class FakeHerdr:
    def __init__(self, agents=(), tabs=()):
        self.calls = []
        self.agents, self.tabs = list(agents), list(tabs)

    def __call__(self, argv):
        argv = [a for a in argv if a not in ("--machine",)]
        self.calls.append(argv)
        if argv[:2] == ["agent", "list"]:
            return 0, json.dumps({"result": {"agents": self.agents}})
        if argv[:2] == ["tab", "list"]:
            return 0, json.dumps({"result": {"tabs": self.tabs}})
        if argv[:2] == ["pane", "list"]:
            panes = [{"pane_id": a["pane_id"], "tab_id": a["tab_id"]} for a in self.agents]
            return 0, json.dumps({"result": {"panes": panes}})
        return 0, ""

    def closed(self):
        return [c for c in self.calls if c[1] == "close"]


class DispatchFailureTest(Env):
    ARGV = ["dispatch", "--config", "{cfg}", "--issue", "7", "--slug", "demo", "--ws", "{tmp}/p_ws", "--cwd", "{tmp}",
            "--state", "{state}"]

    def argv(self):
        return [a.format(cfg=self.cfg, tmp=self.tmp, state=self.state) for a in self.ARGV]

    def failing(self, msg="herdr agent start i7-claude-lead 失敗：agent_not_ready: blocked during startup"):
        def launcher(*a, **k):
            raise RuntimeError(msg)
        return launcher

    def test_failure_records_blocked_and_exit_5(self):
        h = FakeHerdr()
        rc, out = cli(self.argv(), launcher=self.failing(), run=h, now=100)
        self.assertEqual(rc, 5)
        t = coordinator.StatusTable.load(self.state)
        self.assertEqual(t.rows[7]["state"], "被擋")
        res = json.loads(out.splitlines()[0])
        self.assertEqual(res["blocked"], 7)
        self.assertEqual(res["reason"], "agent_not_ready")
        self.assertTrue(res["hint"])

    def fail_after_creation(self, h, tab=None):
        def launcher(*args, **kwargs):
            if tab:
                h.tabs.append(tab)
            h.agents.append({"name": "i7-claude-lead", "tab_id": tab["tab_id"] if tab else "tx", "pane_id": "p7"})
            self.failing()()
        return launcher

    def test_failure_preserves_existing_team_tab(self):
        h = FakeHerdr(agents=[{"name": "i7-codex-builder", "tab_id": "t7", "pane_id": "p1"},
                              {"name": "i7-claude-reviewer-spec", "tab_id": "t7", "pane_id": "p2"}],
                      tabs=[{"tab_id": "t7", "label": "i7"}])
        rc, out = cli(self.argv(), launcher=self.failing("cannot restore lead"), run=h, now=1)
        self.assertEqual(rc, 5)
        result = json.loads(out.splitlines()[0])
        self.assertEqual(result["blocked"], 7)
        self.assertIn("cannot restore lead", result["error"])
        self.assertEqual(result["closed"], [])

    def test_failure_closes_only_new_lead_in_existing_team_tab(self):
        h = FakeHerdr(agents=[{"name": "i7-codex-builder", "tab_id": "tx", "pane_id": "p1"},
                              {"name": "i7-claude-reviewer-spec", "tab_id": "tx", "pane_id": "p2"}],
                      tabs=[{"tab_id": "tx", "label": "i7"}])
        rc, out = cli(self.argv(), launcher=self.fail_after_creation(h), run=h, now=1)
        self.assertEqual(rc, 5)
        self.assertEqual(json.loads(out.splitlines()[0])["closed"], ["pane p7"])
        self.assertEqual(h.closed(), [["pane", "close", "p7"]])

    def test_failure_closes_own_tab_and_panes_only(self):
        h = FakeHerdr(
            agents=[{"name": "i8-claude-lead", "tab_id": "t8", "pane_id": "p8"}],
            tabs=[{"tab_id": "t8", "label": "i8"}, {"tab_id": "t9", "label": "mine"}])
        launch = self.fail_after_creation(h, {"tab_id": "t7", "label": "󰄛 i7"})
        rc, out = cli(self.argv(), launcher=launch, run=h, now=1)
        self.assertEqual(rc, 5)
        self.assertEqual(h.closed(), [["tab", "close", "t7"]])
        self.assertEqual(json.loads(out.splitlines()[0])["closed"], ["tab t7"])

    def test_orphan_pane_of_own_agent_is_closed(self):
        h = FakeHerdr()
        cli(self.argv(), launcher=self.fail_after_creation(h), run=h, now=1)
        self.assertEqual(h.closed(), [["pane", "close", "p7"]])

    def test_tab_with_foreign_agent_is_kept(self):
        h = FakeHerdr(agents=[{"name": "user-shell", "tab_id": "tx", "pane_id": "p9"}],
                      tabs=[{"tab_id": "tx", "label": "i7"}])
        cli(self.argv(), launcher=self.fail_after_creation(h), run=h, now=1)
        self.assertEqual(h.closed(), [["pane", "close", "p7"]])

    def test_unknown_failure_has_generic_reason(self):
        h = FakeHerdr()
        rc, out = cli(self.argv(), launcher=self.failing("boom"), run=h, now=1)
        self.assertEqual(rc, 5)
        self.assertEqual(json.loads(out.splitlines()[0])["reason"], "launch_failed")

    def test_cleanup_failure_is_reported_not_raised(self):
        def bad(argv):
            raise OSError("herdr gone")
        rc, out = cli(self.argv(), launcher=self.failing(), run=bad, now=1)
        self.assertEqual(rc, 5)
        self.assertEqual(coordinator.StatusTable.load(self.state).rows[7]["state"], "被擋")
        self.assertIn("cleanup_error", json.loads(out.splitlines()[0]))

    def test_blocked_notifies_once(self):
        rc, out = cli(self.argv(), launcher=self.failing(), run=FakeHerdr(), now=1)
        self.assertEqual(out.splitlines()[1:], ["#7 被擋"])
        self.assertIsNone(coordinator.StatusTable.load(self.state).pop_notification())


class ScreenHerdr(FakeHerdr):
    def __init__(self, screen="", **kw):
        super().__init__(**kw)
        self.screen = screen

    def __call__(self, argv):
        a = [x for x in argv if x != "--machine"]
        if a[:2] == ["pane", "read"]:
            self.calls.append(a)
            return 0, self.screen
        return super().__call__(argv)


class DispatchClassifyTest(Env):
    ARGV = DispatchFailureTest.ARGV
    argv = DispatchFailureTest.argv
    failing = DispatchFailureTest.failing
    AGENTS = [{"name": "i7-claude-lead", "tab_id": "t7", "pane_id": "p7"}]
    TABS = [{"tab_id": "t7", "label": "i7"}]

    def herdr(self, screen):
        return ScreenHerdr(screen, agents=self.AGENTS, tabs=self.TABS)

    def test_trust_prompt_is_classified(self):
        h = self.herdr("─" * 110 + "\n Trust this folder?\n\n /w/demo\n\n Files here can run code without asking. "
                       "Learn more: https://code.claude.com/docs/en/permissions\n\n ❯ No, exit\n"
                       "   Yes, I trust this folder\n\n enter to confirm · esc to cancel")
        rc, out = cli(self.argv(), launcher=self.failing(), run=h, now=1)
        self.assertEqual(rc, 5)
        res = json.loads(out.splitlines()[0])
        self.assertEqual(res["reason"], "trust_folder")
        self.assertIn("trust.py", res["hint"])

    def test_login_prompt_is_classified(self):
        h = self.herdr(" Select login method:\n\n"
                       " ❯ 1. Claude account with subscription · Individual, Team, or Enterprise\n"
                       "   2. Anthropic Console account · API usage billing\n"
                       "   3. 3rd-party platform · Bedrock, Microsoft Foundry, Google Vertex AI")
        rc, out = cli(self.argv(), launcher=self.failing(), run=h, now=1)
        self.assertEqual(json.loads(out.splitlines()[0])["reason"], "login_required")

    def test_unknown_screen_keeps_generic_hint(self):
        h = self.herdr("some unrelated text")
        rc, out = cli(self.argv(), launcher=self.failing(), run=h, now=1)
        res = json.loads(out.splitlines()[0])
        self.assertEqual(res["reason"], "agent_not_ready")
        self.assertIn("pane read", res["hint"])

    def test_screen_read_before_close(self):
        h = ScreenHerdr("trust this folder")

        def launcher(*args, **kwargs):
            h.agents.extend(self.AGENTS)
            h.tabs.extend(self.TABS)
            self.failing()()
        cli(self.argv(), launcher=launcher, run=h, now=1)
        kinds = [c[1] for c in h.calls if c[1] in ("read", "close")]
        self.assertEqual(kinds[0], "read")
        self.assertIn("close", kinds)

    def test_only_own_panes_are_read_and_no_keys_sent(self):
        h = ScreenHerdr("trust this folder",
                        agents=self.AGENTS + [{"name": "i8-claude-lead", "tab_id": "t8", "pane_id": "p8"}],
                        tabs=self.TABS)
        cli(self.argv(), launcher=self.failing(), run=h, now=1)
        reads = [c for c in h.calls if c[:2] == ["pane", "read"]]
        self.assertEqual([c[2] for c in reads], ["p7"])
        self.assertFalse([c for c in h.calls if c[0] == "pane" and c[1] in ("send-keys", "send", "run", "type")])

    def test_read_failure_falls_back(self):
        class Boom(FakeHerdr):
            def __call__(self, argv):
                if "read" in argv:
                    raise OSError("gone")
                return super().__call__(argv)
        h = Boom(agents=self.AGENTS, tabs=self.TABS)
        rc, out = cli(self.argv(), launcher=self.failing(), run=h, now=1)
        self.assertEqual(rc, 5)
        self.assertEqual(json.loads(out.splitlines()[0])["reason"], "agent_not_ready")

    def test_screen_secrets_not_in_output(self):
        h = self.herdr("trust this folder ghp_" + "A" * 30)
        rc, out = cli(self.argv(), launcher=self.failing(), run=h, now=1)
        self.assertNotIn("ghp_" + "A" * 30, out)


if __name__ == "__main__":
    unittest.main()
