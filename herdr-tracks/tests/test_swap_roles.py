import hashlib
import io
import json
from contextlib import redirect_stdout
from functools import partial
from pathlib import Path
from unittest.mock import patch

import _paths
import lead_run
import resources
from init_helpers import complete_marker, dispatched
from test_approve_in_process import ApprovalCase, Screens
from test_lead_run import ok, unknown_quota
from test_red_by_tester_chain import WROTE
from test_session_message import BASE_CFG
from test_swap_admission import sample


class SwapRolesTest(ApprovalCase):
    def setUp(self):
        self.screen = Screens({})
        self.events = []
        self.free = 173
        self.elapsed = 0
        self.after = 173
        self.recovered = 820
        self.slow = None
        self.answer = self.screen.drive
        self.screen.drive = self.drive

    def before_lead(self):
        self.enterContext(patch("resources.local_sample", self.probe))
        timed = partial(resources.wait_until_admit, sleep=self.sleep, clock=lambda: self.elapsed)
        self.enterContext(patch("resources.wait_until_admit", timed))

    def drive(self, argv):
        name = argv[argv.index("--name") + 1]
        role = name.split("-", 2)[2]
        task = Path(argv[argv.index("--task-file") + 1])
        schema = json.loads(Path(argv[argv.index("--schema-file") + 1]).read_text(encoding="utf-8"))
        content = task.read_text(encoding="utf-8") + json.dumps(schema, sort_keys=True)
        digest = hashlib.sha256(content.encode()).hexdigest()[:16]
        state, result = task.with_name(f"{name}.state.json"), task.with_name(f"{name}.{digest}.result.json")
        if result.exists():
            return 0, json.dumps(dict(status="ok", result=json.loads(result.read_text()), cached=True))
        if not any(a["name"] == name for a in self.screen.agents):
            self.screen.add_agent(name, self.screen.add_tab(name)[1])
        state.write_text(json.dumps(dict(hash=digest, phase="submitted", fixes=0)))
        if role == self.slow and not getattr(self.screen, "waited", 0):
            if "running" not in self.events:
                self.events.append("running")
            self.free = 173
            return 5, json.dumps(dict(status="running", agent_status="working"))
        if role.startswith("test-writer"):
            data = dict(WROTE, status="blocked_real", blockers=["已啟動"], red_commits=[])
        else:
            data = json.loads(self.answer(argv)[1])["result"]
        if role != "builder":
            self.events.append(role)
            self.free = self.after
        result.write_text(json.dumps(data))
        state.write_text(json.dumps(dict(hash=digest, phase="done", fixes=0)))
        return 0, json.dumps(ok(data)[1])

    def probe(self, cfg):
        self.events.append(self.free)
        return dict(sample(4096, self.free), cpu_busy_pct=99, recommended_parallel=0)

    def sleep(self, seconds):
        self.assertGreater(seconds, 0)
        self.elapsed += seconds
        self.events.append("wait")
        self.free = self.recovered

    def test_timeout_reports_swap_without_starting_reviewers(self):
        self.recovered = 211
        rc, result = self.cli(_paths.tmpdir())
        self.assertEqual([e for e in self.events if e not in (173, "wait", 211)], [], self.events)
        self.assertNotEqual(rc, 0)
        self.assertGreater(self.elapsed, 0)
        detail = json.dumps(result, ensure_ascii=False) + "\n".join(self.screen.comments)
        self.assertIn("211", detail)
        self.assertIn("512", detail)

    def test_each_role_waits_for_swap_before_start(self):
        self.completed(_paths.tmpdir())
        roles = ("review-spec", "review-standards", "tester", "review-final")
        self.assertCountEqual([e for e in self.events if e in roles], roles)
        for role in roles:
            index = self.events.index(role)
            self.assertEqual(self.events[max(0, index - 3):index], [173, "wait", 820], self.events)

    def run_writer(self, resources_config="", tmp=None):
        tmp = tmp or Path(_paths.tmpdir())
        ws, home, config = tmp / "p_ws", tmp / "home", tmp / "c.toml"
        self.screen.repo = f"o/r-{tmp.name}"
        settings = BASE_CFG % 'code_review="codex"\n[workspace]\ndefault_branch="agent"\n'
        config.write_text(settings.replace('repo="o/r"', f'repo="{self.screen.repo}"')
                          + resources_config)
        complete_marker(str(ws), home=str(home))
        unknown_quota(str(ws))
        out = io.StringIO()
        args = ["--config", str(config), "--issue", "7", "--slug", "demo",
                "--ws", str(ws), "--cwd", str(tmp), "--box", str(tmp / "box")]
        dispatched(self, args, home=str(home))
        self.before_lead()
        with patch("subprocess.run", self.screen.run), patch("time.sleep", self.wait), redirect_stdout(out):
            rc = lead_run.main(args, home=str(home))
        return rc, out.getvalue() + "\n".join(self.screen.comments)

    def disable_role_switch(self, tmp):
        settings = Path(tmp, "p_ws", ".herdr-tracks", "settings")
        settings.mkdir(parents=True, exist_ok=True)
        (settings / "role_switch.json").write_text(json.dumps(
            dict(key="role_switch", value=dict(enabled=False))))

    def exhaust_alternatives(self, tmp, now, current):
        for kind in {"codex", "claude", "agy"} - {current}:
            Path(tmp, "box", f"quota-{kind}.json").write_text(
                json.dumps(dict(kind=kind, reset_at=now + 37)))

    def writer_after_quota(self):
        tmp = Path(_paths.tmpdir())
        self.disable_role_switch(tmp)
        box = tmp / "box"
        box.mkdir()
        now = 1800000000
        self.exhaust_alternatives(tmp, now, "codex")
        (box / "quota-codex.json").write_text(json.dumps(dict(reset_at=now + 37)))
        self.free = 820

        def wait(seconds):
            nonlocal now
            self.assertEqual(seconds, 37)
            now += seconds
            self.events.append("quota")
            self.free = 173

        with patch("time.time", lambda: now), patch.object(self, "wait", wait):
            return self.run_writer(tmp=tmp)

    def test_writer_waits_for_swap_recovery_after_quota(self):
        self.writer_after_quota()
        start = self.events.index("quota")
        self.assertEqual(self.events[start + 1:start + 5], [173, "wait", 820, "test-writer"], self.events)

    def test_writer_timeout_after_quota_reports_swap_without_start(self):
        self.recovered = 211
        rc, detail = self.writer_after_quota()
        self.assertIn("quota", self.events)
        self.assertFalse(any(str(e).startswith("test-writer") for e in self.events), self.events)
        self.assertNotEqual(rc, 0)
        self.assertGreater(self.elapsed, 0)
        self.assertIn("211", detail)
        self.assertIn("512", detail)

    def test_writer_waits_for_swap_before_start(self):
        self.run_writer()
        self.assertEqual(self.events[:4], [173, "wait", 820, "test-writer"], self.events)

    def test_timeout_reports_swap_without_starting_writer(self):
        rc, detail = self.run_writer("[resources]\nswap_free_low_mb=947\n")
        self.assertFalse(any(str(e).startswith("test-writer") for e in self.events), self.events)
        self.assertNotEqual(rc, 0)
        self.assertGreater(self.elapsed, 0)
        self.assertIn("820", detail)
        self.assertIn("947", detail)

    def test_live_writer_continues_after_stall_without_waiting_for_swap(self):
        self.free = 820
        drive = self.screen.drive

        def stall_first(argv):
            rc, output = drive(argv)
            if self.events == [820, "test-writer"]:
                output = json.dumps(ok(dict(WROTE, status="stalled", blockers=["停止"], red_commits=[]))[1])
                self.events.append("stalled")
            return rc, output

        self.screen.drive = stall_first
        self.run_writer()
        self.assertEqual(self.events[:4], [820, "test-writer", "stalled", "test-writer"], self.events)

    def test_busy_cpu_allows_start_and_low_swap_does_not_interrupt_poll(self):
        self.free = self.after = 820
        self.slow = "tester"
        self.completed(_paths.tmpdir())
        self.assertGreater(self.screen.waited, 0)
        start = self.events.index("running")
        self.assertEqual(self.events[start - 1:start + 2], [820, "running", "tester"], self.events)
        self.assertNotIn("wait", self.events)

    def run_tester_quota(self, lost=False):
        self.free = self.after = 820
        drive, wait = self.screen.drive, self.wait
        now = 1800000000

        def exhaust(argv):
            name = argv[argv.index("--name") + 1]
            if not name.endswith("-tester") or "quota" in self.events:
                return drive(argv)
            self.screen.add_agent(name, self.screen.add_tab(name)[1])
            self.exhaust_alternatives(tmp, now, argv[argv.index("--kind") + 1])
            self.events.append("quota")
            return 3, json.dumps(dict(status="blocked", reason="quota", reset_at=now + 37,
                                      screen="You've hit your usage limit."))

        def reset(seconds):
            nonlocal now
            wait(seconds)
            now += seconds
            if self.events[-1:] == ["quota"]:
                self.free = 173
                self.events.append("reset")
                if lost:
                    tester = next(a for a in self.screen.agents if a["name"].endswith("-tester"))
                    self.screen.agents.remove(tester)

        self.screen.drive = exhaust
        tmp = _paths.tmpdir()
        self.enterContext(patch.object(self, "cli", partial(self.cli, wait_for_quota=True)))
        with patch("time.time", lambda: now), patch.object(self, "wait", reset):
            self.completed(tmp)

    def test_live_tester_resumes_after_quota_without_waiting_for_swap(self):
        self.run_tester_quota()
        start = self.events.index("quota")
        self.assertEqual(self.events[start - 1:start + 3], [820, "quota", "reset", "tester"], self.events)

    def test_missing_tester_waits_for_swap_recovery_after_quota(self):
        self.run_tester_quota(lost=True)
        start = self.events.index("reset")
        self.assertEqual(self.events[start + 1:start + 5], [173, "wait", 820, "tester"], self.events)

    def record_kinds(self, prefix):
        drive, kinds = self.screen.drive, []

        def record(argv):
            if argv[argv.index("--name") + 1].split("-", 2)[2].startswith(prefix):
                kinds.append(argv[argv.index("--kind") + 1])
            return drive(argv)

        self.screen.drive = record
        return kinds

    def test_enabled_switch_timeout_after_recovery_reports_swap_without_start(self):
        tmp = Path(_paths.tmpdir())
        (tmp / "box").mkdir()
        start = now = 1800000000
        for kind in ("codex", "claude", "agy"):
            (tmp / "box" / f"quota-{kind}.json").write_text(json.dumps(dict(kind=kind, reset_at=start + 37)))
        self.free = 820
        self.recovered = 211

        def wait(seconds):
            nonlocal now
            if now < start + 37:
                self.events.append("quota")
                self.free = 173
            now += seconds

        main = partial(lead_run.main, wait_for_quota=True)
        with patch("time.time", lambda: now), patch.object(self, "wait", wait), patch("lead_run.main", main):
            rc, detail = self.run_writer(tmp=tmp)
        self.assertIn("quota", self.events)
        self.assertFalse(any(str(e).startswith("test-writer") for e in self.events), self.events)
        self.assertNotEqual(rc, 0)
        self.assertGreater(self.elapsed, 0)
        self.assertIn("211", detail)
        self.assertIn("512", detail)

    def test_enabled_switch_waits_while_every_vendor_is_exhausted(self):
        tmp = Path(_paths.tmpdir())
        (tmp / "box").mkdir()
        start = now = 1800000000
        for kind in ("codex", "claude", "agy"):
            (tmp / "box" / f"quota-{kind}.json").write_text(json.dumps(dict(kind=kind, reset_at=start + 37)))
        self.free = 820
        kinds = self.record_kinds("test-writer")
        early = []

        def wait(seconds):
            nonlocal now
            if now < start + 37:
                early.extend(kinds)
                self.events.append("quota")
                self.free = 173
            now += seconds

        main = partial(lead_run.main, wait_for_quota=True)
        with patch("time.time", lambda: now), patch.object(self, "wait", wait), patch("lead_run.main", main):
            self.run_writer(tmp=tmp)
        self.assertIn("quota", self.events)
        self.assertEqual(early, [])
        last = len(self.events) - self.events[::-1].index("quota")
        self.assertEqual(self.events[last:last + 4], [173, "wait", 820, "test-writer"], self.events)

    def test_available_vendor_takes_over_writer_after_swap_recovers(self):
        tmp = Path(_paths.tmpdir())
        (tmp / "box").mkdir()
        now = 1800000000
        for kind in ("codex", "claude"):
            (tmp / "box" / f"quota-{kind}.json").write_text(json.dumps(dict(kind=kind, reset_at=now + 37)))
        kinds = self.record_kinds("test-writer")

        def wait(seconds):
            nonlocal now
            now += seconds

        with patch("time.time", lambda: now), patch.object(self, "wait", wait):
            self.run_writer(tmp=tmp)
        self.assertEqual(set(kinds), {"agy"})
        self.assertEqual(self.events[:4], [173, "wait", 820, "test-writer"], self.events)

    def test_available_vendor_takes_over_tester_after_swap_recovers(self):
        self.free = self.after = 820
        now = 1800000000
        drive = self.screen.drive

        def exhaust(argv):
            if argv[argv.index("--name") + 1].endswith("-tester") and "quota" not in self.events:
                self.events.append("quota")
                self.free = 173
                return 3, json.dumps(dict(status="blocked", reason="quota", reset_at=now + 37,
                                          screen="You've hit your usage limit."))
            return drive(argv)

        self.screen.drive = exhaust
        kinds = self.record_kinds("tester")
        poll = self.wait

        def wait(seconds):
            nonlocal now
            poll(seconds)
            now += seconds

        with patch("time.time", lambda: now), patch.object(self, "wait", wait):
            self.completed(_paths.tmpdir())
        self.assertEqual(kinds[-1], "agy", kinds)
        self.assertNotIn(kinds[0], kinds[1:])
        start = self.events.index("quota")
        self.assertEqual(self.events[start + 1:start + 5], [173, "wait", 820, "tester"], self.events)

    def test_missing_submitted_tester_waits_for_swap_before_restart(self):
        self.free = self.after = 820
        self.slow = "tester"
        wait = self.wait

        def lose_tester(seconds):
            wait(seconds)
            if self.events[-1:] == ["running"]:
                tester = next(a for a in self.screen.agents if a["name"].endswith("-tester"))
                self.screen.agents.remove(tester)
                self.events.append("missing")

        with patch.object(self, "wait", lose_tester):
            self.completed(_paths.tmpdir())
        start = self.events.index("missing")
        self.assertEqual(self.events[start + 1:start + 5], [173, "wait", 820, "tester"], self.events)

    def test_missing_submitted_tester_is_not_restarted_when_swap_stays_low(self):
        self.free = self.after = 820
        self.recovered = 211
        self.slow = "tester"
        wait = self.wait

        def lose_tester(seconds):
            wait(seconds)
            if self.events[-1:] == ["running"]:
                tester = next(a for a in self.screen.agents if a["name"].endswith("-tester"))
                self.screen.agents.remove(tester)
                self.events.append("missing")

        with patch.object(self, "wait", lose_tester):
            rc, result = self.cli(_paths.tmpdir())
        self.assertIn("missing", self.events)
        self.assertFalse(any(a["name"].endswith("-tester") for a in self.screen.agents), self.events)
        self.assertNotEqual(rc, 0)
        detail = json.dumps(result, ensure_ascii=False) + "\n".join(self.screen.comments)
        self.assertIn("211", detail)
        self.assertIn("512", detail)
