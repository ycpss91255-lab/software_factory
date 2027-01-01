import json
from _snapshot_gh import snapshot_reply
import os
import sys
import unittest

import _paths  # noqa: F401
from init_helpers import complete_marker  # noqa: E402
import lead  # noqa: E402
import lead_io  # noqa: E402
import lead_run  # noqa: E402
from fake_herdr import FakeHerdr  # noqa: E402

RESOLVED = {
    "roles": {"coding": "codex", "supervise": "claude", "review": "claude", "triage": "claude", "research": "agy"},
    "accounts": {"admin": "adm", "lead": "lead-acct", "builder": "bld", "reviewer": "rev", "tester": "tst"},
    "agent_settings": {"coding": {"model": "m1", "effort": None}, "review": {"model": None, "effort": "high"}},
    "language": "zh-TW",
    "separation_violations": [],
}

PASS_CHECKS = {
    "spec": [{"id": i, "pass": True, "reason": "ok"} for i in ("requirements_met", "single_event")] + [
        {"id": "evidence_verified", "pass": True, "reason": "ok", "rerun": {
            "red": {"command": "python3 -I -m unittest", "exit_code": 1, "output": "FAILED"},
            "green": {"command": "python3 -I -m unittest", "exit_code": 0, "output": "OK"}}}],
    "standards": [{"id": i, "pass": True, "reason": "ok"} for i in
                  ("seam_only", "no_internal_mock", "independent_expected", "red_reason_match", "slice_pairs")],
    "tester": [{"id": "probe", "pass": True, "reason": "ok", "probes": [
        {"command": "python3 -I /w/.herdr-tracks/app/tools/probe.py", "exit_code": 0, "output": "OK"}]}],
}
GOOD_EVIDENCE = {"local_tests": True, "behavior_change": True, "red": True, "green": True, "red_reason": "預期原因", "pairs": 1}
GOOD_BUILD = {"status": "done", "summary": "做完", "pr": "https://github.com/o/r/pull/12", "blockers": [],
              "approvals": [], "evidence": GOOD_EVIDENCE}
GOOD_BODY = ("Closes #7\n\n## 事件\n只處理一件事\n\n## Commit 對照表\n無行為變更\n\n## Test seams\n- x｜抓得到：a｜抓不到：b\n\n"
             "## 未涵蓋\n無\n\n## 檢查結果\n隱私掃描與全部測試通過\n")
GOOD_ISSUE = ("## 任務目標\n做 demo\n\n## 內容\n新增 demo\n\n## Test seams\n- 介面：介面X.py｜抓得到：A｜抓不到：B\n\n"
              "## 驗收標準\n- [ ] demo 可用\n\n## 相關\n- 上層：#1\n")
SNAP = {"title": "t", "body": GOOD_BODY, "commits": [], "files": [], "comments": []}


class FakeDrive:
    def __init__(self):
        self.calls = []
        self.tasks = {}
        self.script = {}

    def on(self, key, *items):
        self.script[key] = list(items)

    def __call__(self, argv):
        name = argv[argv.index("--name") + 1]
        task_file = argv[argv.index("--task-file") + 1]
        with open(task_file, encoding="utf-8") as f:
            self.tasks.setdefault(name, []).append(f.read())
        self.calls.append(list(argv))
        for key, items in self.script.items():
            if key in name:
                it = items.pop(0) if len(items) > 1 else items[0]
                return it[0], json.dumps(it[1], ensure_ascii=False)
        raise AssertionError(f"沒有為 {name} 設定假回應")


def ok(obj):
    return 0, {"status": "ok", "result": obj, "cached": False}


def finding(axis, findings=(), checks=None):
    return {"axis": axis, "findings": list(findings), "checks": PASS_CHECKS[axis] if checks is None else checks}


class FakeIO:
    def __init__(self, body=None, snap=None):
        self.body = body if body is not None else GOOD_ISSUE
        self.snap = snap if snap is not None else SNAP
        self.calls = []

    def issue_body(self, n):
        return self.body

    def pr_snapshot(self, pr):
        self.calls.append(("snapshot", pr))
        if "head_sha" in self.snap or not hasattr(self, "pr_binding"):
            return self.snap
        return dict(self.snap, head_sha=self.pr_binding(pr)["head_sha"])

    def gh(self, *args):
        if not any("/statuses" in str(arg) for arg in args):
            raise AssertionError(args)
        return json.dumps([[{"context": "full-suite", "state": "success", "creator": {"login": login},
                             "description": "test --all (exit 0) tests=1"}
                            for login in ("tst", "acc-acct", "fin-acct")]])

    def comment(self, issue, body):
        self.calls.append(("comment", issue))
        return "https://example.test/c/1"


def unknown_quota(ws):
    snapshot = os.path.join(ws, ".herdr-tracks", "weekly-quota.json")
    if os.path.exists(snapshot):
        return
    os.makedirs(os.path.dirname(snapshot), exist_ok=True)
    with open(snapshot, "w", encoding="utf-8") as f:
        json.dump({kind: {"remaining": None, "logged_in": True, "approval": True}
                   for kind in ("codex", "claude", "agy")}, f)


def make(tmp, **kw):
    drive = kw.pop("drive", FakeDrive())
    cmds = []

    def sh(argv, timeout=None):
        cmds.append(list(argv))
        if "--replay" in argv:
            return 0, "紅綠重跑通過（1 組）"
        if argv[:4] == ["git", "-C", r.wt_path, "--git-dir=.git"]:
            if argv[4:] == ["status", "--porcelain"]:
                return 0, ""
            if argv[4:] == ["branch", "--show-current"]:
                return 0, r.branch
            if argv[4:] == ["rev-parse", "HEAD"]:
                if hasattr(io, "local_head"):
                    return 0, io.local_head
                return 0, io.pr_binding(r.ctx["pr"])["head_sha"]
            if argv[4] == "fetch" and hasattr(io, "fetch_error"):
                return 1, io.fetch_error
        return 0, ""
    cfg = dict(resolved=RESOLVED, issue=7, slug="demo", repo="o/r", ws=os.path.join(tmp, "p_ws"), cwd=tmp,
               box=os.path.join(tmp, "box"), driver="/t/herdr_drive.py", workspace="w1", base="agent",
               prune="/t/worktree-prune.sh", add="/t/worktree-add.sh")
    cfg.update(kw)
    unknown_quota(cfg["ws"])
    cfg.setdefault("herdr_run", FakeHerdr())
    io = cfg.pop("io", None) or FakeIO()
    r = lead_run.Runner(io=io, drive=drive, sh=sh, snapshot=io.pr_snapshot, **cfg)
    return r, drive, cmds


class EvidenceGapTest(unittest.TestCase):
    def test_gaps(self):
        self.assertEqual(lead_run.evidence_gaps(GOOD_EVIDENCE), [])
        self.assertTrue(lead_run.evidence_gaps(None))
        bad = dict(GOOD_EVIDENCE, red=False, pairs=0)
        self.assertTrue(len(lead_run.evidence_gaps(bad)) >= 2)
        doc = dict(GOOD_EVIDENCE, behavior_change=False, red=False, green=False, red_reason="", pairs=0)
        self.assertEqual(lead_run.evidence_gaps(doc), [])
        self.assertTrue(lead_run.evidence_gaps(dict(doc, local_tests=False)))


class PrNumberTest(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(lead_run.pr_number("https://github.com/o/r/pull/12"), 12)
        self.assertEqual(lead_run.pr_number("#34"), 34)
        self.assertEqual(lead_run.pr_number("56"), 56)
        self.assertIsNone(lead_run.pr_number(""))
        self.assertIsNone(lead_run.pr_number("沒有 PR"))


class ReviewResultTest(unittest.TestCase):
    def test_pass_when_clean(self):
        ok_, fb = lead_run.review_result([finding("spec"), finding("standards")])
        self.assertTrue(ok_)

    def test_major_finding_returns(self):
        f = {"file": "a.py", "issue": "壞了", "fix": "修", "severity": "major",
             "repro": {"command": "python3 -I a.py", "output": "KeyError", "sha": "abc1234"}}
        ok_, fb = lead_run.review_result([finding("spec", [f]), finding("standards")], pr_shas=["abc1234def"])
        self.assertFalse(ok_)
        self.assertIn("a.py", fb)

    def test_minor_only_passes(self):
        f = {"file": "a.py", "issue": "小問題", "fix": "修", "severity": "minor"}
        ok_, _ = lead_run.review_result([finding("spec", [f]), finding("standards")])
        self.assertTrue(ok_)

    def test_failed_check_becomes_major(self):
        bad = [dict(c) for c in PASS_CHECKS["spec"]]
        bad[0]["pass"] = False
        bad[0]["reason"] = "需求缺一項"
        ok_, fb = lead_run.review_result([finding("spec", checks=bad), finding("standards")])
        self.assertFalse(ok_)
        self.assertIn("requirements_met", fb)

    def test_missing_required_check_is_incomplete(self):
        ok_, fb = lead_run.review_result([finding("spec", checks=PASS_CHECKS["spec"][:1]), finding("standards")])
        self.assertFalse(ok_)
        self.assertIn("single_event", fb)

    def test_missing_axis_is_incomplete(self):
        ok_, fb = lead_run.review_result([finding("spec")])
        self.assertFalse(ok_)
        self.assertIn("standards", fb)


class VerifyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = _paths.tmpdir()

    def happy_drive(self):
        d = FakeDrive()
        d.on("builder", ok(GOOD_BUILD))
        d.on("review-spec", ok(finding("spec")))
        d.on("review-standards", ok(finding("standards")))
        d.on("tester", ok(finding("tester")))
        return d

    def test_happy_path_returns_pass(self):
        r, d, cmds = make(self.tmp, drive=self.happy_drive())
        res = r.verify(7)
        self.assertTrue(res["gates_ok"])
        self.assertEqual(res["review"], "pass")
        names = [c[c.index("--name") + 1] for c in d.calls]
        self.assertEqual(names, ["i7-codex-builder", "i7-claude-review-spec", "i7-claude-review-standards", "i7-claude-tester"])
        self.assertEqual(r.ctx["pr"], 12)

    def test_snapshot_failure_at_gate_stage_stops_as_unrecoverable(self):
        class BrokenSnapshotIO(FakeIO):
            def pr_snapshot(self, pr):
                self.calls.append(("snapshot", pr))
                raise lead_io.GhError("gh api repos/o/r/compare/a...b 失敗：" + '{"url":"https://api.github.com/x","html_url":')

        r, d, cmds = make(self.tmp, drive=self.happy_drive(), io=BrokenSnapshotIO())
        res = r.verify(7)
        self.assertEqual(res["reason"], "unrecoverable")
        self.assertIn("PR #12", res["blocker"])
        self.assertIn("GhError", res["blocker"])
        names = [c[c.index("--name") + 1] for c in d.calls]
        self.assertEqual(names, ["i7-codex-builder"])

    def test_accounts_and_cwd_per_role(self):
        r, d, cmds = make(self.tmp, drive=self.happy_drive())
        r.verify(7)
        by = {c[c.index("--name") + 1]: c for c in d.calls}
        def val(c, flag):
            return c[c.index(flag) + 1]
        self.assertEqual(val(by["i7-codex-builder"], "--gh-user"), "bld")
        self.assertEqual(val(by["i7-codex-builder"], "--kind"), "codex")
        self.assertEqual(val(by["i7-codex-builder"], "--model"), "m1")
        self.assertEqual(val(by["i7-claude-review-spec"], "--gh-user"), "rev")
        self.assertEqual(val(by["i7-claude-review-spec"], "--effort"), "high")
        self.assertEqual(val(by["i7-claude-tester"], "--gh-user"), "tst")
        self.assertEqual(val(by["i7-codex-builder"], "--tab"), "i7")
        self.assertTrue(val(by["i7-codex-builder"], "--cwd").endswith("worktree/7/demo"))

    def test_worktree_created_before_builder(self):
        r, d, cmds = make(self.tmp, drive=self.happy_drive())
        r.verify(7)
        self.assertTrue(any("worktree-add.sh" in " ".join(c) and "feat/7-demo" in " ".join(c) for c in cmds))

    def test_no_tester_account_skips_tester(self):
        res_ = json.loads(json.dumps(RESOLVED))
        del res_["accounts"]["tester"]
        r, d, _ = make(self.tmp, drive=self.happy_drive(), resolved=res_)
        r.verify(7)
        names = [c[c.index("--name") + 1] for c in d.calls]
        self.assertNotIn("i7-claude-tester", names)

    def test_missing_seams_escalates_decision_before_builder(self):
        r, d, _ = make(self.tmp, drive=self.happy_drive(), io=FakeIO(body="沒有欄位"))
        res = r.verify(7)
        self.assertEqual(res["decision"]["kind"], "seam_change")
        self.assertEqual(d.calls, [])

    def test_no_behavior_skips_seam_gate(self):
        r, d, _ = make(self.tmp, drive=self.happy_drive(), io=FakeIO(body="只改文件"), no_behavior=True)
        res = r.verify(7)
        self.assertEqual(res["review"], "pass")

    def test_builder_gaps_returns_feedback_without_review(self):
        d = FakeDrive()
        d.on("builder", ok(dict(GOOD_BUILD, evidence=dict(GOOD_EVIDENCE, red=False))))
        r, d, _ = make(self.tmp, drive=d)
        res = r.verify(7)
        self.assertEqual(res["review"], "return")
        self.assertFalse(res["gates_ok"])
        self.assertIn("紅燈", res["feedback"])
        self.assertEqual(len(d.calls), 1)

    def test_builder_blocked_real_is_blocker(self):
        d = FakeDrive()
        d.on("builder", ok(dict(GOOD_BUILD, status="blocked_real", blockers=["缺權限"])))
        r, d, _ = make(self.tmp, drive=d)
        res = r.verify(7)
        self.assertIn("缺權限", res["blocker"])

    def test_driver_blocked_raises_waiting_with_screen(self):
        d = FakeDrive()
        d.on("builder", (3, {"status": "blocked", "screen": "Trust this folder?"}))
        r, d, _ = make(self.tmp, drive=d)
        with self.assertRaises(lead_run.Waiting) as cm:
            r.verify(7)
        self.assertEqual(cm.exception.reason, "blocked")
        self.assertIn("Trust this folder", cm.exception.detail)

    def test_driver_running_raises_waiting(self):
        d = FakeDrive()
        d.on("builder", (5, {"status": "running", "agent_status": "working"}))
        r, d, _ = make(self.tmp, drive=d)
        with self.assertRaises(lead_run.Waiting) as cm:
            r.verify(7)
        self.assertEqual(cm.exception.reason, "running")

    def test_driver_failed_is_blocker(self):
        d = FakeDrive()
        d.on("builder", (4, {"status": "failed", "error": "agent 已不存在"}))
        r, d, _ = make(self.tmp, drive=d)
        res = r.verify(7)
        self.assertIn("agent 已不存在", res["blocker"])

    def test_gate_failure_returns_with_gate_names(self):
        bad = dict(SNAP, body="沒有證據也沒有 Closes")
        d = self.happy_drive()
        r, d, _ = make(self.tmp, drive=d, io=FakeIO(snap=bad))
        res = r.verify(7)
        self.assertFalse(res["gates_ok"])
        self.assertEqual(res["review"], "return")
        self.assertTrue(res["feedback"])

    def test_review_major_returns_feedback(self):
        d = self.happy_drive()
        sha = "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678"
        f = {"file": "x.py", "issue": "邏輯錯", "fix": "改", "severity": "blocker",
             "repro": {"command": "python3 -I x.py", "output": "AssertionError", "sha": sha[:7]}}
        d.on("review-spec", ok(finding("spec", [f])))
        snap = dict(SNAP, commits=[{"sha": sha, "subject": "docs(x): 說明（#7）", "body": "",
                                    "files": [{"path": "docs/a.md", "additions": 1, "deletions": 0}]}])
        r, d, _ = make(self.tmp, drive=d, io=FakeIO(snap=snap))
        res = r.verify(7)
        self.assertEqual(res["review"], "return")
        self.assertIn("邏輯錯", res["feedback"])

    def test_second_verify_does_not_rerun_builder(self):
        r, d, _ = make(self.tmp, drive=self.happy_drive())
        r.verify(7)
        n = len(d.calls)
        r.verify(7)
        names = [c[c.index("--name") + 1] for c in d.calls[n:]]
        self.assertNotIn("i7-codex-builder", names)

    def test_review_tasks_change_each_round(self):
        r, d, _ = make(self.tmp, drive=self.happy_drive())
        r.verify(7)
        r.verify(7)
        t1, t2 = d.tasks["i7-claude-review-spec"], d.tasks["i7-claude-review-spec-r2"]
        self.assertEqual((len(t1), len(t2)), (1, 1))
        self.assertNotEqual(t1[0], t2[0])


class FixTest(unittest.TestCase):
    def setUp(self):
        self.tmp = _paths.tmpdir()

    def test_fix_drives_builder_with_feedback_and_requirements(self):
        d = FakeDrive()
        d.on("builder", ok(GOOD_BUILD))
        r, d, _ = make(self.tmp, drive=d)
        r.ctx["pr"] = 12
        r.fix(7, "1. [major] a.py: 壞了 → 修")
        t = d.tasks["i7-codex-builder"][0]
        self.assertIn("a.py: 壞了", t)
        self.assertIn("Commit 對照表", t)
        self.assertIn("本機", t)

    def test_fix_with_gaps_is_reported_back(self):
        d = FakeDrive()
        d.on("builder", ok(dict(GOOD_BUILD, evidence=dict(GOOD_EVIDENCE, green=False))))
        r, d, _ = make(self.tmp, drive=d)
        r.ctx["pr"] = 12
        r.fix(7, "x")
        self.assertTrue(r.ctx["pending_feedback"])
        res = r.verify(7)
        self.assertEqual(res["review"], "return")
        self.assertIn("綠燈", res["feedback"])


class BuilderTaskTest(unittest.TestCase):
    def test_task_contains_required_rules(self):
        tmp = _paths.tmpdir()
        d = FakeDrive()
        d.on("builder", ok(GOOD_BUILD))
        d.on("review-spec", ok(finding("spec")))
        d.on("review-standards", ok(finding("standards")))
        d.on("tester", ok(finding("tester")))
        r, d, _ = make(tmp, drive=d)
        r.verify(7)
        t = d.tasks["i7-codex-builder"][0]
        for needle in ("#7", "feat/7-demo", "Red:", "Commit 對照表", "介面X", "push_branch.py", "agent", "Closes #7"):
            self.assertIn(needle, t)


class CleanerTest(unittest.TestCase):
    def test_cleanup_runs_cleanup_py_and_posts_comment(self):
        tmp = _paths.tmpdir()
        io = FakeIO()
        r, d, cmds = make(tmp, io=io)
        r.ctx["pr"] = 12

        def sh(argv, timeout=None):
            cmds.append(list(argv))
            if "cleanup.py" in " ".join(argv):
                out = argv[argv.index("--comment-out") + 1]
                with open(out, "w", encoding="utf-8") as f:
                    f.write("清理留言內容")
            return 0, ""
        r.sh = sh
        r.cleanup(7)
        c = [c for c in cmds if "cleanup.py" in " ".join(c)][0]
        self.assertIn("--execute", c)
        self.assertEqual(c[c.index("--pr") + 1], "12")
        self.assertEqual(c[c.index("--gh-user") + 1], "lead-acct")
        self.assertEqual(c[c.index("--branch") + 1], "feat/7-demo")
        self.assertIn(("comment", 7), io.calls)

    def test_cleanup_without_pr_raises(self):
        r, d, _ = make(_paths.tmpdir())
        with self.assertRaises(RuntimeError):
            r.cleanup(7)


class SnapshotTest(unittest.TestCase):
    def test_pr_snapshot_assembles_from_gh(self):
        calls = []

        class G:
            def gh(self, *a):
                calls.append(a)
                if a[:2] in (("pr", "view"), ("api", "graphql")):
                    return snapshot_reply(a, {"title": "T", "body": "B", "comments": [{"body": "c"}],
                                       "commits": [{"oid": "abc", "messageHeadline": "feat: x", "messageBody": "本文"}],
                                       "files": [{"path": "a.py", "additions": 1, "deletions": 0}]})
                return json.dumps({"commit": {"message": "feat: x\n\n本文"},
                                   "files": [{"filename": "a.py", "additions": 1, "deletions": 0}]})
        snap = lead_run.fetch_snapshot(G(), "o/r", 12)
        self.assertEqual(snap["title"], "T")
        self.assertEqual(snap["commits"][0]["subject"], "feat: x")
        self.assertEqual(snap["commits"][0]["body"], "本文")
        self.assertEqual(snap["commits"][0]["files"][0]["path"], "a.py")
        self.assertEqual(snap["comments"], [{"body": "c", "author": None}])


class MainTest(unittest.TestCase):
    def write_cfg(self, tmp):
        p = os.path.join(tmp, "c.toml")
        with open(p, "w", encoding="utf-8") as f:
            f.write('[roles]\ncoding="codex"\nsupervise="claude"\nreview="claude"\ntriage="claude"\nresearch="agy"\n'
                    '[workspace]\ndefault_branch="main"\n'
                    '[forge]\nrepo="o/r"\n[forge.accounts]\nadmin="adm"\nlead="lead-acct"\nbuilder="bld"\ntest_writer="tw"\nacceptance="acc"\nfinal_reviewer="fin"\nreviewer="rev"\n')
        return p

    def test_missing_args_exit_1(self):
        with self.assertRaises(SystemExit) as cm:
            lead_run.main(["--issue", "7"])
        self.assertNotEqual(cm.exception.code, 0)

    def test_dry_run_prints_plan_and_runs_nothing(self):
        tmp = _paths.tmpdir()
        cfg = self.write_cfg(tmp)
        import io as _io
        from contextlib import redirect_stdout
        buf = _io.StringIO()
        with redirect_stdout(buf):
            complete_marker(tmp + "/p_ws")
            rc = lead_run.main(["--config", cfg, "--issue", "7", "--slug", "demo", "--ws", tmp + "/p_ws",
                                "--cwd", tmp, "--dry-run"])
        self.assertEqual(rc, 0)
        plan = json.loads(buf.getvalue())
        self.assertTrue(plan["dry_run"])
        self.assertEqual(plan["branch"], "feat/7-demo")
        self.assertEqual([s["name"] for s in plan["steps"]][:3],
                         ["i7-codex-test-writer", "i7-claude-test-writer-r2", "i7-codex-builder"])
        self.assertEqual(plan["lead"], "lead-acct")

    def test_dry_run_expands_tilde_in_worktree_path(self):
        import io
        from contextlib import redirect_stdout
        from unittest.mock import patch

        home = _paths.tmpdir()
        cfg = self.write_cfg(home)
        ws = os.path.join(home, "p_ws")
        complete_marker(ws, home=home)
        buf = io.StringIO()
        with patch.dict(os.environ, HOME=home), redirect_stdout(buf):
            rc = lead_run.main(["--config", cfg, "--issue", "7", "--slug", "demo",
                                "--ws", "~/p_ws", "--cwd", home, "--dry-run"])
        self.assertEqual(rc, 0, buf.getvalue())
        self.assertEqual(json.loads(buf.getvalue())["worktree"], os.path.join(ws, "worktree", "7", "demo"))

    def test_dry_run_reads_workspace_settings_through_tilde(self):
        import io
        from contextlib import redirect_stdout
        from unittest.mock import patch

        home = _paths.tmpdir()
        cfg = self.write_cfg(home)
        ws = os.path.join(home, "p_ws")
        complete_marker(ws, home=home)
        settings = os.path.join(ws, ".herdr-tracks", "settings")
        os.makedirs(settings, exist_ok=True)
        with open(os.path.join(settings, "issue_lint_since.json"), "w", encoding="utf-8") as f:
            json.dump({"key": "issue_lint_since", "value": "9"}, f)
        buf = io.StringIO()
        with patch.dict(os.environ, HOME=home), redirect_stdout(buf):
            rc = lead_run.main(["--config", cfg, "--issue", "7", "--slug", "demo",
                                "--ws", "~/p_ws", "--cwd", home, "--dry-run"])
        self.assertEqual(rc, 0, buf.getvalue())
        lint = json.loads(buf.getvalue())["issue_lint"]
        self.assertEqual((lint["since"], lint["exempt"]), (9, True))

    def test_bad_slug_exit_1(self):
        tmp = _paths.tmpdir()
        cfg = self.write_cfg(tmp)
        rc = lead_run.main(["--config", cfg, "--issue", "7", "--slug", "Bad Slug", "--ws", tmp, "--cwd", tmp, "--dry-run"])
        self.assertEqual(rc, 1)

    def test_separation_violation_exit_1(self):
        tmp = _paths.tmpdir()
        p = os.path.join(tmp, "c.toml")
        with open(p, "w", encoding="utf-8") as f:
            f.write('[roles]\ncoding="codex"\nsupervise="claude"\nreview="claude"\ntriage="claude"\nresearch="agy"\n'
                    '[forge]\nrepo="o/r"\n[forge.accounts]\nadmin="adm"\nlead="x"\nbuilder="x"\nreviewer="rev"\n')
        complete_marker(tmp)
        rc = lead_run.main(["--config", p, "--issue", "7", "--slug", "demo", "--ws", tmp, "--cwd", tmp, "--dry-run"])
        self.assertEqual(rc, 1)


class BaseResolveTest(unittest.TestCase):
    CFG = ('[roles]\ncoding="codex"\nsupervise="claude"\nreview="claude"\ntriage="claude"\nresearch="agy"\n'
           '%s[forge]\nrepo="o/r"\n[forge.accounts]\nadmin="adm"\nlead="lead-acct"\nbuilder="bld"\ntest_writer="tw"\nacceptance="acc"\nfinal_reviewer="fin"\nreviewer="rev"\n')

    def go(self, extra_ws, extra_args=(), run=None):
        import io as _io
        from contextlib import redirect_stdout
        tmp = _paths.tmpdir()
        p = os.path.join(tmp, "c.toml")
        with open(p, "w", encoding="utf-8") as f:
            f.write(self.CFG % extra_ws)
        buf = _io.StringIO()
        with redirect_stdout(buf):
            complete_marker(tmp + "/p_ws")
            rc = lead_run.main(["--config", p, "--issue", "7", "--slug", "demo", "--ws", tmp + "/p_ws", "--cwd", tmp,
                                "--dry-run", *extra_args], run=run)
        return rc, json.loads(buf.getvalue())

    def test_config_default_branch_wins_without_calling_gh(self):
        calls = []
        rc, out = self.go('[workspace]\ndefault_branch="agent"\n', run=lambda *a, **k: calls.append(a) or (0, "x", ""))
        self.assertEqual(rc, 0)
        self.assertEqual(out["base"], "agent")
        self.assertEqual(calls, [])

    def test_gh_lookup_when_not_in_config(self):
        import tomllib
        calls = []

        def run(cmd, timeout=15, env=None):
            calls.append(cmd)
            if cmd[:3] == ["gh", "auth", "token"]:
                return 0, "tok", ""
            return 0, "agent", ""
        self.assertEqual(lead_run.resolve_base(None, tomllib.loads(self.CFG % ""), run), "agent")
        self.assertEqual([c[:3] for c in calls], [["gh", "auth", "token"], ["gh", "repo", "view"]])

    def test_unresolvable_is_error_not_guess(self):
        from unittest import mock
        import use_check
        import io as _io
        from contextlib import redirect_stdout
        tmp = _paths.tmpdir()
        home = os.path.join(tmp, "home")
        os.makedirs(home)
        with open(os.path.join(home, ".claude.json"), "w", encoding="utf-8") as f:
            f.write("{bad")
        p = os.path.join(tmp, "c.toml")
        with open(p, "w", encoding="utf-8") as f:
            f.write(self.CFG % "")
        buf = _io.StringIO()
        with redirect_stdout(buf), mock.patch.object(use_check, "gh_logged_in", lambda acct, host: True):
            complete_marker(tmp + "/p_ws")
            rc = lead_run.main(["--config", p, "--issue", "7", "--slug", "demo", "--ws", tmp + "/p_ws", "--cwd", tmp],
                               run=lambda *a, **k: (1, "", "boom"), home=home)
        out = json.loads(buf.getvalue())
        self.assertEqual(rc, 1)
        self.assertIn("預設分支", out["error"])
        self.assertIn("--base", out["error"])

    def test_explicit_base_overrides_and_skips_lookup(self):
        calls = []
        rc, out = self.go('[workspace]\ndefault_branch="agent"\n', ("--base", "release"),
                          run=lambda *a, **k: calls.append(a) or (0, "x", ""))
        self.assertEqual(rc, 0)
        self.assertEqual(out["base"], "release")
        self.assertEqual(calls, [])


class ExitCodeTest(unittest.TestCase):
    def test_codes(self):
        self.assertEqual(lead_run.exit_code("done"), 0)
        self.assertEqual(lead_run.exit_code("blocked"), 2)
        self.assertEqual(lead_run.exit_code("needs-decision"), 3)


class LeadPromptCommandTest(unittest.TestCase):
    def test_prompt_with_command(self):
        p = lead.prompt(7, "/c.toml", cmd="python3 -I /t/lead_run.py --config /c.toml --issue 7 --slug demo")
        self.assertIn("lead_run.py", p)
        self.assertIn("結束碼", p)

    def test_prompt_default_unchanged(self):
        self.assertNotIn("lead_run.py", lead.prompt(7, "/c.toml"))


if __name__ == "__main__":
    unittest.main()
