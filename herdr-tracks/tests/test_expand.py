import hashlib
import io
import json
import os
import shlex
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))
import _paths  # noqa: F401
import coordinator  # noqa: E402
import expand  # noqa: E402
import launch_env  # noqa: E402
from fake_herdr import FakeHerdr  # noqa: E402
from init_helpers import complete_marker, state_file, topic_record  # noqa: E402

CFG = ('[roles]\ncoding="codex"\nsupervise="claude"\nreview="claude"\ntriage="claude"\nresearch="agy"\n'
       '[coordinator]\nname="coord-main"\n[forge]\nrepo="o/r"\n[forge.accounts]\nadmin="adm"\nlead="lead-acct"\nbuilder="bld"\ntest_writer="tw"\nacceptance="acc"\nfinal_reviewer="fin"\nreviewer="rev"\n')


def issue(n, state="OPEN", body="", blocked_by=(), parent=None, subs=()):
    nodes = lambda xs: {"nodes": [{"number": a, "state": b} for a, b in xs]}  # noqa: E731
    return {"number": n, "state": state, "title": f"t{n}", "body": body, "blockedBy": nodes(blocked_by),
            "subIssues": nodes(subs), "parent": None if parent is None else {"number": parent[0], "subIssues": nodes(parent[1])}}


def abandon_notice(n, reason="改由其他 issue 處理"):
    digest = hashlib.sha256(reason.encode()).hexdigest()[:12]
    return (f"結論：lead 放棄 issue #{n}（尚無 PR）\n\n原因：{reason}\n\n"
            "接著整組關閉 issue team：關閉非 lead 的 agent 與 pane、清理 worktree、信任記錄與位置表；遠端分支與舊 PR 不動。\n\n"
            f"<!-- herdr-tracks:abandon:{digest} -->\n\n依據：https://github.com/o/r/issues/{n}\n\n"
            f"<!-- outbox:{digest:0<32} -->\n")


def setUpModule():
    from init_helpers import fake_gh_cli
    fake_gh_cli()


class FakeGh:
    def __init__(self, issues, fail=()):
        self.issues, self.fail, self.calls = issues, set(fail), []

    def __call__(self, *args):
        self.calls.append(list(args))
        view = args[:2] == ("issue", "view")
        n = int(args[2] if view else next(a for a in args if a.startswith("number=")).split("=", 1)[1])
        if n in self.fail or n not in self.issues:
            raise RuntimeError("gh 失敗")
        if view:
            return json.dumps({"body": self.issues[n]["body"], "labels": [], "comments": []})
        return json.dumps({"data": {"repository": {"issue": self.issues[n]}}})


class Env(unittest.TestCase):
    CAP = 8

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.ws = os.path.join(self.tmp, "p_ws")
        os.makedirs(self.ws)
        complete_marker(self.ws)
        self.cfg = os.path.join(self.tmp, "c.toml")
        with open(self.cfg, "w", encoding="utf-8") as f:
            f.write(launch_env.prepare(self, CFG, self.ws))
        self.state = state_file(self.ws)
        self.launched = []
        self.fail_launch = set()
        self.gh = FakeGh({})

    def launcher(self, n, *a, **kw):
        if n in self.fail_launch:
            raise RuntimeError("launch_failed")
        self.launched.append(n)
        return f"i{n}-claude-lead"

    def herdr(self, argv):
        return 0, json.dumps({"result": {"agents": [], "tabs": [], "panes": []}})

    def resources(self, cfg=None, running=None, machine=None):
        self.cap_calls = getattr(self, "cap_calls", []) + [running]
        return {"slots": max(0, self.CAP - running), "source": "test"}

    def call(self, *argv):
        for n, data in list(self.gh.issues.items()):
            topic_record(self.ws, n, data["body"])
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = coordinator.main(list(argv), run=self.herdr, launcher=self.launcher, now=100, gh=self.gh,
                                  resources=self.resources)
        return rc, out.getvalue(), err.getvalue()

    def batch(self, spec, *extra):
        return self.call("dispatch", "--config", self.cfg, "--issues", spec, "--ws", self.ws, "--cwd", self.tmp,
                         "--state", self.state, *extra)

    @staticmethod
    def summary(out):
        lines = [json.loads(x) for x in out.splitlines() if x.startswith("{")]
        return next(x["expand"] for x in lines if "expand" in x)

    def abandoned(self, *issues):
        comments = json.dumps([{"author": {"login": "lead-acct"}, "body": abandon_notice(n)} for n in issues])
        self.enterContext(mock.patch.dict(os.environ, FAKE_ISSUE_COMMENTS=comments))

    def states(self):
        return {n: r["state"] for n, r in coordinator.StatusTable.load(self.state).rows.items()}


class LeadHerdr(FakeHerdr):
    def __init__(self):
        super().__init__()
        self.commands = {}

    def __call__(self, argv):
        if argv[:2] == ["pane", "process-info"]:
            pane = argv[argv.index("--pane") + 1]
            process = {"pid": 1, "name": "fish", "argv": ["fish"], "cmdline": "fish"}
            if pane in self.commands:
                command = self.commands[pane]
                process = {"pid": 2, "name": "python3", "argv": command, "cmdline": shlex.join(command)}
            return 0, json.dumps({"result": {"process_info": {
                "pane_id": pane, "shell_pid": 1, "foreground_processes": [process]}}})
        if argv[:2] == ["pane", "run"] and "lead_run.py" in argv[3]:
            self.commands[argv[2]] = shlex.split(argv[3])[1:]
        return super().__call__(argv)


class BatchDispatchTest(Env):
    @mock.patch.dict(os.environ, HERDR_TRACKS_AGENT="1", HERDR_TRACKS_ROLE="dispatcher")
    def test_dispatcher_watch_resumes_ready_queue_once(self):
        self.CAP = 0
        self.gh = FakeGh({7: issue(7)})
        rc, out, err = self.batch("7:demo")
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(self.launched, [])
        self.CAP = 2
        for _ in range(2):
            with redirect_stdout(io.StringIO()) as out:
                rc = coordinator.main(["watch", "--all", "--stuck", "--once", "--state", self.state,
                                       "--ws", self.ws, "--config", self.cfg],
                                      run=self.herdr, launcher=self.launcher, gh=self.gh, resources=self.resources,
                                      forge=lambda n: {}, now=101)
            self.assertEqual(rc, 0, out.getvalue())
            self.assertEqual(self.launched, [7])

    def dispatcher_watch(self, now, forge=lambda n: {}):
        out = io.StringIO()
        with mock.patch.dict(os.environ, HERDR_TRACKS_AGENT="1", HERDR_TRACKS_ROLE="dispatcher"), redirect_stdout(out):
            rc = coordinator.main(["watch", "--all", "--stuck", "--once", "--state", self.state,
                                   "--ws", self.ws, "--config", self.cfg],
                                  run=self.herdr, launcher=self.launcher, gh=self.gh, resources=self.resources,
                                  forge=forge, now=now)
        self.assertEqual(rc, 0, out.getvalue())
        return out.getvalue()

    def test_dispatcher_keeps_dispatching_while_question_waits(self):
        import forge_state
        import session_message
        from test_lead import FakeIO

        self.CAP = 1
        self.gh = FakeGh({7: issue(7), 8: issue(8)})
        rc, out, err = self.batch("7:a,8:b")
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(self.launched, [7])
        lead_io = FakeIO([])
        session_message.compose("needs-decision", 7, "coord-main", "coord-main", lead_io,
                                text="問題：保留舊格式嗎？選項：保留兩版、只留新版")
        url = "https://example.invalid/o/r/issues/7#issuecomment-90"
        asked = json.dumps({"state": "OPEN", "labels": [{"name": "needs-decision"}],
                            "comments": [{"author": {"login": "lead"}, "url": url, "body": lead_io.comments[0]}]})
        quiet = json.dumps({"state": "OPEN", "labels": [], "comments": []})
        forge = forge_state.GitHubForge("o/r", lambda *args: asked if args[2] == "7" else quiet, ["lead"])
        self.CAP = 2
        first = self.dispatcher_watch(101, forge)
        self.assertIn(url, first)
        self.assertEqual(self.launched, [7, 8])
        self.assertNotIn(url, self.dispatcher_watch(102, forge))
        self.assertEqual(self.launched, [7, 8])

    def test_dispatcher_continues_interrupted_batch_without_duplicates(self):
        class Killed(BaseException):
            pass

        start = self.launcher

        def interrupted(n, *args, **kwargs):
            if n == 8:
                raise Killed
            return start(n, *args, **kwargs)

        self.gh = FakeGh({7: issue(7), 8: issue(8)})
        with mock.patch.object(self, "launcher", interrupted), self.assertRaises(Killed):
            self.batch("7:a,8:b")
        self.assertEqual(self.launched, [7])
        for now in (101, 102):
            self.dispatcher_watch(now)
            self.assertEqual(self.launched, [7, 8])

    def test_dispatcher_resumes_lead_started_before_interruption(self):
        import fcntl

        class Killed(BaseException):
            pass

        start = self.launcher
        box = os.path.join(self.ws, ".box")
        os.makedirs(box, exist_ok=True)
        lock = open(os.path.join(box, "lead-7.lock"), "w", encoding="utf-8")
        self.addCleanup(lock.close)

        def interrupted(n, *args, **kwargs):
            start(n, *args, **kwargs)
            fcntl.flock(lock, fcntl.LOCK_EX)
            raise Killed

        self.gh = FakeGh({7: issue(7)})
        with mock.patch.object(self, "launcher", interrupted), self.assertRaises(Killed):
            self.batch("7:a")
        self.assertEqual(self.launched, [7])
        self.assert_resumed_lead_report()

    def test_dispatcher_resumes_live_lead_before_lock(self):
        from test_coordinator_stuck import FakeHerdr, WORK

        class Killed(BaseException):
            pass

        self.herdr = FakeHerdr({})
        start = self.launcher

        def interrupted(n, *args, **kwargs):
            name = start(n, *args, **kwargs)
            self.herdr.screens[name] = WORK
            raise Killed

        self.gh = FakeGh({7: issue(7)})
        with mock.patch.object(self, "launcher", interrupted), self.assertRaises(Killed):
            self.batch("7:a")
        self.assertEqual(self.launched, [7])
        self.assert_resumed_lead_report()

    def interrupt_real_launch(self, after_command=None):
        import lead

        class Killed(BaseException):
            pass

        self.herdr = LeadHerdr()

        def call(*argv):
            if "lead_run.py" in argv[-1] and after_command is None:
                raise Killed
            rc, out = self.herdr(list(argv))
            if rc:
                raise RuntimeError(out)
            if "lead_run.py" in argv[-1]:
                self.launched.append(7)
                after_command()
                raise Killed
            return json.loads(out)

        def interrupted(*args, **kwargs):
            return lead.launch(*args, herdr=call, sleep=lambda s: None, **kwargs)

        self.gh = FakeGh({7: issue(7)})
        with mock.patch.object(self, "launcher", interrupted), self.assertRaises(Killed):
            self.batch("7:a")
        self.assertEqual(self.launched, [7] if after_command else [])

    def test_dispatcher_launches_lead_when_pane_has_no_command(self):
        self.interrupt_real_launch()
        self.assertEqual(len(self.herdr.tabs), 1)
        self.assert_resumed_lead_report()

    def test_dispatcher_launches_lead_despite_older_run_files(self):
        import round_restart

        box = os.path.join(self.ws, ".box")
        round_restart.update_state(box, 7, issue_contract=["目標", "標準", "介面"], created_branch="feat/7-a")
        lock = os.path.join(box, "lead-7.lock")
        open(lock, "a", encoding="utf-8").close()
        for path in (round_restart.state_path(box, 7), lock):
            os.utime(path, (50, 50))
        self.interrupt_real_launch()
        self.assert_resumed_lead_report()

    def test_dispatcher_resumes_lead_command_before_lock(self):
        self.interrupt_real_launch(lambda: None)
        self.assert_resumed_lead_report()

    def test_dispatcher_resumes_lead_finished_before_restart(self):
        import round_restart

        box = os.path.join(self.ws, ".box")

        def finished():
            round_restart.update_state(box, 7, issue_contract=["目標", "標準", "介面"])
            round_restart.update_state(box, 7, created_branch="feat/7-a")
            open(os.path.join(box, "lead-7.lock"), "a", encoding="utf-8").close()
            self.herdr.commands.clear()

        self.interrupt_real_launch(finished)
        self.assert_resumed_lead_report()

    def assert_resumed_lead_report(self):
        self.dispatcher_watch(101)
        self.assertEqual(self.launched, [7])
        url = "https://example.invalid/o/r/issues/7#issuecomment-9"
        report = {"kind": "needs-coordinator", "handoff_url": url}
        reports = lambda n: report if n == 7 else {}  # noqa: E731
        alert = self.dispatcher_watch(102, reports)
        self.assertEqual(self.launched, [7])
        self.assertEqual(alert.count(url), 1, alert)
        self.assertNotIn(url, self.dispatcher_watch(103, reports))
        self.assertEqual(self.launched, [7])

    def test_independent_issues_all_start_at_once(self):
        self.gh = FakeGh({1: issue(1), 2: issue(2), 3: issue(3)})
        rc, out, err = self.batch("1:a,2:b,3:c")
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(sorted(self.launched), [1, 2, 3])
        self.assertEqual(self.states(), {1: "進行中", 2: "進行中", 3: "進行中"})
        self.assertEqual(sorted(self.summary(out)["dispatched"]), [1, 2, 3])

    def test_bare_numbers_are_accepted(self):
        self.gh = FakeGh({1: issue(1), 2: issue(2)})
        rc, out, err = self.batch("1,2")
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(sorted(self.launched), [1, 2])

    def test_open_blocked_by_is_deferred_with_blockers(self):
        self.gh = FakeGh({1: issue(1), 2: issue(2, blocked_by=[(1, "OPEN")]), 3: issue(3)})
        rc, out, _ = self.batch("1:a,2:b,3:c")
        self.assertEqual(rc, 0)
        self.assertEqual(sorted(self.launched), [1, 3])
        d = {x["issue"]: x for x in self.summary(out)["deferred"]}
        self.assertEqual(d[2]["reason"], "blocked_by")
        self.assertEqual(d[2]["blockers"], [1])
        self.assertNotIn(2, self.states())

    def test_closed_blocker_does_not_defer(self):
        self.gh = FakeGh({2: issue(2, blocked_by=[(1, "CLOSED")])})
        self.batch("2:b")
        self.assertEqual(self.launched, [2])

    def test_one_launch_failure_does_not_stop_the_others(self):
        self.gh = FakeGh({1: issue(1), 2: issue(2), 3: issue(3)})
        self.fail_launch = {2}
        rc, out, _ = self.batch("1:a,2:b,3:c")
        self.assertNotEqual(rc, 0)
        self.assertEqual(sorted(self.launched), [1, 3])
        self.assertEqual(self.states(), {1: "進行中", 2: "被擋", 3: "進行中"})
        self.assertEqual(self.summary(out)["failed"], [2])

    def test_relations_unreadable_defers_that_issue_only(self):
        self.gh = FakeGh({1: issue(1), 3: issue(3)}, fail={2})
        rc, out, _ = self.batch("1:a,2:b,3:c")
        self.assertEqual(sorted(self.launched), [1, 3])
        d = {x["issue"]: x for x in self.summary(out)["deferred"]}
        self.assertEqual(d[2]["reason"], "relations_unavailable")

    def test_single_issue_without_dependency_dispatches(self):
        self.gh = FakeGh({7: issue(7)})
        rc, out, err = self.call("dispatch", "--config", self.cfg, "--issue", "7", "--slug", "demo", "--ws", self.ws,
                                 "--cwd", self.tmp, "--state", self.state)
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(self.launched, [7])

    def test_issue_and_issues_are_exclusive_and_slug_required_for_single(self):
        with self.assertRaises(SystemExit):
            self.call("dispatch", "--config", self.cfg, "--issue", "7", "--issues", "1", "--ws", self.ws,
                      "--cwd", self.tmp, "--state", self.state)
        with self.assertRaises(SystemExit):
            self.call("dispatch", "--config", self.cfg, "--issue", "7", "--ws", self.ws, "--cwd", self.tmp,
                      "--state", self.state)


class BypassTest(Env):
    def test_dependency_set_outside_body_is_detected(self):
        self.gh = FakeGh({2: issue(2, body="沒有任何相依字樣", blocked_by=[(9, "OPEN")])})
        _, out, _ = self.batch("2:b")
        self.assertEqual(self.launched, [])
        self.assertEqual(self.summary(out)["deferred"][0]["blockers"], [9])

    def test_body_blocked_by_line_is_a_dependency(self):
        body = "## 相關\n- Blocked by：#280（沙箱）、#236／#250\n- 關聯：#999\n"
        self.gh = FakeGh({2: issue(2, body=body), 280: issue(280, state="CLOSED"), 236: issue(236), 250: issue(250, state="CLOSED"),
                          999: issue(999)})
        _, out, _ = self.batch("2:b")
        self.assertEqual(self.launched, [])
        d = self.summary(out)["deferred"][0]
        self.assertEqual((d["reason"], d["blockers"]), ("blocked_by", [236]))

    def test_body_and_relation_are_unioned(self):
        self.gh = FakeGh({2: issue(2, body="Blocked by #7", blocked_by=[(9, "OPEN")]), 7: issue(7)})
        _, out, _ = self.batch("2:b")
        self.assertEqual(self.summary(out)["deferred"][0]["blockers"], [7, 9])

    def test_body_blockers_all_closed_does_not_defer(self):
        self.gh = FakeGh({2: issue(2, body="blocked by: #7, #8"), 7: issue(7, state="CLOSED"), 8: issue(8, state="CLOSED")})
        self.batch("2:b")
        self.assertEqual(self.launched, [2])

    def test_body_blocker_state_unreadable_defers(self):
        self.gh = FakeGh({2: issue(2, body="Blocked by：#77")})
        _, out, _ = self.batch("2:b")
        self.assertEqual(self.launched, [])
        self.assertEqual(self.summary(out)["deferred"][0]["reason"], "relations_unavailable")

    def test_body_cycle_is_detected(self):
        self.gh = FakeGh({1: issue(1, body="Blocked by：#2"), 2: issue(2, body="Blocked by：#1")})
        _, out, _ = self.batch("1:a,2:b")
        self.assertEqual(self.launched, [])
        self.assertEqual({x["reason"] for x in self.summary(out)["deferred"]}, {"cycle"})

    def test_cycle_is_never_dispatched_and_explained(self):
        self.gh = FakeGh({1: issue(1, blocked_by=[(2, "OPEN")]), 2: issue(2, blocked_by=[(1, "OPEN")]), 3: issue(3)})
        rc, out, _ = self.batch("1:a,2:b,3:c")
        self.assertEqual(rc, 0)
        self.assertEqual(self.launched, [3])
        d = {x["issue"]: x for x in self.summary(out)["deferred"]}
        self.assertEqual((d[1]["reason"], d[2]["reason"]), ("cycle", "cycle"))
        self.assertIn("循環", d[1]["hint"])

    def test_sibling_order_is_not_a_dependency(self):
        order = [(5, "OPEN"), (6, "OPEN")]
        self.gh = FakeGh({5: issue(5, parent=(4, order)), 6: issue(6, parent=(4, order))})
        _, out, _ = self.batch("5:a,6:b")
        self.assertEqual(sorted(self.launched), [5, 6])
        self.assertEqual(self.summary(out)["deferred"], [])

    def test_finished_predecessor_lets_sibling_start(self):
        order = [(5, "CLOSED"), (6, "OPEN")]
        self.gh = FakeGh({6: issue(6, parent=(4, order))})
        self.batch("6:b")
        self.assertEqual(self.launched, [6])

    def test_parent_waits_for_open_sub_issues(self):
        self.gh = FakeGh({4: issue(4, subs=[(5, "OPEN"), (6, "CLOSED")])})
        _, out, _ = self.batch("4:p")
        self.assertEqual(self.launched, [])
        self.assertEqual(self.summary(out)["deferred"][0]["blockers"], [5])


class OverlapAndCapacityTest(Env):
    def test_legacy_clean_close_frees_slot_and_file(self):
        self.CAP = 1
        self.gh = FakeGh({n: issue(n, body="use/a.py") for n in (7, 10)})
        rc, out, err = self.batch("7,10")
        self.assertEqual(rc, 0, out + err)
        with open(self.state, encoding="utf-8") as f:
            state = json.load(f)
        row = state["rows"]["7"]
        self.assertEqual(row["state"], "進行中")
        row["closed"] = {"at": 101, "items": ["tab t7"], "residual": []}
        with open(self.state, "w", encoding="utf-8") as f:
            json.dump(state, f)
        rc, out, err = self.call("expand", "--state", self.state, "--dry-run")
        self.assertEqual(rc, 0, out + err)
        plan = self.summary(out)
        self.assertEqual(plan["ready"], [10], plan)

    def test_legacy_close_with_residual_still_holds_slot_and_file(self):
        self.CAP = 2
        self.gh = FakeGh({n: issue(n, body=f"use/{name}.py")
                          for n, name in [(7, "a"), (8, "b"), (10, "a"), (11, "b"), (12, "c")]})
        rc, out, err = self.batch("7,8,10,11,12")
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(self.launched, [7, 8])
        with open(self.state, encoding="utf-8") as f:
            state = json.load(f)
        state["rows"]["7"]["closed"] = {"at": 101, "items": ["tab t7"], "residual": []}
        state["rows"]["8"]["closed"] = {"at": 101, "items": [], "residual": ["tab t8"]}
        with open(self.state, "w", encoding="utf-8") as f:
            json.dump(state, f)
        rc, out, err = self.call("expand", "--state", self.state, "--dry-run")
        self.assertEqual(rc, 0, out + err)
        plan = self.summary(out)
        deferred = {x["issue"]: (x["reason"], x["blockers"]) for x in plan["deferred"]}
        self.assertEqual(deferred[11], ("file_overlap", [8]))
        self.assertEqual((plan["ready"], deferred.get(12)), ([10], ("capacity", [])))

    def test_sweep_releases_only_clean_done_issue(self):
        from test_close_agents import StatefulHerdr, world

        self.gh = FakeGh({n: issue(n, body=f"use/{name}.py")
                          for n, name in [(7, "a"), (8, "b"), (9, "c"), (10, "a")]})
        rc, out, err = self.batch("7,8,9,10")
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(self.summary(out)["deferred"][0]["blockers"], [7])
        self.herdr = StatefulHerdr(*world(), never={"t8", "p8a"})
        self.abandoned(7, 8)
        rc, out, err = self.call("sweep", "--state", self.state, "--done", "7,8", "--close")
        self.assertEqual(rc, 0, out + err)
        with open(self.state, encoding="utf-8") as f:
            rows = json.load(f)["rows"]
        self.assertIn("tab t8", rows["8"]["closed"]["residual"])
        self.assertNotEqual(rows["8"]["state"], "完成")
        self.assertEqual(rows["9"]["state"], "進行中")
        self.assertNotIn("closed", rows["9"])
        self.assertEqual(rows["7"]["closed"]["residual"], [])
        rc, out, err = self.call("expand", "--state", self.state, "--dry-run")
        self.assertEqual(rc, 0, out + err)
        self.assertEqual((rows["7"]["state"], self.summary(out)["ready"]), ("完成", [10]))

    def test_redispatch_after_sweep_is_in_progress_and_blocks_again(self):
        from test_close_agents import StatefulHerdr, world

        self.gh = FakeGh({n: issue(n, body="use/a.py") for n in (7, 10)})
        rc, out, err = self.batch("7,10")
        self.assertEqual(rc, 0, out + err)
        self.herdr = StatefulHerdr(*world())
        self.abandoned(7)
        rc, out, err = self.call("sweep", "--state", self.state, "--done", "7", "--close")
        self.assertEqual(rc, 0, out + err)
        with open(self.state, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["rows"]["7"]["closed"]["residual"], [])
        rc, out, err = self.call("dispatch", "--config", self.cfg, "--issue", "7", "--slug", "again", "--ws", self.ws,
                                 "--cwd", self.tmp, "--state", self.state)
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(self.launched, [7, 7])
        with open(self.state, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["rows"]["7"]["state"], "進行中")
        rc, out, err = self.call("expand", "--state", self.state, "--dry-run")
        self.assertEqual(rc, 0, out + err)
        plan = self.summary(out)
        self.assertEqual(plan["ready"], [])
        self.assertEqual([(x["issue"], x["reason"], x["blockers"]) for x in plan["deferred"]],
                         [(10, "file_overlap", [7])])

    def test_sweep_releases_done_issue_whose_resources_are_already_gone(self):
        self.gh = FakeGh({n: issue(n, body=f"use/{name}.py") for n, name in [(7, "a"), (9, "c"), (10, "a")]})
        rc, out, err = self.batch("7,9,10")
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(self.summary(out)["deferred"][0]["blockers"], [7])
        self.abandoned(7)
        rc, out, err = self.call("sweep", "--state", self.state, "--done", "7", "--close")
        self.assertEqual(rc, 0, out + err)
        with open(self.state, encoding="utf-8") as f:
            rows = json.load(f)["rows"]
        self.assertEqual(rows["9"]["state"], "進行中")
        rc, out, err = self.call("expand", "--state", self.state, "--dry-run")
        self.assertEqual(rc, 0, out + err)
        self.assertEqual((rows["7"]["state"], self.summary(out)["ready"]), ("完成", [10]))

    def test_predicted_files_overlapping_in_progress_issue_defer(self):
        self.gh = FakeGh({1: issue(1, body="改 `use/coordinator.py`"), 2: issue(2, body="也改 herdr-tracks/use/coordinator.py"),
                          3: issue(3, body="改 use/lead.py")})
        self.batch("1:a")
        self.assertEqual(self.launched, [1])
        _, out, _ = self.batch("2:b,3:c")
        self.assertEqual(self.launched, [1, 3])
        d = {x["issue"]: x for x in self.summary(out)["deferred"]}
        self.assertEqual(d[2]["reason"], "file_overlap")
        self.assertEqual(d[2]["blockers"], [1])

    def test_overlap_within_the_same_batch_starts_only_the_first(self):
        self.gh = FakeGh({1: issue(1, body="use/a.py"), 2: issue(2, body="use/a.py")})
        self.batch("1:a,2:b")
        self.assertEqual(self.launched, [1])

    def test_unpredictable_files_are_not_conflicting(self):
        self.gh = FakeGh({1: issue(1, body="use/a.py"), 2: issue(2, body="沒有路徑")})
        self.batch("1:a,2:b")
        self.assertEqual(sorted(self.launched), [1, 2])

    def test_capacity_limits_and_counts_running_issues(self):
        self.CAP = 2
        self.gh = FakeGh({n: issue(n) for n in (1, 2, 3, 4)})
        self.batch("1:a")
        _, out, _ = self.batch("2:b,3:c,4:d")
        self.assertEqual(self.launched, [1, 2])
        d = {x["issue"]: x["reason"] for x in self.summary(out)["deferred"]}
        self.assertEqual(d, {3: "capacity", 4: "capacity"})

    def test_capacity_gets_running_issue_count(self):
        self.gh = FakeGh({1: issue(1), 2: issue(2)})
        self.batch("1:a")
        self.batch("2:b")
        self.assertEqual(self.cap_calls, [0, 1])

    def test_expand_later_picks_up_deferred_issue(self):
        self.gh = FakeGh({1: issue(1), 2: issue(2, blocked_by=[(1, "OPEN")])})
        self.batch("1:a,2:b")
        self.gh.issues[2] = issue(2, blocked_by=[(1, "CLOSED")])
        rc, out, err = self.call("expand", "--state", self.state)
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(self.launched, [1, 2])

    def test_expand_dry_run_reports_without_launching(self):
        self.CAP = 0
        self.gh = FakeGh({1: issue(1)})
        self.batch("1:a")
        self.CAP = 3
        rc, out, _ = self.call("expand", "--state", self.state, "--dry-run")
        self.assertEqual(rc, 0)
        self.assertEqual(self.launched, [])
        self.assertEqual(self.summary(out)["ready"], [1])

    def test_failed_launch_is_not_retried_by_expand(self):
        self.gh = FakeGh({1: issue(1)})
        self.fail_launch = {1}
        self.batch("1:a")
        self.fail_launch = set()
        _, out, _ = self.call("expand", "--state", self.state, "--dry-run")
        self.assertEqual(self.summary(out)["ready"], [])


def host(name, rp, local=False, reachable=True, **kw):
    return {"name": name, "local": local, "reachable": reachable, "reason": None if reachable else "timeout",
            "swap_total_mb": 0, "swap_free_mb": 0, "recommended_parallel": rp, **kw}


class CapacityAdapterTest(unittest.TestCase):
    def collect(self, *hosts):
        return lambda cfg: {"per_job": {"cores": 2, "mem_mb": 4096}, "hosts": list(hosts)}

    def test_only_dispatch_host_counts_and_running_is_not_subtracted(self):
        calls = []

        def admit(h, cfg, running=None):
            calls.append((h["name"], running))
            return (h["reachable"], "ok" if h["reachable"] else "unreachable:timeout")
        r = expand.capacity({}, running=1, collect=self.collect(host("local", 4, local=True), host("b", 3),
                                                                host("c", 9, reachable=False)), admit=admit)
        self.assertEqual((r["slots"], r["source"]), (4, "resources"))
        self.assertEqual(calls, [("local", 0), ("b", 0), ("c", 0)])
        self.assertEqual({h["name"]: (h["slots"], h["dispatch_host"]) for h in r["hosts"]},
                         {"local": (4, True), "b": (0, False), "c": (0, False)})

    def test_refused_host_contributes_nothing(self):
        r = expand.capacity({}, running=0, collect=self.collect(host("local", 4, local=True)),
                            admit=lambda h, cfg, running=None: (False, "overloaded:cpu_busy"))
        self.assertEqual(r["slots"], 0)
        self.assertEqual(r["hosts"][0]["reason"], "overloaded:cpu_busy")

    def test_remote_machine_is_the_only_counted_host_when_dispatching_there(self):
        r = expand.capacity({}, running=2, machine="m1", collect=self.collect(host("local", 4, local=True), host("m1", 5)),
                            admit=lambda h, cfg, running=None: (running == 0, "ok"))
        self.assertEqual(r["slots"], 5)
        self.assertEqual({h["name"]: h["slots"] for h in r["hosts"]}, {"local": 0, "m1": 5})

    def test_real_can_admit_is_used_as_overload_gate(self):
        ok = host("local", 4, local=True, cpu_busy_pct=10, mem_available_pct=60)
        hot = host("local", 4, local=True, cpu_busy_pct=99, mem_available_pct=60)
        self.assertEqual(expand.capacity({}, running=3, collect=self.collect(ok))["slots"], 4)
        r = expand.capacity({}, running=0, collect=self.collect(hot))
        self.assertEqual((r["slots"], r["hosts"][0]["reason"]), (0, "overloaded:cpu_busy"))

    def test_collect_failure_falls_back_to_estimate(self):
        def boom(cfg):
            raise RuntimeError("設定錯誤")
        gib = 1024 ** 3
        r = expand.capacity({}, running=1, collect=boom, cores=8, mem_total=16 * gib)
        self.assertEqual((r["slots"], r["source"]), (3, "estimate"))

    def test_import_failure_falls_back_to_estimate(self):
        gib = 1024 ** 3
        r = expand.capacity({}, running=0, mod=None, cores=8, mem_total=16 * gib)
        self.assertEqual((r["slots"], r["source"]), (4, "estimate"))
        self.assertEqual(expand.capacity({}, mod=None, cores=16, mem_total=6 * gib)["slots"], 1)
        self.assertEqual(expand.capacity({}, mod=None, cores=1, mem_total=1 * gib)["slots"], 1)
        self.assertEqual(expand.capacity({}, mod=None, cores=4, mem_total=None)["slots"], 2)


class NoDuplicateLaunchTest(Env):
    def test_closed_issue_is_skipped(self):
        self.gh = FakeGh({1: issue(1), 2: issue(2, blocked_by=[(1, "OPEN")])})
        self.batch("1:a,2:b")
        self.gh.issues[2] = issue(2, state="CLOSED")
        _, out, _ = self.call("expand", "--state", self.state)
        self.assertEqual(self.launched, [1])
        self.assertEqual([x["issue"] for x in self.summary(out)["skipped"]], [2])
        self.assertEqual(self.summary(out)["skipped"][0]["reason"], "closed")

    def test_requeue_does_not_relaunch_running_issue(self):
        self.gh = FakeGh({1: issue(1), 2: issue(2, blocked_by=[(9, "OPEN")])})
        self.batch("1:a,2:b")
        self.gh.issues[2] = issue(2)
        _, out, _ = self.batch("1:a,2:b")
        self.assertEqual(self.launched, [1, 2])
        self.assertEqual({x["issue"]: x["reason"] for x in self.summary(out)["skipped"]}, {1: "in_progress"})

    def test_kept_team_is_not_stacked_but_failed_launch_can_retry(self):
        self.gh = FakeGh({1: issue(1), 2: issue(2)})
        self.fail_launch = {2}
        self.batch("1:a,2:b")
        t = coordinator.StatusTable.load(self.state)
        t.on_forge(1, {"kind": "needs-decision", "handoff_url": "https://example.test/c/1"}, 100)
        t.save(self.state)
        self.fail_launch = set()
        _, out, _ = self.batch("1:a,2:b")
        self.assertEqual(self.launched, [1, 2])
        self.assertEqual({x["issue"]: x["reason"] for x in self.summary(out)["skipped"]}, {1: "kept"})

    def test_issues_rejects_single_issue_only_flags(self):
        for flag in (["--no-behavior"], ["--skip-issue-lint", "r"]):
            with self.assertRaises(SystemExit):
                self.batch("1:a", *flag)

    def test_capacity_counts_totals_minus_running(self):
        gib = 1024 ** 3
        self.assertEqual(expand.capacity({}, running=2, mod=None, cores=8, mem_total=16 * gib)["slots"], 2)


class DocsTest(unittest.TestCase):
    REF = os.path.join(os.path.dirname(__file__), "..", "..", "skills", "tdd-workflow")

    def read(self, *p):
        with open(os.path.join(self.REF, *p), encoding="utf-8") as f:
            return f.read()

    def test_principle_and_commands_documented(self):
        skill, coord, lead = self.read("SKILL.md"), self.read("references", "coordinator.md"), self.read("references", "lead.md")
        for text in (skill, coord):
            self.assertIn("以 token 換時間", text)
        for needle in ("--issues", "expand", "Blocked by", "recommended_parallel", "coordinator_stop.py", "--warn-panes"):
            self.assertIn(needle, coord)
        self.assertIn("同時派出", lead)

    def test_no_wait_to_save_usage_instruction(self):
        for p in (("SKILL.md",), ("references", "coordinator.md"), ("references", "lead.md")):
            text = self.read(*p)
            for bad in ("為省用量", "節省 token", "一次一個 issue"):
                self.assertNotIn(bad, text, p)

    def test_docs_follow_owner_dependency_rules(self):
        coord, hooks = self.read("references", "coordinator.md"), self.read("references", "hooks.md")
        self.assertNotIn("sub_issue_order", coord)
        self.assertNotIn("字樣不算相依", coord)
        self.assertIn("同一 parent 下的順序不算相依", coord)
        self.assertIn("stop_hook_active` 為 true | 放行", hooks)

    def test_capacity_rules_documented(self):
        coord = self.read("references", "coordinator.md")
        self.assertIn("只算派工所在的主機", coord)
        self.assertIn("不再減去進行中", coord)

    def test_no_body_rule_names_the_expand_exception(self):
        coord = self.read("references", "coordinator.md")
        rule = coord.split("## 禁止", 1)[1].split("##", 1)[0]
        self.assertIn("expand", rule)


if __name__ == "__main__":
    unittest.main()
