"""coordinator 以副作用判斷 agent 是否卡住（#309）：pane 畫面雜湊、worktree 最後 commit、新交接結果檔；
核准提示超過時限標「疑似卡住（核准提示）」並通知一次。以假 herdr、假 git 測試；只讀不按鍵。"""
import importlib
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout

import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import coordinator  # noqa: E402

URL = "https://example.invalid/o/r/issues/7#issuecomment-9"
WORK = "• Editing herdr-tracks/use/x.py\n  12:01:05 wrote 3 lines\n✻ Thinking… (32s · esc to interrupt)\n> █\n"
APPROVAL = ("Would you like to run the following command?\n\n  $ git push origin feat/7-x\n\n"
            "› 1. Yes, proceed (y)\n  2. No (esc)\n")


def S():
    return importlib.import_module("stuck")


class FakeHerdr:
    """agent list 與 pane read 的假 herdr；畫面可隨時改；記下所有 argv。"""

    def __init__(self, screens, list_rc=0):
        self.screens, self.list_rc, self.calls = dict(screens), list_rc, []

    def agents(self):
        return [{"name": name, "pane_id": f"p-{name}", "tab_id": "t7", "agent_status": "working"} for name in self.screens]

    def __call__(self, argv):
        argv = list(argv)
        self.calls.append(argv)
        core = argv[2:] if argv[:1] == ["--machine"] else argv
        if core[:2] == ["agent", "list"]:
            return (0, json.dumps({"result": {"agents": self.agents()}})) if self.list_rc == 0 else (1, "boom")
        if core[:2] == ["pane", "read"]:
            name = core[2][2:]
            return 0, self.screens.get(name, "")
        return 0, "{}"


class FakeGit:
    def __init__(self, ts=1000):
        self.ts, self.calls = ts, []

    def __call__(self, path):
        self.calls.append(path)
        return self.ts


def running(n=7, now=0):
    t = coordinator.StatusTable()
    t.dispatched(n, now)
    return t


class NormalizeTest(unittest.TestCase):
    def test_cursor_blink_spinner_and_timestamps_do_not_change_hash(self):
        s = S()
        base = s.screen_hash(WORK)
        for variant in (
            WORK.replace("> █", "> "),                       # 游標閃動
            WORK.replace("> █", "> ▌"),
            WORK.replace("✻", "✶"),                          # spinner 字元
            WORK.replace("12:01:05", "12:03:41"),            # 時鐘
            WORK.replace("32s", "1m 47s"),                   # 經過時間
            WORK.replace("12:01:05", "2026-12-05T12:01:09Z"),
            "\x1b[2m" + WORK + "\x1b[0m\n\n",                # ANSI 與多餘空行
        ):
            self.assertEqual(s.screen_hash(variant), base, variant)

    def test_real_change_changes_hash(self):
        s = S()
        self.assertNotEqual(s.screen_hash(WORK), s.screen_hash(WORK.replace("x.py", "y.py")))
        self.assertNotEqual(s.screen_hash(WORK), s.screen_hash(WORK + "Ran 12 tests OK\n"))

    def test_only_last_n_lines_count(self):
        s = S()
        old = "\n".join(f"line {i}" for i in range(100))
        self.assertEqual(s.screen_hash("changed\n" + old, lines=40), s.screen_hash(old, lines=40))

    def test_secrets_are_redacted_before_hashing(self):
        s = S()
        tok1, tok2 = "ghp_" + "a" * 30, "ghp_" + "b" * 30
        self.assertEqual(s.screen_hash(f"token {tok1}"), s.screen_hash(f"token {tok2}"))

    def test_role_thresholds(self):
        s = S()
        self.assertEqual(s.role_of("i7-claude-lead"), "lead")
        self.assertEqual(s.role_of("i7-codex-builder"), "builder")
        self.assertEqual(s.role_of("i7-claude-review-spec-r2"), "review")
        self.assertEqual(s.role_of("i7-claude-tester"), "tester")
        self.assertEqual(s.role_of("weird"), "default")
        lim = s.limits({"builder": 60})
        self.assertEqual(lim["builder"], 60)
        self.assertEqual(lim["lead"], s.DEFAULT_STUCK_AFTER["lead"])
        for role in ("lead", "builder", "tester", "review", "default"):
            self.assertGreater(s.DEFAULT_STUCK_AFTER[role], 0)


class StuckTest(unittest.TestCase):
    """畫面與 commit 都不變超過時限判卡住；任一變化判正常（先紅後綠的核心）。"""

    def setUp(self):
        self.s = S()
        self.lim = self.s.limits({"builder": 600, "lead": 900})

    def obs(self, h, git=None, box=None, ws=None):
        return self.s.observe(7, h, ws=ws, box=box, git=git)

    def check(self, t, h, now, **kw):
        return t.check_stuck(7, self.obs(h, **kw), now, self.lim)

    def test_unchanged_screen_and_commit_past_threshold_is_stuck_once(self):
        t, h, g = running(), FakeHerdr({"i7-codex-builder": WORK}), FakeGit()
        self.assertIsNone(self.check(t, h, 0, git=g))                 # 基準
        self.assertIsNone(self.check(t, h, 500, git=g))
        self.assertEqual(self.check(t, h, 700, git=g), "疑似卡住")
        self.assertEqual(t.rows[7]["state"], "疑似卡住")
        self.assertEqual(t.pop_notification(), "#7 疑似卡住")
        self.check(t, h, 900, git=g)
        self.assertIsNone(t.pop_notification())                       # 不重複通知

    def test_screen_change_keeps_normal(self):
        t, h = running(), FakeHerdr({"i7-codex-builder": WORK})
        self.check(t, h, 0)
        h.screens["i7-codex-builder"] = WORK + "Ran 3 tests OK\n"
        self.assertIsNone(self.check(t, h, 500))
        self.assertIsNone(self.check(t, h, 1000))                     # 距離上次變化 500 秒，未超過 600
        self.assertEqual(t.rows[7]["state"], "進行中")

    def test_new_commit_keeps_normal(self):
        t, h, g = running(), FakeHerdr({"i7-codex-builder": WORK}), FakeGit(1000)
        with tempfile.TemporaryDirectory() as ws:
            os.makedirs(os.path.join(ws, "worktree", "7", "x"))
            self.check(t, h, 0, git=g, ws=ws)
            g.ts = 1500
            self.assertIsNone(self.check(t, h, 500, git=g, ws=ws))
            self.assertIsNone(self.check(t, h, 1000, git=g, ws=ws))
            self.assertTrue(g.calls)
            self.assertEqual(self.check(t, h, 1200, git=g, ws=ws), "疑似卡住")

    def test_new_handoff_result_keeps_normal(self):
        t, h = running(), FakeHerdr({"i7-codex-builder": WORK})
        with tempfile.TemporaryDirectory() as box:
            self.check(t, h, 0, box=box)
            with open(os.path.join(box, "i7-codex-builder.abc.result.json"), "w") as f:
                f.write("{}")
            self.assertIsNone(self.check(t, h, 500, box=box))
            self.assertIsNone(self.check(t, h, 1000, box=box))
            with open(os.path.join(box, "i8-codex-builder.abc.result.json"), "w") as f:   # 別的 issue 不算
                f.write("{}")
            self.assertEqual(self.check(t, h, 1200, box=box), "疑似卡住")

    def test_progress_after_stuck_recovers_without_notification(self):
        t, h = running(), FakeHerdr({"i7-codex-builder": WORK})
        self.check(t, h, 0)
        self.check(t, h, 700)
        t.pop_notification()
        h.screens["i7-codex-builder"] = WORK + "more\n"
        self.assertIsNone(self.check(t, h, 800))
        self.assertEqual(t.rows[7]["state"], "進行中")
        self.assertIsNone(t.pop_notification())

    def test_bypass_cursor_blink_and_timestamp_only_changes_still_stuck(self):
        t, h = running(), FakeHerdr({"i7-codex-builder": WORK})
        self.check(t, h, 0)
        frames = [WORK.replace("> █", "> "), WORK.replace("12:01:05", "12:05:00"),
                  WORK.replace("32s", "9m 12s").replace("✻", "✶"), WORK]
        for i, f in enumerate(frames):
            h.screens["i7-codex-builder"] = f
            self.check(t, h, 100 * (i + 1))
        self.assertEqual(self.check(t, h, 700), "疑似卡住")

    def test_per_role_threshold(self):
        t, h = running(), FakeHerdr({"i7-claude-lead": WORK})
        self.check(t, h, 0)
        self.assertIsNone(self.check(t, h, 700))                      # lead 的時限 900，builder 的 600 不適用
        self.assertEqual(self.check(t, h, 1000), "疑似卡住")

    def test_any_agent_progress_keeps_issue_normal(self):
        t, h = running(), FakeHerdr({"i7-claude-lead": "waiting\n", "i7-codex-builder": WORK})
        self.check(t, h, 0)
        for now in (400, 800, 1200):
            h.screens["i7-codex-builder"] = WORK + f"step {now}\n"
            self.assertIsNone(self.check(t, h, now))

    def test_approval_prompt_past_threshold_flagged_once(self):
        t, h = running(), FakeHerdr({"i7-claude-lead": "waiting\n", "i7-codex-builder": APPROVAL})
        self.check(t, h, 0)
        self.assertIsNone(self.check(t, h, 500))
        self.assertEqual(self.check(t, h, 700), "疑似卡住（核准提示）")
        self.assertEqual(t.rows[7]["state"], "疑似卡住（核准提示）")
        self.assertEqual(t.pop_notification(), "#7 疑似卡住（核准提示）")
        t.on_agent_status(7, "working", 750)                           # herdr 狀態把表改回進行中後再判定：不重複通知
        self.check(t, h, 800)
        self.assertEqual(t.rows[7]["state"], "疑似卡住（核准提示）")
        self.assertIsNone(t.pop_notification())

    def test_approval_wins_even_if_other_agent_progresses(self):
        t, h = running(), FakeHerdr({"i7-claude-lead": "waiting\n", "i7-codex-builder": APPROVAL})
        self.check(t, h, 0)
        h.screens["i7-claude-lead"] = "waiting\npolled\n"
        self.assertEqual(self.check(t, h, 700), "疑似卡住（核准提示）")

    def test_approval_with_only_cursor_and_clock_changes_still_flagged(self):
        t, h = running(), FakeHerdr({"i7-codex-builder": APPROVAL + "12:00:01 █\n"})
        self.check(t, h, 0)
        h.screens["i7-codex-builder"] = APPROVAL + "12:09:59\n"
        self.assertEqual(self.check(t, h, 700), "疑似卡住（核准提示）")

    def test_finished_or_blocked_issue_not_checked(self):
        for mark in ("done", "blocked"):
            t = running()
            if mark == "done":
                t.on_forge(7, {"kind": "done", "handoff_url": URL}, 0)   # forge 判定（#371）
            else:
                t.blocked(7, 0)
            t.pop_notification()
            h = FakeHerdr({"i7-codex-builder": APPROVAL})
            self.check(t, h, 0)
            self.assertIsNone(self.check(t, h, 5000))
            self.assertIsNone(t.pop_notification())

    def test_herdr_unreadable_changes_nothing(self):
        t = running()
        h = FakeHerdr({"i7-codex-builder": WORK})
        self.check(t, h, 0)
        self.assertIsNone(self.check(t, FakeHerdr({}, list_rc=1), 5000))
        self.assertEqual(t.rows[7]["state"], "進行中")

    def test_read_only_no_keys_and_only_own_panes(self):
        h = FakeHerdr({"i7-codex-builder": APPROVAL, "i8-codex-builder": WORK, "coord": WORK})
        self.s.observe(7, h, machine="win")
        self.assertTrue(all(c[:2] == ["--machine", "win"] for c in h.calls))
        for c in h.calls:
            self.assertIn(c[2:4], (["agent", "list"], ["pane", "read"]))
        self.assertEqual({c[4] for c in h.calls if c[2:4] == ["pane", "read"]}, {"p-i7-codex-builder"})

    def test_state_file_keeps_hashes_not_screen_text(self):
        t, h = running(), FakeHerdr({"i7-codex-builder": "secret-ish text " + "ghp_" + "a" * 30})
        self.check(t, h, 0)
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "s.json")
            t.save(p)
            raw = open(p, encoding="utf-8").read()
            self.assertNotIn("secret-ish", raw)
            self.assertNotIn("ghp_", raw)
            t2 = coordinator.StatusTable.load(p)
            self.assertEqual(t2.check_stuck(7, self.obs(h), 700, self.lim), "疑似卡住")

    def test_resources_keep_team_when_flagged(self):
        t, h = running(), FakeHerdr({"i7-codex-builder": APPROVAL})
        self.check(t, h, 0)
        self.check(t, h, 700)
        self.assertIn("保留（疑似卡住（核准提示））", t.render())


class CliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = _paths.tmpdir()
        self.state = os.path.join(self.tmp, "s.json")
        running().save(self.state)

    def cli(self, argv, **kw):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = coordinator.main(argv, **kw)
        return rc, buf.getvalue()

    def test_status_stuck_flags_approval_once(self):
        h = FakeHerdr({"i7-codex-builder": APPROVAL})
        argv = ["status", "--state", self.state, "--stuck", "--stuck-after", "builder=60", "--ws", self.tmp]
        self.cli(argv, run=h, now=0, git=FakeGit())
        rc, out = self.cli(argv, run=h, now=100, git=FakeGit())
        self.assertEqual(rc, 0)
        self.assertEqual([ln for ln in out.splitlines() if ln.startswith("#7 ")], ["#7 疑似卡住（核准提示）"])
        rc, out = self.cli(argv, run=h, now=200, git=FakeGit())
        self.assertEqual([ln for ln in out.splitlines() if ln.startswith("#7 ")], [])   # 只通知一次
        self.assertFalse([c for c in h.calls if c[:2] == ["pane", "send-keys"] or "send-keys" in c])

    def test_bad_stuck_after_is_rejected(self):
        for bad in ("builder", "builder=x", "builder=-1", "=5", "builder=0", "buildr=60"):
            h = FakeHerdr({})
            rc, out = self.cli(["status", "--state", self.state, "--stuck", "--refresh", "--stuck-after", bad], run=h, now=0)
            self.assertEqual(rc, 1, bad)
            self.assertIn("error", json.loads(out))
            self.assertEqual(h.calls, [])   # 格式錯誤時不呼叫 herdr

    def test_without_stuck_flag_no_screen_reads(self):
        h = FakeHerdr({"i7-codex-builder": APPROVAL})
        self.cli(["status", "--state", self.state], run=h, now=0)
        self.assertEqual(h.calls, [])


class DocTest(unittest.TestCase):
    def test_coordinator_md_documents_stuck_detection(self):
        p = os.path.join(os.path.dirname(__file__), "..", "..", ".agents", "skills", "tdd-workflow", "references", "coordinator.md")
        doc = open(p, encoding="utf-8").read()
        for s in ("#309", "疑似卡住（核准提示）", "--stuck", "--stuck-after", "游標"):
            self.assertIn(s, doc)


if __name__ == "__main__":
    unittest.main()
