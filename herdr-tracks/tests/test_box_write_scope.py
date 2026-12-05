"""codex 的可寫範圍（#351）：codex 以 --add-dir 取得的目錄在沙箱內可寫且不跳提示，所以啟動參數只能含
worktree（cwd）、共用 .git 與自己的輸出子目錄 <box>/out/<agent>/；<box> 本身與控制檔所在的目錄不得可寫。
結果檔改放 <box>/out/<agent>/<agent>.<hash>.result.json，舊路徑 <box>/<agent>.<hash>.result.json 只讀相容；
啟動參數記在 <box>/<agent>.launch.json，換新任務（換輪）時參數不符或沒有記錄的舊 agent 一律重啟。"""
import io
import hashlib
import json
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import approvals  # noqa: E402
import herdr_drive as hd  # noqa: E402
import policy  # noqa: E402
import test_lead_run as tlr  # noqa: E402
import uncovered  # noqa: E402

AGENT = "i158-codex-builder"
HASH = "6329483728cc5901"
OWN = f"/ws/.box/out/{AGENT}/{AGENT}.{HASH}.result.json"
LEGACY = f"/ws/.box/{AGENT}.{HASH}.result.json"
CWD = "/ws/worktree/158/x"
CTX = {"worktree": CWD, "box": "/ws/.box", "ws": "/ws", "agent": AGENT, "result_hash": HASH}


class ResultPathTest(unittest.TestCase):
    def test_result_file_in_own_out_dir(self):
        self.assertEqual(uncovered.out_dir("/ws/.box", AGENT), f"/ws/.box/out/{AGENT}")
        self.assertEqual(uncovered.result_file("/ws/.box", AGENT, HASH), OWN)


class LaunchDirsTest(unittest.TestCase):
    """啟動參數組成（純函式）：可寫目錄含 <box> 本身、其上層、控制檔所在目錄或別人的子目錄一律拒絕。"""
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.box = os.path.join(self.root, ".box")
        self.git = os.path.join(self.root, "src", ".git")
        os.makedirs(self.box)
        os.makedirs(self.git)
        self.own = uncovered.out_dir(self.box, AGENT)

    def args(self, dirs, kind="codex"):
        return hd.start_args(kind, AGENT, add_dirs=dirs, box=self.box)

    def test_git_and_own_out_dir_allowed(self):
        a = self.args([self.git, self.own])
        self.assertEqual(a, ["-s", "workspace-write", "-a", "on-request", "--add-dir", self.git, "--add-dir", self.own])

    # ---- 繞過測試：皆預期失敗 ----
    def test_box_itself_rejected(self):
        for d in (self.box, self.box + "/", os.path.join(self.box, "out", "..")):
            with self.assertRaises(ValueError, msg=d):
                self.args([self.git, d])

    def test_parent_of_box_rejected(self):
        with self.assertRaises(ValueError):
            self.args([self.root])

    def test_out_root_or_other_agent_rejected(self):
        for d in (os.path.join(self.box, "out"), uncovered.out_dir(self.box, "i158-claude-review-spec"),
                  os.path.join(self.own, "sub")):
            with self.assertRaises(ValueError, msg=d):
                self.args([d])

    def test_own_out_dir_symlink_to_box_rejected(self):
        os.makedirs(os.path.dirname(self.own))
        os.symlink(self.box, self.own)
        with self.assertRaises(ValueError):
            self.args([self.git, self.own])

    def test_out_symlink_rejected(self):
        os.symlink(self.box, os.path.join(self.box, "out"))
        with self.assertRaises(ValueError):
            self.args([self.own])

    def test_claude_checked_too(self):
        with self.assertRaises(ValueError):
            self.args([self.box], kind="claude")

    def test_ensure_agent_refuses_before_start(self):
        a = mock.Mock(name="args", use_pane="p1", gh_user="u", cwd="/w", kind="codex", tab=None, box=self.box,
                      add_dirs=[self.git, self.box])
        a.name = AGENT
        calls = []
        with mock.patch.object(hd, "agent_status", return_value=None), \
                mock.patch.object(hd, "herdr", side_effect=lambda *x, **k: calls.append(x) or {}), \
                mock.patch.object(hd.time, "sleep"), self.assertRaises(ValueError):
            hd.ensure_agent(a)
        self.assertFalse([c for c in calls if c[:2] == ("agent", "start")])


class LeadRunAddDirsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def dirs(self, r, drive):
        os.makedirs(r.wt_path, exist_ok=True)
        drive.on("builder", tlr.ok(tlr.GOOD_BUILD))
        r._builder()
        argv = drive.calls[0]
        return [argv[i + 1] for i, x in enumerate(argv) if x == "--add-dir"]

    def test_default_layout_only_git_and_own_out_dir(self):
        r, drive, _ = tlr.make(self.tmp, box=os.path.join(self.tmp, "p_ws", ".box"))
        name = r.builder_name()
        self.assertEqual(self.dirs(r, drive), [os.path.join(r.ws, "src", ".git"),
                                               os.path.join(r.ws, ".box", "out", name)])

    def test_custom_box_gets_both_out_dirs_never_a_box(self):
        r, drive, _ = tlr.make(self.tmp)
        name = r.builder_name()
        got = self.dirs(r, drive)
        self.assertEqual(got, [os.path.join(r.ws, "src", ".git"), os.path.join(r.box, "out", name),
                               os.path.join(r.ws, ".box", "out", name)])
        for d in got:
            self.assertNotIn(os.path.realpath(d), (os.path.realpath(r.box), os.path.realpath(os.path.join(r.ws, ".box"))))

    def test_commit_message_and_logs_in_own_out_dir(self):
        r, _, _ = tlr.make(self.tmp)
        out = os.path.join(r.ws, ".box", "out", r.builder_name())
        t = r._rules()
        self.assertIn(f"--message-file {os.path.join(out, f'i{r.n}-commit-msg.txt')}", t)
        self.assertIn(f"只寫到 {out}/", t)
        self.assertIn("<box>/out/<agent>/<agent>.<hash>.result.json", t)


class OwnResultNewPathTest(unittest.TestCase):
    def setUp(self):
        self.pol = policy.load()

    def c(self, cmd, ctx=CTX):
        return uncovered.classify(self.pol, "builder", cmd, ctx, CWD)

    def e(self, paths, ctx=CTX):
        return approvals.classify_prompt(self.pol, "builder", {"type": "edit", "paths": paths}, ctx, CWD)

    def assert_control(self, cmd):
        r = self.c(cmd)
        self.assertEqual((r["verdict"], r["rule"]), ("deny", "control_file"), (cmd, r))

    def test_own_new_path_allowed(self):
        self.assertIn(self.c(f"cp r.json {OWN}")["verdict"], ("allow", "auto"))
        self.assertEqual(self.e([OWN])[0], "approve")

    def test_own_out_dir_other_file_allowed(self):
        self.assertIn(self.c(f"touch /ws/.box/out/{AGENT}/i158-commit-msg.txt")["verdict"], ("allow", "auto"))

    def test_legacy_path_now_control(self):
        self.assert_control(f"cp r.json {LEGACY}")
        self.assertEqual(self.e([LEGACY])[3], "control_file")

    def test_out_dirs_themselves_and_other_agents_are_control(self):
        for cmd in ("rm -r /ws/.box/out", f"rm -r /ws/.box/out/{AGENT}", "touch /ws/.box/out/x.txt",
                    "touch /ws/.box/out/i158-claude-review-spec/note.txt",
                    f"mv /ws/.box/out/i158-claude-review-spec /ws/.box/out/{AGENT}/x"):
            self.assert_control(cmd)
        v = self.e(["/ws/.box/out/i158-claude-review-spec/note.txt"])
        self.assertEqual((v[0], v[3]), ("reject", "control_file"))

    def test_without_agent_whole_out_is_control(self):
        r = uncovered.classify(self.pol, "builder", f"touch /ws/.box/out/{AGENT}/a.txt",
                               {k: v for k, v in CTX.items() if k != "agent"}, CWD)
        self.assertEqual((r["verdict"], r["rule"]), ("deny", "control_file"), r)

    def test_launch_record_is_control(self):
        self.assert_control(f"touch /ws/.box/{AGENT}.launch.json")


def _h(task, schema):
    return hashlib.sha256((task + json.dumps(schema, sort_keys=True)).encode()).hexdigest()[:16]


class DriverResultReadTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)
        self.task, self.schema = os.path.join(self.d, "t.md"), os.path.join(self.d, "s.json")
        with open(self.task, "w") as f:
            f.write("x")
        with open(self.schema, "w") as f:
            json.dump({"type": "object"}, f)
        self.box = os.path.join(self.d, "box")
        os.makedirs(self.box)
        self.h = _h("x", {"type": "object"})

    def run_main(self):
        argv = ["x", "--name", "n", "--task-file", self.task, "--schema-file", self.schema, "--use-pane", "p",
                "--box", self.box]
        out = io.StringIO()
        ens = mock.Mock()
        with mock.patch.object(sys, "argv", argv), mock.patch.object(hd, "ensure_agent", ens), \
                mock.patch.object(hd, "herdr", return_value={}), mock.patch.object(hd, "agent_status", return_value="idle"), \
                mock.patch.object(hd.time, "sleep"), redirect_stdout(out), self.assertRaises(SystemExit) as cm:
            hd.main()
        return cm.exception.code, out.getvalue(), ens

    def done(self):
        with open(os.path.join(self.box, "n.state.json"), "w") as f:
            json.dump({"hash": self.h, "phase": "done", "fixes": 0}, f)

    def test_reads_new_path(self):
        self.done()
        os.makedirs(uncovered.out_dir(self.box, "n"))
        with open(uncovered.result_file(self.box, "n", self.h), "w") as f:
            json.dump({"a": 1}, f)
        code, out, _ = self.run_main()
        self.assertEqual((code, json.loads(out)["result"]), (0, {"a": 1}))

    def test_legacy_path_read_compat(self):
        self.done()
        with open(os.path.join(self.box, f"n.{self.h}.result.json"), "w") as f:
            json.dump({"a": 2}, f)
        code, out, _ = self.run_main()
        self.assertEqual((code, json.loads(out)["result"]), (0, {"a": 2}))

    def test_new_task_creates_out_dir_and_marks_fresh(self):
        with mock.patch.object(hd, "submit_message", return_value="m"):
            code, _, ens = self.run_main()
        self.assertTrue(os.path.isdir(uncovered.out_dir(self.box, "n")))
        self.assertTrue(ens.call_args.kwargs.get("fresh"))


class RestartStaleTest(unittest.TestCase):
    """換輪檢查：新任務（hash 不同）交派前，已存在的 agent 啟動參數與現行要求不符或沒有記錄 → 重啟。"""
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.box = os.path.join(self.root, ".box")
        os.makedirs(self.box)
        self.git = os.path.join(self.root, "src", ".git")
        self.own = uncovered.out_dir(self.box, AGENT)
        self.alive = True
        self.calls = []

    def a(self, tab="i158"):
        a = mock.Mock(name="args", use_pane=None, gh_user="u", cwd="/w", kind="codex", tab=tab, box=self.box,
                      add_dirs=[self.git, self.own], workspace="w1", role=None, research=False)
        a.name = AGENT
        return a

    def record(self, args):
        with open(hd.launch_record_path(self.box, AGENT), "w") as f:
            json.dump({"kind": "codex", "args": args}, f)

    def go(self, a, fresh, still_alive=False):
        def retire(*x, **k):
            self.calls.append(("retire",) + x)
            self.alive = still_alive
            return True
        with mock.patch.object(hd, "agent_status", side_effect=lambda n: "idle" if self.alive else None), \
                mock.patch.object(hd, "herdr", side_effect=lambda *x, **k: self.calls.append(x) or {}), \
                mock.patch.object(hd.team_layout, "retire_slot", side_effect=retire), \
                mock.patch.object(hd.team_layout, "ensure_slot", return_value={"pane_id": "p5"}), \
                mock.patch.object(hd.time, "sleep"):
            hd.ensure_agent(a, fresh=fresh)

    def started(self):
        return [c for c in self.calls if c[:2] == ("agent", "start")]

    def test_old_args_restarted_on_new_task(self):
        self.record(["-s", "workspace-write", "-a", "on-request", "--add-dir", self.git, "--add-dir", self.box])
        self.go(self.a(), fresh=True)
        self.assertTrue([c for c in self.calls if c[0] == "retire"])
        self.assertEqual(len(self.started()), 1)
        with open(hd.launch_record_path(self.box, AGENT)) as f:
            self.assertNotIn(self.box, json.load(f)["args"])

    def test_missing_record_restarted_on_new_task(self):
        self.go(self.a(), fresh=True)
        self.assertEqual(len(self.started()), 1)

    def test_matching_record_kept(self):
        self.record(hd.start_args("codex", AGENT, add_dirs=[self.git, self.own], box=self.box))
        self.go(self.a(), fresh=True)
        self.assertEqual(self.calls, [])

    def test_same_task_not_restarted(self):
        self.go(self.a(), fresh=False)
        self.assertEqual(self.calls, [])

    def test_restart_failure_raises_without_start(self):
        with self.assertRaises(RuntimeError):
            self.go(self.a(), fresh=True, still_alive=True)
        self.assertEqual(self.started(), [])

    def test_stale_outside_team_tab_fails(self):
        a = self.a(tab=None)
        a.use_pane = "p1"
        with self.assertRaises(RuntimeError):
            self.go(a, fresh=True)
        self.assertEqual(self.started(), [])

    def test_new_agent_writes_record(self):
        self.alive = False
        self.go(self.a(), fresh=True)
        with open(hd.launch_record_path(self.box, AGENT)) as f:
            self.assertEqual(json.load(f)["args"],
                             hd.start_args("codex", AGENT, add_dirs=[self.git, self.own], box=self.box))


class CoordinatorSeesOutDirTest(unittest.TestCase):
    """coordinator 的進度與效能指標也要看到 <box>/out/<agent>/ 的結果檔（舊路徑照舊）。"""
    def test_stuck_and_dashboard_include_out_dir(self):
        import dashboard
        import stuck
        with tempfile.TemporaryDirectory() as box:
            self.assertIsNone(stuck.handoff_marker(box, 7))
            os.makedirs(uncovered.out_dir(box, "i7-codex-builder"))
            with open(uncovered.result_file(box, "i7-codex-builder", HASH), "w") as f:
                f.write("{}")
            with open(os.path.join(box, f"i7-claude-review-spec.{HASH}.result.json"), "w") as f:
                f.write("{}")
            self.assertIsNotNone(stuck.handoff_marker(box, 7))
            self.assertEqual(sorted(x[0] for x in dashboard.result_files(box, 7)),
                             [f"i7-claude-review-spec.{HASH}.result.json", f"i7-codex-builder.{HASH}.result.json"])
            self.assertEqual(dashboard.result_files(box, 8), [])


class ReviewerOwnLogDirTest(unittest.TestCase):
    """共同規則也給 tester／reviewer：各自的記錄目錄是自己的 <ws>/.box/out/<自己>/，不是 builder 的（寫別人的子目錄是控制檔）。"""
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def test_tester_log_dir_is_its_own_and_allowed(self):
        r, _, _ = tlr.make(self.tmp, box=os.path.join(self.tmp, "p_ws", ".box"))
        r.ctx["round"] = 1
        name = r.reviewer_name("tester", 1)
        out = os.path.join(r.ws, ".box", "out", name)
        t = r.review_task("tester", 12)
        self.assertIn(f"只寫到 {out}/", t)
        self.assertNotIn(os.path.join(r.ws, ".box", "out", r.builder_name()) + "/，", t)
        ctx = {"worktree": r.wt_path, "box": r.box, "ws": r.ws, "agent": name}
        v = uncovered.classify(policy.load(), "tester", f"echo ok > {out}/test.log", ctx, r.cwd)
        self.assertIn(v["verdict"], ("allow", "auto"), v)

    def test_builder_log_dir_unchanged(self):
        r, _, _ = tlr.make(self.tmp)
        self.assertIn(f"只寫到 {os.path.join(r.ws, '.box', 'out', r.builder_name())}/", r.build_task())


class RestartFallbackTest(unittest.TestCase):
    """位置表沒有這個 slot（retire_slot 什麼都沒關）時，改依 agent list 的 pane id 關閉後再確認（同 round_restart._purge）。"""
    setUp, a, record, started = RestartStaleTest.setUp, RestartStaleTest.a, RestartStaleTest.record, RestartStaleTest.started

    def go_fallback(self):
        a = self.a()
        self.record(["--add-dir", self.box])

        def fake_herdr(*x, **k):
            self.calls.append(x)
            if x[:2] == ("agent", "list"):
                return {"result": {"agents": [{"name": AGENT, "pane_id": "p7"}] if self.alive else []}}
            if x[:2] == ("pane", "close") and x[2] == "p7":
                self.alive = False
            return {}
        with mock.patch.object(hd, "agent_status", side_effect=lambda n: "idle" if self.alive else None), \
                mock.patch.object(hd, "herdr", side_effect=fake_herdr), \
                mock.patch.object(hd.team_layout, "retire_slot", return_value=False), \
                mock.patch.object(hd.team_layout, "ensure_slot", return_value={"pane_id": "p5"}), \
                mock.patch.object(hd.time, "sleep"):
            hd.ensure_agent(a, fresh=True)

    def test_closes_by_pane_id_when_slot_missing(self):
        self.go_fallback()
        self.assertIn(("pane", "close", "p7"), [c[:3] for c in self.calls])
        self.assertEqual(len(self.started()), 1)


if __name__ == "__main__":
    unittest.main()
