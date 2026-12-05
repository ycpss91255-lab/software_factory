"""coordinator 長時間運行的看板（#324）：只讀彙整狀態表、階段與輪次、卡住判定、agent 狀態、資源與可展開數；
狀態變化只送桌面通知各一次（同一事件不重複；不 agent prompt、不寫 notify.jsonl，main session 不被推送，#368、#371）；
完成與上報狀態從 forge 讀取（注入的假 forge，#371）；效能指標只追加到 <box>/metrics.jsonl。
以假狀態檔、假 herdr、假資源測試；抓不到終端機實際排版。"""
import io
import json
import os
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stdout

import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import coordinator  # noqa: E402

URL = "https://example.invalid/o/r/issues/7#issuecomment-9"
COORD = "coord"


def D():
    import dashboard
    return dashboard


class FakeHerdr:
    """agent list、agent read、pane read、agent prompt、notification show 的假 herdr；記下所有 argv。"""

    def __init__(self, agents=None, screens=None, down=False):
        self.agents = dict(agents or {"i7-claude-lead": "working"})   # 名稱 -> agent_status
        self.screens = dict(screens or {})
        self.down, self.calls, self.fail_notify = down, [], False

    def __call__(self, argv):
        argv = list(argv)
        self.calls.append(argv)
        if self.down:
            return 1, "herdr: connection refused"
        core = argv[2:] if argv[:1] == ["--machine"] else argv
        if self.fail_notify and core[:2] in (["agent", "prompt"], ["notification", "show"]):
            return 1, "herdr: notify failed"
        if core[:2] == ["agent", "list"]:
            listed = [{"name": n, "pane_id": f"p-{n}", "tab_id": "t7", "agent_status": s} for n, s in self.agents.items()]
            return 0, json.dumps({"result": {"agents": listed}})
        if core[:2] == ["pane", "read"]:
            return 0, self.screens.get(core[2][2:], "")
        if core[:2] == ["agent", "read"]:
            return 0, ""
        return 0, "{}"

    def prompts(self):
        return [c for c in self.calls if c[:2] == ["agent", "prompt"]]

    def desktops(self):
        return [c for c in self.calls if c[:2] == ["notification", "show"]]


class Base(unittest.TestCase):
    def setUp(self):
        self.ws = tempfile.mkdtemp()
        self.box = os.path.join(self.ws, ".box")
        os.makedirs(os.path.join(self.box, "reports"))
        self.state = os.path.join(self.box, "state.json")
        t = coordinator.StatusTable()
        t.dispatched(7, 1000)
        t.save(self.state)
        self.dstate = os.path.join(self.box, "dashboard.json")
        self.metrics = os.path.join(self.box, "metrics.jsonl")
        self.forge, self.sent = {}, []   # 假 forge：issue -> 判讀結果（#371）；sent：每次 tick 送出的通知

    def tick(self, h, now, **kw):
        kw.setdefault("desktop", False)
        kw.setdefault("which", lambda name: None)   # 測試不真的呼叫 notify-send
        kw.setdefault("providers", {})
        kw.setdefault("forge", lambda n: self.forge.get(n))
        text, events = D().tick(self.state, h, now, box=self.box, ws=self.ws, **kw)
        self.sent += events
        return text, events

    def report(self, line):
        """forge 上出現交接留言或上報標籤（#371）：`<kind> #<n> <url>`。"""
        kind, n, url = line.split()
        self.forge[int(n[1:])] = {"kind": kind, "handoff_url": url, "pr": 12, "pr_state": None}

    def result_file(self, name, mtime):
        p = os.path.join(self.box, f"{name}.abcd1234.result.json")
        with open(p, "w", encoding="utf-8") as f:
            f.write("{}")
        os.utime(p, (mtime, mtime))
        return p

    def notified(self):
        """看板送出的通知：(issue, reason)；不寫 notify.jsonl（#371）。"""
        import notify_events
        self.assertFalse(os.path.exists(notify_events.path(self.box)))
        out = []
        for m in self.sent:
            head, _, rest = m.partition(" ")
            out.append((int(head[1:]), rest) if head.startswith("#") and head[1:].isdigit() else (None, m))
        return out

    def metric_lines(self):
        if not os.path.exists(self.metrics):
            return []
        with open(self.metrics, encoding="utf-8") as f:
            return [json.loads(x) for x in f if x.strip()]


class NotifyOnceTest(Base):
    def test_lead_reported_states_are_shown_but_not_notified(self):
        h = FakeHerdr()
        self.tick(h, 1100, desktop=True)               # 第一次：只建立基準
        for line, state in (("needs-decision #7 " + URL, "需要決定"), ("ready-for-human #7 " + URL, "需要人處理"),
                            ("done #7 " + URL, "完成")):
            self.report(line)
            text, events = self.tick(h, 1200, desktop=True)
            self.assertEqual(events, [])               # 已記在 forge：看板不通知
            self.assertIn(state, text)                 # 但看板上照樣顯示
        self.assertEqual(h.prompts(), [])
        self.assertEqual(h.desktops(), [])

    def test_lead_gone_is_notified_once_by_event_and_desktop(self):
        h = FakeHerdr()
        self.tick(h, 1100, desktop=True)
        h.agents = {}
        _, events = self.tick(h, 1200, desktop=True)
        self.assertEqual(events, ["#7 疑似異常"])
        self.assertEqual(self.notified(), [(7, "疑似異常")])
        self.assertEqual(h.prompts(), [])
        self.assertEqual(len(h.desktops()), 1)
        for now in (1300, 1400, 1500):                 # 同一事件連續刷新：不重複
            _, events = self.tick(h, now, desktop=True)
            self.assertEqual(events, [])
        self.assertEqual(len(self.notified()), 1)
        self.assertEqual(len(h.desktops()), 1)

    def test_restart_with_existing_states_does_not_renotify(self):
        h = FakeHerdr(agents={})
        self.tick(h, 1100)
        self.tick(h, 1200)
        self.assertEqual(h.prompts(), [])              # 開看板時已是疑似異常：只列在看板上，不補發

    def test_corrupt_dashboard_state_does_not_renotify_or_crash(self):
        h = FakeHerdr()
        self.tick(h, 1100)
        h.agents = {}
        self.tick(h, 1200)
        self.assertEqual(len(self.notified()), 1)
        with open(self.dstate, "w", encoding="utf-8") as f:
            f.write("{not json")
        text, events = self.tick(h, 1300)
        self.assertEqual(events, [])
        self.assertEqual(len(self.notified()), 1)
        self.assertIn("#7", text)

    def test_corrupt_status_file_does_not_crash_or_renotify(self):
        h = FakeHerdr()
        self.tick(h, 1100)
        h.agents = {}
        self.tick(h, 1200)
        with open(self.state, encoding="utf-8") as f:
            good = f.read()
        with open(self.state, "w", encoding="utf-8") as f:
            f.write("\x00garbage")
        text, events = self.tick(h, 1300)              # 狀態檔損毀：空表、不中斷
        self.assertEqual(events, [])
        with open(self.state, "w", encoding="utf-8") as f:
            f.write(good)
        _, events = self.tick(h, 1400)                 # 修好後同一事件：不重複
        self.assertEqual(events, [])
        self.assertEqual(len(self.notified()), 1)

    def test_notification_failure_does_not_crash_and_is_not_retried(self):
        h = FakeHerdr()
        h.fail_notify = True
        self.tick(h, 1100)
        h.agents = {}
        text, events = self.tick(h, 1200, desktop=True)
        self.assertEqual(events, ["#7 疑似異常"])
        self.assertIn("#7", text)
        for now in (1300, 1400):
            _, events = self.tick(h, now, desktop=True)
            self.assertEqual(events, [])
        self.assertEqual(len(self.notified()), 1)          # 送過一次（失敗也算），不每輪重試

    def test_herdr_outage_between_ticks_does_not_rearm_stuck(self):
        h = FakeHerdr(agents={"i7-claude-lead": "idle"}, screens={"i7-claude-lead": "waiting\n"})
        lim = {"lead": 100, "builder": 100, "tester": 100, "review": 100, "default": 100}
        self.tick(h, 1100, lim=lim)
        self.tick(h, 1300, lim=lim)
        self.assertEqual(len(self.notified()), 1)
        h.down = True
        self.tick(h, 1400, lim=lim)                    # 讀不到：狀態檔仍寫進行中，但不能因此重設去重
        h.down = False
        _, events = self.tick(h, 1500, lim=lim)
        self.assertEqual(events, [])
        self.assertEqual(len(self.notified()), 1)

    def test_herdr_outage_between_ticks_does_not_rearm_lead_gone(self):
        h = FakeHerdr()
        self.tick(h, 1100)
        h.agents = {}
        _, events = self.tick(h, 1200)
        self.assertEqual(events, ["#7 疑似異常"])
        h.down = True
        self.tick(h, 1300)
        h.down = False
        _, events = self.tick(h, 1400)
        self.assertEqual(events, [])
        self.assertEqual(len(self.notified()), 1)

    def test_back_to_progress_then_stuck_again_notifies_again(self):
        d = D()
        st = {"baselined": True, "notified": {}}
        rows = [{"issue": 7, "state": "疑似卡住", "handoff_url": None}]
        self.assertEqual(d.new_events(st, rows), ["#7 疑似卡住"])
        self.assertEqual(d.new_events(st, rows), [])
        self.assertEqual(d.new_events(st, [{"issue": 7, "state": "進行中", "handoff_url": None}]), [])
        self.assertEqual(d.new_events(st, rows), ["#7 疑似卡住"])

    def test_events_written_without_coordinator_name_and_never_prompted(self):
        h = FakeHerdr()
        self.tick(h, 1100)
        h.agents = {}
        _, events = self.tick(h, 1200)
        self.assertEqual(events, ["#7 疑似異常"])
        self.assertEqual(self.notified(), [(7, "疑似異常")])
        self.assertEqual(h.prompts(), [])

    def test_desktop_falls_back_to_notify_send_and_swallows_errors(self):
        d = D()
        seen = []

        def herdr_fail(argv):
            seen.append(("herdr", argv))
            return 1, "no"

        def boom(cmd, **kw):
            seen.append(("notify-send", cmd))
            raise OSError("no display")
        d.desktop_notify("#7 完成", herdr_fail, which=lambda name: "/bin/" + name, spawn=boom)
        self.assertEqual([k for k, _ in seen], ["herdr", "notify-send"])
        d.desktop_notify("#7 完成", herdr_fail, which=lambda name: None, spawn=boom)   # 沒有 notify-send：安靜略過


class ReadOnlyTest(Base):
    ALLOWED = (("agent", "list"), ("agent", "read"), ("pane", "read"), ("notification", "show"))

    def test_only_read_and_notify_calls_and_status_file_untouched(self):
        h = FakeHerdr(agents={"i7-claude-lead": "idle", "i7-codex-builder": "working"})
        with open(self.state, "rb") as f:
            before = f.read()
        self.tick(h, 1100, desktop=True)
        self.report("done #7 " + URL)
        self.tick(h, 1200, desktop=True)                # 完成也不關閉 agent 或 tab
        with open(self.state, "rb") as f:
            self.assertEqual(f.read(), before)
        for c in h.calls:
            self.assertIn(tuple(c[:2]), self.ALLOWED, c)

    def test_guard_refuses_writes_and_prompts_to_others(self):
        d = D()
        h = FakeHerdr()
        g = d.guard(h)
        for bad in (["pane", "send-text", "p1", "y"], ["pane", "send-keys", "p1", "Enter"], ["tab", "close", "t7"],
                    ["pane", "close", "p1"], ["agent", "prompt", "i7-claude-lead", "hi"],
                    ["--machine", "M", "agent", "prompt", COORD, "hi"], ["agent", "start", "x"],
                    ["agent", "prompt", COORD, "#7 完成"]):   # #368、#371：連 coordinator 也不送
            with self.assertRaises(d.ReadOnlyViolation):
                g(bad)
        self.assertEqual(h.calls, [])
        g(["notification", "show", "herdr-tracks", "--body", "#7 完成"])
        g(["--machine", "M", "pane", "read", "p1", "--source", "visible"])
        self.assertEqual(len(h.calls), 2)

    def test_source_has_no_gh_or_key_sending(self):
        src = open(os.path.join(os.path.dirname(__file__), "..", "use", "dashboard.py"), encoding="utf-8").read()
        for bad in ('"gh"', "'gh'", "issue view", "pr view", "pr diff", "send-keys", "send-text",
                    "close_and_record", "close_verified", ".save("):
            self.assertNotIn(bad, src)


class MetricsTest(Base):
    def test_each_stage_appends_one_line_and_done_appends_total(self):
        h = FakeHerdr()
        self.tick(h, 1100)
        self.result_file("i7-codex-builder", 1500)
        self.tick(h, 1600)
        self.tick(h, 1700)
        lines = self.metric_lines()
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0]["type"], "stage")
        self.assertEqual(lines[0]["issue"], 7)
        self.assertEqual(lines[0]["role"], "builder")
        self.assertEqual(lines[0]["duration_s"], 500)    # 派工 1000 → 結束 1500
        self.result_file("i7-claude-review-spec", 1800)
        self.result_file("i7-codex-tester", 1900)
        with open(os.path.join(self.box, "lead-7.state.json"), "w", encoding="utf-8") as f:
            json.dump({"fix_rounds": 1, "rounds": {"1": {}, "2": {}}}, f)
        self.tick(h, 2000)
        lines = self.metric_lines()
        self.assertEqual([x["role"] for x in lines], ["builder", "review", "tester"])
        self.assertEqual(lines[1]["duration_s"], 300)
        self.assertEqual(lines[2]["fix_rounds"], 1)
        self.report("done #7 " + URL)
        self.tick(h, 2600)
        self.tick(h, 2700)
        lines = self.metric_lines()
        self.assertEqual(len(lines), 4)
        self.assertEqual(lines[3]["type"], "total")
        self.assertEqual(lines[3]["total_s"], 1600)       # 派工 1000 → forge 判定完成 2600（#371）
        self.assertEqual(lines[3]["review_rounds"], 2)
        for x in lines:
            self.assertNotIn("codex", json.dumps(x))       # 只記角色，不記 agent CLI 名稱
            self.assertNotIn(URL, json.dumps(x))

    def test_metrics_are_append_only_and_survive_lost_dashboard_state(self):
        with open(self.metrics, "w", encoding="utf-8") as f:
            f.write('{"type": "older", "key": "x"}\nnot json\n')
        h = FakeHerdr()
        self.result_file("i7-codex-builder", 1500)
        self.tick(h, 1600)
        os.remove(self.dstate)
        self.tick(h, 1700)
        with open(self.metrics, encoding="utf-8") as f:
            raw = f.read().splitlines()
        self.assertEqual(raw[:2], ['{"type": "older", "key": "x"}', "not json"])
        self.assertEqual(len(raw), 3)


class BoardTest(Base):
    def test_board_shows_state_phase_round_agents_and_stuck(self):
        h = FakeHerdr(agents={"i7-claude-lead": "idle", "i7-codex-builder": "working"})
        with open(os.path.join(self.box, "lead-7.state.json"), "w", encoding="utf-8") as f:
            json.dump({"fix_rounds": 1, "rounds": {"1": {}, "2": {}}}, f)
        text, _ = self.tick(h, 1100)
        self.assertIn("#7", text)
        self.assertIn("進行中", text)
        self.assertIn("builder", text)
        self.assertIn("r2", text)
        self.assertIn("修正 1", text)
        self.assertIn("lead:idle", text)
        self.assertIn("資源", text)
        self.assertIn("n/a", text)
        self.assertNotIn("codex", text)

    def test_stuck_is_detected_and_notified_once(self):
        h = FakeHerdr(agents={"i7-claude-lead": "idle"}, screens={"i7-claude-lead": "waiting\n"})
        lim = {"lead": 100, "builder": 100, "tester": 100, "review": 100, "default": 100}
        self.tick(h, 1100, lim=lim)
        text, events = self.tick(h, 1300, lim=lim)
        self.assertEqual(events, ["#7 疑似卡住"])
        self.assertIn("疑似卡住", text)
        _, events = self.tick(h, 1500, lim=lim)
        self.assertEqual(events, [])

    def _mod(self, name, **attrs):
        m = types.ModuleType(name)
        for k, v in attrs.items():
            setattr(m, k, v)
        self.addCleanup(sys.modules.pop, name, None)
        sys.modules[name] = m
        return m

    def test_resources_collect_is_called_and_degrades_to_na(self):
        d = D()
        sample = {"hosts": [{"name": "local", "reachable": True, "recommended_parallel": 3}]}
        self._mod("ht_res_ok_324", collect=lambda cfg: sample)
        self.assertEqual(d.resources_sample({}, module="ht_res_ok_324"), sample)
        self.assertIsNone(d.resources_sample({}, module="ht_absent_mod_324"))

        def boom(cfg):
            raise RuntimeError("half built")
        self._mod("ht_res_bad_324", collect=boom)
        self.assertIsNone(d.resources_sample({}, module="ht_res_bad_324"))

        def slow(cfg):
            import time
            time.sleep(1)
            return sample
        self._mod("ht_res_slow_324", collect=slow)
        self.assertIsNone(d.resources_sample({}, module="ht_res_slow_324", timeout=0.05))   # 逾時 → n/a
        self.assertEqual(d.resources_summary(None), "n/a")
        self.assertIn("建議平行 3", d.resources_summary(sample))
        text, _ = D().tick(self.state, FakeHerdr(), 1100, box=self.box, ws=self.ws, desktop=False,
                           providers={"resources": lambda: sample})
        self.assertIn("建議平行 3", text)
        text, _ = self.tick(FakeHerdr(), 1200)            # 沒有資源：n/a，看板照常
        self.assertIn("n/a", text)

    def test_expand_adapter_is_tolerant(self):
        d = D()
        sample = {"hosts": [{"name": "local", "reachable": True, "recommended_parallel": 3}]}
        self.assertEqual(d.expand_summary(self.state, sample, 1, module="ht_absent_mod_324"), "n/a")
        self._mod("ht_exp_noplan_324", load_queue=lambda state: {"issues": {}})
        self.assertEqual(d.expand_summary(self.state, sample, 1, module="ht_exp_noplan_324"), "n/a")
        q = {"options": {}, "issues": {8: {"status": "queued"}, 9: {"status": "queued"}, 10: {"status": "dispatched"}}}
        self._mod("ht_exp_ok_324", plan=lambda *a, **k: None, load_queue=lambda state: q)
        self.assertEqual(d.expand_summary(self.state, sample, 1, module="ht_exp_ok_324"), "排隊 2、名額 2、可展開 2")
        self.assertEqual(d.expand_summary(self.state, None, 1, module="ht_exp_ok_324"), "排隊 2、名額 n/a")

        def boom(state):
            raise RuntimeError("bad queue")
        self._mod("ht_exp_bad_324", plan=lambda *a, **k: None, load_queue=boom)
        self.assertEqual(d.expand_summary(self.state, sample, 1, module="ht_exp_bad_324"), "n/a")

    def test_expand_uses_real_module_queue_and_capacity(self):
        import expand
        d = D()
        q = expand.load_queue(self.state)
        expand.enqueue(q, [(8, "a"), (9, "b")], {})
        expand.save_queue(self.state, q)
        sample = {"hosts": [{"name": "local", "local": True, "reachable": True, "reason": None, "recommended_parallel": 1}]}
        # expand.capacity：名額 = 派工主機的 recommended_parallel（已反映執行中團隊，不再減進行中數）
        self.assertEqual(d.expand_summary(self.state, sample, 1), "排隊 2、名額 1、可展開 1")
        self.assertEqual(d.expand_summary(self.state, None, 1), "排隊 2、名額 n/a")

    def test_resource_transitions_are_notified_once(self):
        h = FakeHerdr()
        down = {"hosts": [{"name": "gpu1", "reachable": False, "reason": "timeout"}]}
        up = {"hosts": [{"name": "gpu1", "reachable": True, "reason": None, "recommended_parallel": 2}]}
        cur = {"s": up}
        prov = {"resources": lambda: dict(cur["s"])}
        self.tick(h, 1050, providers=prov)              # 第一次：以目前狀態建立基準
        cur["s"] = down
        got = []
        for now in range(1100, 1700, 100):              # 連續 3 次取樣才換狀態（resources 的遲滯規則）
            got += self.tick(h, now, providers=prov)[1]
        self.assertEqual(got, ["資源 gpu1 unreachable（timeout）"])
        cur["s"] = up
        got = []
        for now in range(1700, 2300, 100):
            got += self.tick(h, now, providers=prov)[1]
        self.assertEqual(got, ["資源 gpu1 recovered"])
        self.assertEqual(len(self.notified()), 2)

    def test_resource_transitions_are_not_replayed_after_lost_dashboard_state(self):
        h = FakeHerdr()
        cur = {"reachable": True}
        prov = {"resources": lambda: {"hosts": [{"name": "gpu1", "reachable": cur["reachable"], "reason": None if cur["reachable"] else "timeout"}]}}
        self.tick(h, 1050, providers=prov)
        cur["reachable"] = False
        for now in range(1100, 1500, 100):
            self.tick(h, now, providers=prov)
        os.remove(self.dstate)
        got = []
        for now in range(1500, 2000, 100):
            got += self.tick(h, now, providers=prov)[1]
        self.assertEqual(got, [])                        # 重建基準：不重送已送過的資源事件
        self.assertEqual(len(self.notified()), 1)

    def test_dispatched_at_is_kept(self):
        t = coordinator.StatusTable()
        t.dispatched(7, 1000)
        t.on_agent_status(7, "working", 1500)
        self.assertEqual(t.rows[7]["dispatched_at"], 1000)


class CliTest(Base):
    def test_dashboard_once_prints_board_and_does_not_write_status(self):
        h = FakeHerdr()
        with open(self.state, "rb") as f:
            before = f.read()
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = coordinator.main(["dashboard", "--state", self.state, "--ws", self.ws, "--coordinator", COORD,
                                   "--once", "--no-desktop"], run=h, now=1100)
        self.assertEqual(rc, 0)
        self.assertIn("#7", buf.getvalue())
        with open(self.state, "rb") as f:
            self.assertEqual(f.read(), before)

    def test_dashboard_loop_survives_a_failing_tick(self):
        calls = []

        def run(argv):
            calls.append(argv)
            raise RuntimeError("herdr exploded")
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = coordinator.main(["dashboard", "--state", self.state, "--ws", self.ws, "--iterations", "2",
                                   "--interval", "0", "--no-desktop"], run=run, now=1100)
        self.assertEqual(rc, 0)
        self.assertTrue(calls)

    def test_bad_interval_or_stuck_after_is_rejected(self):
        for extra in (["--interval", "-1"], ["--stuck-after", "builder=0"]):
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = coordinator.main(["dashboard", "--state", self.state, "--once", *extra], run=FakeHerdr(), now=1)
            self.assertEqual(rc, 1, extra)
            self.assertIn("error", buf.getvalue())


class ResourceIntervalTest(Base):
    """資源取樣間隔可設定，預設 60 秒（連續 3 次取樣 → 約 3 分鐘內通知）。"""

    def _run(self, extra):
        d = D()
        calls = []
        orig = d.resources_sample
        d.resources_sample = lambda cfg, **kw: calls.append(cfg) or {"hosts": []}
        self.addCleanup(setattr, d, "resources_sample", orig)
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = coordinator.main(["dashboard", "--state", self.state, "--ws", self.ws, "--iterations", "3",
                                   "--interval", "0", "--no-desktop", *extra], run=FakeHerdr(), now=1100)
        return rc, calls, buf.getvalue()

    def test_default_resource_interval_is_60s(self):
        import argparse
        p = argparse.ArgumentParser()
        D().add_args(p)
        self.assertEqual(p.parse_args(["--state", "s"]).resource_interval, 60)
        self.assertEqual(p.parse_args(["--state", "s", "--resource-interval", "20"]).resource_interval, 20)
        rc, calls, _ = self._run([])
        self.assertEqual((rc, len(calls)), (0, 1))          # 同一時刻 3 次刷新：60 秒內只取樣一次

    def test_resource_interval_zero_samples_every_tick(self):
        rc, calls, _ = self._run(["--resource-interval", "0"])
        self.assertEqual((rc, len(calls)), (0, 3))

    def test_negative_resource_interval_is_rejected(self):
        rc, calls, out = self._run(["--resource-interval", "-1"])
        self.assertEqual((rc, calls), (1, []))
        self.assertIn("error", out)

    def test_expandable_count_is_labelled_without_dependencies(self):
        text, _ = self.tick(FakeHerdr(), 1100, providers={"expand": lambda sample, live: "排隊 2、名額 n/a"})
        self.assertIn("可展開數（未含相依判斷）：排隊 2", text)


class DocsTest(unittest.TestCase):
    def test_coordinator_md_documents_dashboard(self):
        p = os.path.join(os.path.dirname(__file__), "..", "skills", "tdd-workflow", "references", "coordinator.md")
        text = open(p, encoding="utf-8").read()
        for needle in ("#324", "coordinator.py dashboard", "metrics.jsonl", "--interval", "n/a", "resources.collect",
                       "main session 不被推送", "recovered", "--resource-interval", "未含相依判斷"):
            self.assertTrue(needle in text, f"coordinator.md 缺少 {needle}")


if __name__ == "__main__":
    unittest.main()
