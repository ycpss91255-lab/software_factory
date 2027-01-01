import fcntl
import io
import json
from pathlib import Path
import os
import unittest
from contextlib import redirect_stderr, redirect_stdout

import _paths  # noqa: F401
import coordinator
import forge_state
import handoff
import session_message
import team_layout
from init_helpers import state_file
from test_close_agents import StatefulHerdr, world
from test_ws_code_names import configure_code
from test_coordinator_stuck import APPROVAL, WORK, FakeGit, FakeHerdr, running


class WatchTest(unittest.TestCase):
    def setUp(self):
        self.ws = _paths.tmpdir()
        self.state = state_file(self.ws)
        running().save(self.state)
        self.herdr = FakeHerdr({"i7-claude-lead": WORK, "i7-codex-builder": WORK})
        self.report = None

    def writer(self, suffix, screen):
        configure_code(self.ws, "sf")
        name = "sf-i7-test-writer" + suffix
        self.herdr = FakeHerdr({"sf-i7-lead": WORK, name: screen})
        table = team_layout.new_table(7, "t7", None, None, False, 0.5)
        table["slots"].update({"lead": "p-sf-i7-lead", "tester#2": "p-" + name})
        team_layout.save_table(os.path.join(self.ws, ".box"), 7, table)

    def poll(self, now, *extra, forge=None):
        argv = ["watch", "--all", "--stuck", "--once", "--state", self.state, "--ws", self.ws]
        argv.extend(extra)
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            try:
                rc = coordinator.main(argv, run=self.herdr, now=now, git=FakeGit(),
                                      forge=forge or (lambda n: self.report))
            except SystemExit as exc:
                rc = exc.code
        self.assertEqual(rc, 0, err.getvalue())
        return out.getvalue().strip()

    def lead_samples(self, status, *times, forge=None):
        self.herdr.statuses["i7-claude-lead"] = status
        return [line for now in times for line in self.poll(now, forge=forge).splitlines()]

    def test_continuous_blocked_notifies_once_beyond_300_seconds(self):
        notices = self.lead_samples("blocked", 100, 110, 120, 130, 450, 780)
        self.assertEqual(len(notices), 1, notices)
        self.assertIn("#7 被擋", notices[0])

    def test_single_blocked_sample_is_silent(self):
        self.assertEqual(self.lead_samples("working", 100), [])
        notices = self.lead_samples("blocked", 110)
        notices.extend(self.lead_samples("working", 120, 130, 140))
        self.assertEqual(notices, [])

    def test_lead_gone_after_single_blocked_sample_only_alerts_abnormal_once(self):
        self.assertEqual(self.lead_samples("working", 100), [])
        self.assertEqual(self.lead_samples("blocked", 110), [])
        del self.herdr.screens["i7-claude-lead"]
        notices = "\n".join(self.poll(now) for now in (120, 130))
        self.assertNotIn("#7 被擋", notices)
        self.assertEqual(notices.count("#7 疑似異常"), 1, notices)

    def test_blocked_issue_without_any_lead_is_reported_once(self):
        table = running()
        table.blocked(7, 0)
        table.save(self.state)
        self.herdr = FakeHerdr({})
        notices = [line for now in (100, 110, 450) for line in self.poll(now).splitlines()]
        self.assertEqual(notices, ["#7 被擋"])

    def test_alternating_samples_never_confirm_blocked_or_recovery(self):
        def alternate(start):
            notices = []
            for now in range(start, start + 120, 20):
                notices.extend(self.lead_samples("working", now))
                notices.extend(self.lead_samples("blocked", now + 10))
            return notices

        self.assertEqual(alternate(100), [])
        self.assertEqual(self.lead_samples("working", 220, 230, 240, 250), [])
        confirmed = self.lead_samples("blocked", 260, 270, 280, 290)
        self.assertEqual(len(confirmed), 1, confirmed)
        self.assertIn("#7 被擋", confirmed[0])
        self.assertEqual(alternate(300), [])

    def test_only_sustained_recovery_rearms_blocked_alert(self):
        first = self.lead_samples("blocked", 100, 110, 120, 130)
        self.assertEqual(len(first), 1)
        self.assertIn("#7 被擋", first[0])
        self.assertEqual(self.lead_samples("working", 140), [])
        self.assertEqual(self.lead_samples("blocked", 150, 160, 170, 180), [])
        self.assertEqual(self.lead_samples("working", 190, 200, 210, 220), [])
        again = self.lead_samples("blocked", 230, 240, 250, 260)
        self.assertEqual(len(again), 1)
        self.assertIn("#7 被擋", again[0])

    def test_blocked_after_decision_describes_screen_without_old_report(self):
        import decisions

        base = "https://example.invalid/o/r/issues/7#issuecomment-"
        snapshot = {"state": "OPEN", "labels": [{"name": "needs-coordinator"}], "comments": []}
        forge = forge_state.GitHubForge("o/r", lambda *args: json.dumps(snapshot), ["lead"])

        def post(number, body):
            url = base + str(number)
            snapshot["comments"].append({"author": {"login": "lead"}, "url": url, "body": body})
            return url

        block = {"phase": "report", "role": "supervisor", "issue": 7, "pr": None,
                 "head_sha": "", "status": "blocked", "decisions": [], "task_hash": "h70",
                 "blockers": ["等待決定"], "next": "等待決定"}
        old = post(70, handoff.render("等待決定", block))
        self.assertEqual(self.poll(100, forge=forge), f"#7 需 coordinator 決定 {old}")
        post(71, decisions.decision_comment("coordinator", "approve", old, "繼續執行", "2027-01-01"))
        snapshot["labels"].clear()
        notices = self.lead_samples("blocked", 110, 120, 130, 140, forge=forge)
        self.assertEqual(len(notices), 1)
        self.assertNotIn(old, notices[0])
        self.assertIn("#7 被擋", notices[0])
        self.assertRegex(notices[0], r"畫面.*(停|卡)")
        snapshot["labels"].append({"name": "needs-coordinator"})
        new = post(72, handoff.render("再次等待決定", dict(block, task_hash="h72")))
        self.assertEqual(self.poll(150, forge=forge), f"#7 需 coordinator 決定 {new}")
        self.assertEqual(self.poll(460, forge=forge), "")

    def test_prompt_requires_blocked_when_status_available(self):
        for status in ("blocked", None, "working"):
            with self.subTest(status=status):
                running().save(self.state)
                name = "i7-codex-builder" if status == "blocked" else "i7-claude-lead"
                self.herdr = FakeHerdr({"i7-claude-lead": WORK, "i7-codex-builder": WORK})
                self.herdr.screens[name] = APPROVAL
                self.herdr.statuses[name] = status
                self.assertEqual(self.poll(100), "")
                self.assertEqual(self.poll(219), "")
                out = self.poll(221)
                if status == "working":
                    self.assertNotIn("核准提示", out)
                else:
                    self.assertIn("#7 疑似卡住（核准提示）", out)

    def test_blocked_without_prompt_screen_does_not_report_approval(self):
        self.herdr.statuses["i7-codex-builder"] = "blocked"
        self.assertEqual(self.poll(100), "")
        self.assertEqual(self.poll(219), "")
        self.assertNotIn("核准提示", self.poll(221))

    def test_prompt_screen_still_reports_approval_for_idle_done_or_unknown(self):
        for status in ("idle", "done", "unknown"):
            with self.subTest(status=status):
                running().save(self.state)
                self.herdr = FakeHerdr({"i7-claude-lead": APPROVAL, "i7-codex-builder": WORK})
                self.herdr.statuses["i7-claude-lead"] = status
                self.assertEqual(self.poll(100), "")
                self.assertEqual(self.poll(219), "")
                self.assertIn("#7 疑似卡住（核准提示）", self.poll(221))

    def test_quoted_prompt_keeps_role_stall_limit(self):
        self.herdr.screens["i7-claude-lead"] = APPROVAL
        self.herdr.statuses["i7-claude-lead"] = "working"
        self.assertEqual(self.poll(100), "")
        out = self.poll(3700)
        self.assertIn("#7 疑似卡住", out)
        self.assertNotIn("核准提示", out)

    def test_quoted_prompt_lead_still_counts_toward_team_stall(self):
        self.herdr.screens["i7-claude-lead"] = APPROVAL
        self.herdr.statuses["i7-claude-lead"] = "working"
        self.assertEqual(self.poll(100), "")
        self.assertEqual(self.poll(2300), "")
        out = self.poll(2600)
        self.assertIn("#7 疑似卡住", out)
        self.assertNotIn("核准提示", out)

    def test_done_with_handoff_once_across_watch_restarts(self):
        url = "https://example.invalid/o/r/issues/7#issuecomment-10"
        self.assertEqual(self.poll(100), "")
        self.report = {"kind": "done", "handoff_url": url}
        notices = [line for line in self.poll(101).splitlines() if line.startswith("#7 完成")]
        self.assertEqual(len(notices), 1)
        self.assertTrue(notices[0].startswith(f"#7 完成 {url}"))
        self.assertEqual(self.poll(102), "")
        self.assertEqual(self.poll(401), "")

    def test_done_closes_once_and_keeps_human_issues(self):
        for kind in ("needs-decision", "ready-for-human", "needs-coordinator", "needs-info"):
            with self.subTest(kind=kind):
                table = running()
                table.dispatched(8, 0)
                table.save(self.state)
                agents, tabs = world()
                agents[0]["tab_id"] = "t9"
                self.herdr = StatefulHerdr(agents, tabs)
                reports = {7: {"kind": "done"}, 8: {"kind": kind}}
                output = self.poll(100, forge=reports.get)
                expected = [["pane", "close", "p7a"], ["tab", "close", "t7"]]
                self.assertCountEqual(self.herdr.closes(), expected)
                self.assertRegex(output, r"(?m)^#7 完成.*已關閉")
                self.herdr.agents.append(agents[0])
                self.herdr.tabs.append(tabs[0])
                self.assertEqual(self.poll(101, forge=reports.get), "")
                self.assertCountEqual(self.herdr.closes(), expected)

    def test_dispatch_during_tab_close_stays_watched(self):
        herdr = StatefulHerdr(*world())
        close = ["tab", "close", "t7"]

        def dispatch_on_close(argv):
            result = herdr(argv)
            if herdr.calls[-1] == close:
                table = coordinator.StatusTable.load(self.state)
                table.dispatched(9, 100)
                table.save(self.state)
            return result

        self.herdr = dispatch_on_close
        reports = {7: {"kind": "done"}}
        first = self.poll(100, forge=reports.get)
        self.assertRegex(first, r"(?m)^#7 完成.*已關閉")
        self.assertEqual(herdr.closes(), [close])
        herdr.tabs.append({"tab_id": "t7", "label": "i7"})
        reports[9] = {"kind": "needs-coordinator"}
        second = self.poll(101, forge=reports.get)
        self.assertEqual(herdr.closes(), [close])
        self.assertIn("#9 需 coordinator 決定", second)
        self.assertNotIn("目前沒有進行中的派工", first)

    def test_redispatch_during_tab_close_is_kept_open_and_watched(self):
        for done in ((7,), (7, 8)):
            with self.subTest(done=done):
                table = running()
                for n in done:
                    table.dispatched(n, 0)
                    table.on_forge(n, {"kind": "done"}, 1)
                table.save(self.state)
                herdr = StatefulHerdr(*world())
                redispatched = []

                def redispatch_on_close(argv):
                    result = herdr(argv)
                    if herdr.calls[-1][:2] == ["tab", "close"] and not redispatched:
                        others = [n for n in done if f"t{n}" != herdr.calls[-1][2]]
                        redispatched.extend(others or done)
                        table = coordinator.StatusTable.load(self.state)
                        table.dispatched(redispatched[0], 100)
                        table.save(self.state)
                    return result

                self.herdr = redispatch_on_close
                self.poll(100, forge=lambda n: None)
                self.assertEqual(len(redispatched), 1)
                closed = herdr.closes()
                self.assertEqual(len(closed), 1, closed)
                second = self.poll(101, forge=lambda n: {"kind": "needs-coordinator"})
                self.assertIn(f"#{redispatched[0]} 需 coordinator 決定", second)
                self.assertEqual(herdr.closes(), closed)

    def test_done_retries_residual_on_next_watch(self):
        self.herdr = StatefulHerdr(*world(), never={"t7"})
        self.report = {"kind": "done"}
        first = self.poll(100)
        attempts = self.herdr.closes()
        self.herdr.never.clear()
        self.herdr.calls.clear()
        self.report = None
        self.poll(101)
        self.assertEqual(self.herdr.closes(), [["tab", "close", "t7"]])
        self.assertIn(["tab", "close", "t7"], attempts)
        self.assertRegex(first, r"(?m)^#7 完成.*殘留.*(?:t7|i7|[1-9]\d*\s*項)")
        self.herdr.tabs.append({"tab_id": "t7", "label": "i7"})
        self.poll(102)
        self.assertEqual(self.herdr.closes(), [["tab", "close", "t7"]])

    def test_already_done_unclosed_issue_closes_on_next_watch(self):
        table = running()
        table.on_forge(7, {"kind": "done"}, 1)
        table.pop_notification()
        table.save(self.state)
        self.herdr = StatefulHerdr(*world())
        self.poll(100)
        self.assertEqual(self.herdr.closes(), [["tab", "close", "t7"]])
        self.poll(101)
        self.assertEqual(self.herdr.closes(), [["tab", "close", "t7"]])

    def test_idle_notice_once_when_last_dispatch_finishes(self):
        table = running()
        table.dispatched(8, 0)
        table.save(self.state)
        self.herdr.screens["i8-claude-lead"] = WORK
        reports = {7: {"kind": "done"}}
        notice = "目前沒有進行中的派工"
        self.assertNotIn(notice, self.poll(100, forge=reports.get))
        reports[8] = {"kind": "done"}
        self.assertEqual(self.poll(101, forge=reports.get).splitlines().count(notice), 1)
        self.assertEqual(self.poll(102, forge=reports.get), "")

    def test_writer_approval_after_two_minutes(self):
        self.writer("", APPROVAL)
        self.assertEqual(self.poll(100), "")
        self.assertEqual(self.poll(219), "")
        self.herdr.screens["sf-i7-lead"] += "step two\n"
        self.assertIn("#7 疑似卡住（核准提示）", self.poll(221))

    def test_later_round_writer_approval_after_two_minutes(self):
        for suffix in ("-r2", "-r3"):
            with self.subTest(suffix=suffix):
                running().save(self.state)
                self.writer(suffix, APPROVAL)
                self.assertEqual(self.poll(100), "")
                self.assertEqual(self.poll(219), "")
                self.herdr.screens["sf-i7-lead"] += "step two\n"
                self.assertIn("#7 疑似卡住（核准提示）", self.poll(221))

    def test_writer_tester_override(self):
        args = ("--stuck-after", "lead=60", "--stuck-after", "tester=420")
        for suffix in ("", "-r2", "-r3"):
            with self.subTest(suffix=suffix):
                running().save(self.state)
                self.writer(suffix, WORK)
                self.assertEqual(self.poll(100, *args), "")
                self.assertEqual(self.poll(519, *args), "")
                self.assertIn("#7 疑似卡住", self.poll(521, *args))

    def test_approval_despite_lead_progress(self):
        self.herdr.screens["i7-codex-builder"] = APPROVAL
        self.poll(100)
        self.herdr.screens["i7-claude-lead"] += "step two\n"
        self.assertIn("#7 疑似卡住（核准提示）", self.poll(3700))

    def test_quiet_until_team_stalls_then_repeat_while_unresolved(self):
        self.assertEqual(self.poll(100), "")
        self.assertEqual(self.poll(101), "")
        self.assertIn("#7 疑似卡住", self.poll(3700))
        self.assertEqual(self.poll(3701), "")
        self.assertIn("#7 疑似卡住", self.poll(7300))
        self.herdr.screens["i7-codex-builder"] += "tests passed\n"
        self.assertEqual(self.poll(7301), "")

    def test_lead_escalation_includes_handoff_link(self):
        url = "https://example.invalid/o/r/issues/7#issuecomment-9"
        self.assertEqual(self.poll(100), "")
        self.report = {"kind": "needs-coordinator", "handoff_url": url}
        alert = self.poll(101)
        self.assertIn("#7 需 coordinator 決定", alert)
        self.assertIn(url, alert)
        self.assertEqual(self.poll(102), "")
        self.assertEqual(self.poll(3701), "")
        newer = "https://example.invalid/o/r/issues/7#issuecomment-11"
        self.report = {"kind": "needs-coordinator", "handoff_url": newer}
        self.assertEqual(self.poll(3702), f"#7 需 coordinator 決定 {newer}")
        self.assertEqual(self.poll(3703), "")

    def quota_wait(self, until):
        path = Path(self.ws, ".box", "lead-7.state.json")
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps({"quota_until": until}))

    def test_lead_waiting_for_quota_does_not_stall(self):
        self.quota_wait(5000)
        self.assertEqual(self.poll(100), "")
        self.assertEqual(self.poll(3700), "")
        state = json.loads(Path(self.state).read_text())
        self.assertEqual(state["rows"]["7"]["state"], "等待額度")

    def test_stale_quota_deadline_starts_idle_clock_at_expiry(self):
        del self.herdr.screens["i7-codex-builder"]
        self.quota_wait(300)
        args = ("--stuck-after", "lead=60")
        self.assertEqual(self.poll(100, *args), "")
        self.assertEqual(self.poll(335, *args), "")
        self.assertIn("#7 疑似卡住", self.poll(361, *args))

    def test_builder_approval_during_lead_quota_wait(self):
        self.quota_wait(5000)
        self.herdr.screens["i7-claude-lead"] += "lead 等待 GitHub 額度恢復，預計重試時間 5000\n"
        self.herdr.screens["i7-codex-builder"] = APPROVAL
        self.assertEqual(self.poll(100), "")
        self.assertEqual(self.poll(219), "")
        self.assertIn("#7 疑似卡住（核准提示）", self.poll(221))

    def test_quota_text_on_screen_without_deadline_still_stalls(self):
        self.herdr.screens["i7-claude-lead"] += "lead 等待 GitHub 額度恢復，預計重試時間 5000\n"
        self.assertEqual(self.poll(100), "")
        self.assertIn("#7 疑似卡住", self.poll(3700))

    def test_switch_watch_modes_reports_each_link_once(self):
        base = "https://example.invalid/o/r/issues/7#issuecomment-"

        def single(now):
            out = io.StringIO()
            with redirect_stdout(out):
                rc = coordinator.main(["watch", "--issue", "7", "--state", self.state, "--ws", self.ws],
                                      run=self.herdr, now=now, git=FakeGit(), forge=lambda n: self.report)
            self.assertEqual(rc, 0, out.getvalue())
            return "\n".join(line for line in out.getvalue().splitlines() if line.startswith("#"))

        for first, second in ((self.poll, single), (single, self.poll)):
            with self.subTest(first=first.__name__):
                running().save(self.state)
                self.report = {"kind": "needs-coordinator", "handoff_url": base + "13"}
                self.assertEqual(first(100), f"#7 需 coordinator 決定 {base}13")
                self.report["handoff_url"] = base + "14"
                self.assertEqual(second(101), f"#7 需 coordinator 決定 {base}14")
                self.assertEqual(first(102), "")
                self.assertEqual(second(103), "")

    def test_single_issue_watch_reports_each_new_escalation_once(self):
        def watch(now, url):
            out = io.StringIO()
            with redirect_stdout(out):
                rc = coordinator.main(["watch", "--issue", "7", "--state", self.state, "--ws", self.ws],
                                      run=self.herdr, now=now, git=FakeGit(),
                                      forge=lambda n: {"kind": "needs-coordinator", "handoff_url": url})
            self.assertEqual(rc, 0, out.getvalue())
            return [line for line in out.getvalue().splitlines() if line.startswith("#")]

        base = "https://example.invalid/o/r/issues/7#issuecomment-"
        self.assertEqual(watch(100, base + "13"), [f"#7 需 coordinator 決定 {base}13"])
        self.assertEqual(watch(101, base + "13"), [])
        self.assertEqual(watch(102, base + "14"), [f"#7 需 coordinator 決定 {base}14"])
        self.assertEqual(watch(103, base + "14"), [])

    def test_new_lead_session_message_reported_once(self):
        snapshot = {"state": "OPEN", "labels": [], "comments": []}
        forge = forge_state.GitHubForge("o/r", lambda *args: json.dumps(snapshot), ["lead"])
        url = "https://example.invalid/o/r/issues/7#issuecomment-51"

        class LeadIO:
            def issue_url(self, issue):
                return f"https://example.invalid/o/r/issues/{issue}"

            def comment(self, issue, body):
                snapshot["comments"].append({"author": {"login": "lead"}, "url": url, "body": body})
                return url

            def add_label(self, issue, kind):
                snapshot["labels"].append({"name": kind})

        self.assertEqual(self.poll(100, forge=forge), "")
        session_message.compose("needs-coordinator", 7, "sf-coordinator", "sf-coordinator",
                                LeadIO(), text="請確認是否解除暫停")
        self.assertEqual(self.poll(101, forge=forge), f"#7 需 coordinator 決定 {url}")
        self.assertEqual(self.poll(102, forge=forge), "")

    def test_old_label_does_not_turn_review_into_escalation(self):
        snapshot = {"state": "OPEN", "labels": [{"name": "needs-coordinator"}], "comments": []}
        forge = forge_state.GitHubForge("o/r", lambda *args: json.dumps(snapshot), ["lead"])

        def post(number, phase, status):
            url = f"https://example.invalid/o/r/issues/7#issuecomment-{number}"
            block = {"phase": phase, "role": "supervisor", "issue": 7, "pr": 8,
                     "head_sha": "abcdef1", "status": status, "decisions": [],
                     "blockers": ["等待決定"] if status == "blocked" else [],
                     "next": "等待決定" if status == "blocked" else "開始審查", "task_hash": str(number)}
            snapshot["comments"].append({"author": {"login": "lead"}, "url": url,
                                         "body": handoff.render(block["next"], block)})
            return url

        first = post(10, "report", "blocked")
        self.assertIn(first, self.poll(100, forge=forge))
        post(11, "review", "ok")
        self.assertEqual(self.poll(101, forge=forge), "")
        newer = post(12, "report", "blocked")
        self.assertIn(newer, self.poll(102, forge=forge))

    def test_issue_pause_preserves_new_report_until_resume(self):
        queue = Path(self.state).with_name("state.queue.json")
        issue = {"status": "running", "slug": "demo"}

        def save():
            with open(queue, "w", encoding="utf-8") as stream:
                json.dump({"issues": {"7": issue}, "options": {}}, stream)

        issue["pause"] = {"reason": "先核對用量", "basis": "#863"}
        save()
        url = "https://example.invalid/o/r/issues/7#issuecomment-20"
        self.report = {"kind": "needs-coordinator", "handoff_url": url}
        self.assertEqual(self.poll(100), "")
        del issue["pause"]
        save()
        self.assertIn(url, self.poll(101))
        self.assertEqual(self.poll(102), "")

    def save_pause(self, pause):
        issue = {"status": "running", "slug": "demo"}
        if pause:
            issue["pause"] = pause
        with open(Path(self.state).with_name("state.queue.json"), "w", encoding="utf-8") as stream:
            json.dump({"issues": {"7": issue}, "options": {}}, stream)

    def pause_running_team(self):
        box = Path(self.ws) / ".box"
        box.mkdir(exist_ok=True)
        lock = (box / "lead-7.lock").open("w")
        self.addCleanup(lock.close)
        fcntl.flock(lock, fcntl.LOCK_EX)
        self.save_pause({"reason": "資源不足"})

    def test_pending_pause_reports_completion(self):
        self.pause_running_team()
        self.report = {"kind": "done", "handoff_url": "https://example.invalid/issues/7#issuecomment-3"}
        self.assertIn("#7 完成", self.poll(100))

    def test_pending_pause_reports_escalation(self):
        self.pause_running_team()
        url = "https://example.invalid/issues/7#issuecomment-4"
        self.report = {"kind": "needs-coordinator", "handoff_url": url}
        self.assertIn(url, self.poll(100))

    def test_pending_pause_reports_stall(self):
        self.pause_running_team()
        self.assertEqual(self.poll(100), "")
        self.assertIn("#7 疑似卡住", self.poll(3700))

    def test_single_issue_watch_reports_escalation_during_pending_pause(self):
        self.pause_running_team()
        url = "https://example.invalid/issues/7#issuecomment-5"
        out = io.StringIO()
        with redirect_stdout(out):
            rc = coordinator.main(["watch", "--issue", "7", "--state", self.state, "--ws", self.ws],
                                  run=self.herdr, now=100, git=FakeGit(),
                                  forge=lambda n: {"kind": "needs-coordinator", "handoff_url": url})
        self.assertEqual(rc, 0, out.getvalue())
        self.assertIn(url, out.getvalue())

    def test_only_reasoned_pause_silences_stall_until_resume(self):
        self.save_pause({"reason": "  ", "basis": "#863"})
        self.assertEqual(self.poll(100), "")
        self.assertIn("#7 疑似卡住", self.poll(3700))
        self.save_pause({"reason": "先核對用量", "basis": "#863"})
        self.assertEqual(self.poll(7300), "")
        self.assertEqual(self.poll(10900), "")
        self.save_pause(None)
        resumed = self.poll(10901) + self.poll(14501)
        self.assertIn("#7 疑似卡住", resumed)

    def test_issue_pause_keeps_other_issue_reports(self):
        table = running()
        table.dispatched(8, 0)
        table.save(self.state)
        self.herdr.screens["i8-claude-lead"] = WORK
        self.save_pause({"reason": "先核對用量", "basis": "#863"})
        base = "https://example.invalid/o/r/issues/"
        reports = {n: {"kind": "needs-coordinator", "handoff_url": f"{base}{n}#issuecomment-30"} for n in (7, 8)}
        self.assertEqual(self.poll(100, forge=reports.get),
                         "#8 需 coordinator 決定 https://example.invalid/o/r/issues/8#issuecomment-30")

    def test_stale_label_is_silent_on_first_sight(self):
        base = "https://example.invalid/o/r/issues/7#issuecomment-"
        for label, state in (("needs-coordinator", "需 coordinator 決定"), ("needs-decision", "需要決定"),
                             ("ready-for-human", "需要人處理")):
            with self.subTest(label=label):
                running().save(self.state)
                comments = []
                snapshot = {"state": "OPEN", "labels": [{"name": label}], "comments": comments}
                forge = forge_state.GitHubForge("o/r", lambda *args: json.dumps(snapshot), ["lead"])

                def post(number, phase, status, pr, following):
                    block = {"phase": phase, "role": "supervisor", "issue": 7, "pr": pr, "head_sha": "",
                             "status": status, "decisions": [], "next": following, "task_hash": f"h{number}",
                             "blockers": [following] if status == "blocked" else []}
                    comments.append({"author": {"login": "lead"}, "url": f"{base}{number}",
                                     "body": handoff.render(following, block)})

                post(40, "report", "blocked", None, "等待決定")
                post(41, "review", "ok", 8, "開始審查")
                self.assertEqual(self.poll(100, forge=forge), "")
                post(42, "report", "blocked", None, "等待決定")
                self.assertEqual(self.poll(101, forge=forge), f"#7 {state} {base}42")

    def test_human_escalations_are_reported_once(self):
        url = "https://example.invalid/o/r/issues/7#issuecomment-50"
        for kind, state in (("needs-decision", "需要決定"), ("needs-info", "需要決定"),
                            ("ready-for-human", "需要人處理")):
            with self.subTest(kind=kind):
                running().save(self.state)
                self.report = {"kind": kind, "handoff_url": url}
                self.assertEqual(self.poll(100), f"#7 {state} {url}")
                self.assertEqual(self.poll(5000), "")

    def lead_thread(self, *labels):
        snapshot = {"state": "OPEN", "labels": [{"name": x} for x in labels], "comments": []}
        base = "https://example.invalid/o/r/issues/7#issuecomment-"

        def add(number, body):
            snapshot["comments"].append({"author": {"login": "lead"}, "url": f"{base}{number}", "body": body})
            return f"{base}{number}"

        def handoff_comment(number, phase, status):
            blocked = status == "blocked"
            block = {"phase": phase, "role": "supervisor", "issue": 7, "pr": None if blocked else 8,
                     "head_sha": "", "status": status, "decisions": [], "task_hash": f"h{number}",
                     "blockers": ["等待決定"] if blocked else [], "next": "等待決定" if blocked else "開始審查"}
            return add(number, handoff.render(block["next"], block))

        def message(number, kind, to, text):
            class LeadIO:
                def issue_url(self, issue):
                    return f"https://example.invalid/o/r/issues/{issue}"

                def comment(self, issue, body):
                    return add(number, body)

                def add_label(self, issue, label):
                    if {"name": label} not in snapshot["labels"]:
                        snapshot["labels"].append({"name": label})

            session_message.compose(kind, 7, to, "sf-coordinator", LeadIO(), text=text)
            return f"{base}{number}"

        forge = forge_state.GitHubForge("o/r", lambda *args: json.dumps(snapshot), ["lead"])
        return forge, handoff_comment, message

    def test_dispatcher_relays_one_complete_question_to_main(self):
        from unittest.mock import patch

        config = Path(self.ws, "sf.toml")
        config.write_text('[coordinator]\nname="sf-coordinator"\n', encoding="utf-8")
        forge, _, message = self.lead_thread()
        url = message(90, "needs-decision", "sf-coordinator", "問題：保留舊格式嗎？選項：保留兩版、只留新版")
        with patch.dict(os.environ, HERDR_TRACKS_AGENT="1", HERDR_TRACKS_ROLE="dispatcher"):
            first = self.poll(100, "--config", str(config), forge=forge)
            self.assertEqual(self.poll(101, "--config", str(config), forge=forge), "")
        for part in ("sf-coordinator", "保留舊格式嗎", "保留兩版", "只留新版", url):
            self.assertEqual(first.count(part), 1, first)

    def test_dispatcher_receives_lead_split_request_without_main(self):
        from unittest.mock import patch

        forge, _, message = self.lead_thread()
        url = message(91, "needs-coordinator", "sf-coordinator", "[split_issue] 匯入與匯出需拆分")
        with patch.dict(os.environ, HERDR_TRACKS_AGENT="1", HERDR_TRACKS_ROLE="dispatcher"):
            task = self.poll(100, forge=forge)
            self.assertEqual(self.poll(101, forge=forge), "")
        self.assertIn(url, task)
        self.assertIn("[split_issue]", task)
        self.assertIn("匯入與匯出需拆分", task)
        self.assertNotIn("sf-coordinator", task)

    def lead_request(self, number, result):
        import lead
        from test_lead import FakeIO

        url = f"https://example.invalid/o/r/issues/7#issuecomment-{number}"
        io_ = FakeIO([result])
        lead.run_issue(7, io_)
        snapshot = {"state": "OPEN", "labels": [{"name": x[1]} for x in io_.log if x[0] == "label"],
                    "comments": [{"author": {"login": "lead"}, "url": url, "body": x} for x in io_.comments]}
        return forge_state.GitHubForge("o/r", lambda *args: json.dumps(snapshot), ["lead"]), url

    def test_dispatcher_relays_lead_decision_request_to_main(self):
        from unittest.mock import patch

        config = Path(self.ws, "sf.toml")
        config.write_text('[coordinator]\nname="sf-coordinator"\n', encoding="utf-8")
        forge, url = self.lead_request(92, {"decision": {
            "kind": "scope_change", "question": "要一併支援舊格式嗎？", "recommendation": "先不支援",
            "options": [{"name": "支援兩版", "impact": "多一組測試"}, {"name": "只留新版", "impact": "舊檔無法讀取"}]}})
        with patch.dict(os.environ, HERDR_TRACKS_AGENT="1", HERDR_TRACKS_ROLE="dispatcher"):
            first = self.poll(100, "--config", str(config), forge=forge)
            self.assertEqual(self.poll(101, "--config", str(config), forge=forge), "")
        for part in ("sf-coordinator", "要一併支援舊格式嗎", "支援兩版", "只留新版", url):
            self.assertEqual(first.count(part), 1, first)

    def test_same_escalation_after_retry_without_decision(self):
        forge, handoff_comment, message = self.lead_thread()
        for number in (80, 82):
            url = message(number, "needs-coordinator", "sf-coordinator", "請確認是否解除暫停")
            self.assertEqual(self.poll(number, forge=forge), f"#7 需 coordinator 決定 {url}")
            if number == 80:
                handoff_comment(81, "review", "ok")
            self.assertEqual(self.poll(number + 1, forge=forge), "")

    def test_lead_rerun_with_same_blocker_after_review_reported_again(self):
        import lead
        import lead_io
        from test_lead_io import issue_views

        snapshot = {"state": "OPEN", "labels": [], "comments": []}
        base = "https://example.invalid/o/r/issues/7#issuecomment-"

        def post(body):
            url = f"{base}{90 + len(snapshot['comments'])}"
            snapshot["comments"].append({"author": {"login": "lead"}, "url": url, "body": body})
            return url

        def gh(cmd, env=None, stdin=None):
            if cmd[1:3] == ["auth", "token"]:
                return 0, "token"
            if cmd[1:3] == ["api", "user"]:
                return 0, "lead"
            if cmd[1:3] == ["issue", "comment"]:
                return 0, post(stdin)
            if cmd[1:3] == ["issue", "edit"]:
                for flag, name in zip(cmd, cmd[1:]):
                    if flag == "--add-label":
                        snapshot["labels"].append({"name": name})
                    elif flag == "--remove-label":
                        snapshot["labels"].remove({"name": name})
                return 0, ""
            if cmd[1:3] == ["issue", "view"]:
                fields = cmd[cmd.index("--json") + 1].split(",")
                if len(fields) > 1:
                    return issue_views(gh)(cmd)
                if fields == ["labels"]:
                    return 0, json.dumps([x["name"] for x in snapshot["labels"]])
                if fields == ["comments"]:
                    return 0, json.dumps([dict(x, author=x["author"]["login"]) for x in snapshot["comments"]])
                return 0, ""
            if cmd[1:3] == ["pr", "list"]:
                return 0, "[]"
            raise AssertionError(cmd)

        def rerun():
            verdict = {"gates_ok": False, "review": "return", "feedback": "缺紅燈證據"}
            io_ = lead_io.LeadIO("o/r", "lead", run=gh, sleep=lambda s: None, verifier=lambda *args: verdict)
            io_.decision_authors = {"lead"}
            lead.run_issue(7, io_, max_failures=0)

        forge = forge_state.GitHubForge("o/r", lambda *args: json.dumps(snapshot), ["lead"])
        rerun()
        self.assertEqual(self.poll(100, forge=forge), f"#7 需 coordinator 決定 {base}90")
        self.assertEqual(self.poll(101, forge=forge), "")
        block = {"phase": "review", "role": "supervisor", "issue": 7, "pr": 8, "head_sha": "", "status": "ok",
                 "decisions": [], "blockers": [], "next": "開始審查", "task_hash": "h91"}
        post(handoff.render("開始審查", block))
        self.assertEqual(self.poll(102, forge=forge), "")
        rerun()
        self.assertEqual(self.poll(103, forge=forge), f"#7 需 coordinator 決定 {base}92")
        self.assertEqual(self.poll(104, forge=forge), "")

    def test_session_message_after_review_opening_reported_once(self):
        forge, handoff_comment, message = self.lead_thread("needs-coordinator")
        handoff_comment(60, "review", "ok")
        self.assertEqual(self.poll(100, forge=forge), "")
        url = message(61, "needs-coordinator", "sf-coordinator", "請確認是否解除暫停")
        self.assertEqual(self.poll(101, forge=forge), f"#7 需 coordinator 決定 {url}")
        self.assertEqual(self.poll(102, forge=forge), "")
        handoff_comment(62, "review", "ok")
        self.assertEqual(self.poll(103, forge=forge), "")
        running().save(self.state)
        self.assertEqual(self.poll(104, forge=forge), "")

    def test_session_message_after_reported_handoff_reported_once(self):
        forge, handoff_comment, message = self.lead_thread("needs-coordinator")
        first = handoff_comment(70, "report", "blocked")
        self.assertEqual(self.poll(100, forge=forge), f"#7 需 coordinator 決定 {first}")
        url = message(71, "needs-coordinator", "sf-coordinator", "請確認是否解除暫停")
        self.assertEqual(self.poll(101, forge=forge), f"#7 需 coordinator 決定 {url}")
        self.assertEqual(self.poll(102, forge=forge), "")
        message(72, "cross-issue", "sf-i8-lead", "共用檔案已改完")
        self.assertEqual(self.poll(103, forge=forge), "")
