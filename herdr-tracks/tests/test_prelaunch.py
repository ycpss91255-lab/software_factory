import io
import shutil
import subprocess
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

import _paths  # noqa: F401
import coordinator
import lead_run
import test_first_dispatch as fixtures
from test_expand import abandon_notice
from init_helpers import fake_gh_cli, topic_record


def setUpModule():
    fake_gh_cli()


class Prelaunch(unittest.TestCase):
    def setUp(self):
        self.team = fixtures.FirstDispatch()
        self.team.setUp()
        self.addCleanup(self.team.doCleanups)
        self.state = self.team.ws / ".box/coord/state.json"
        self.state.parent.mkdir(parents=True, exist_ok=True)
        self.record_topic()

    def record_topic(self):
        topic_record(self.team.ws, body=fixtures.ISSUE, comments=self.team.comments)

    def call(self, command, *args):
        if command == "dispatch":
            self.record_topic()
        buf = io.StringIO()
        with redirect_stdout(buf), redirect_stderr(buf), patch("subprocess.run", self.team.command):
            if command == "lead":
                try:
                    rc = lead_run.main(list(args), home=self.team.home)
                except KeyboardInterrupt:
                    self.fail(f"未拒絕就啟動 agent {self.team.effects}")
            else:
                rc = coordinator.main([command, *args, "--state", str(self.state)], launcher=self.team.launch,
                                      run=lambda argv: (0, '{"result":{"agents":[],"tabs":[],"panes":[]}}'))
        return rc, buf.getvalue()

    def test_failed_preflight_blocks_dispatch(self):
        self.team.offline = True
        rc, out = self.call("dispatch", *self.team.args)
        self.assertNotEqual(rc, 0, out)
        self.assertFalse(self.team.effects)
        self.assertRegex(out, "herdr|preflight|預檢")

    def test_dispatch_requires_matching_preview(self):
        rc, preview = self.call("lead", *self.team.args, "--base", "other", "--dry-run")
        self.assertEqual(rc, 0, preview)
        self.assertIn("other", preview)
        rc, out = self.call("dispatch", *self.team.args, "--base", "agent")
        if rc == 0:
            self.assertIn("fix/7-demo", out)
            self.assertRegex(out, r'"base"\s*:\s*"agent"')
            self.assertIn("dry_run", out)
        else:
            self.assertFalse(self.team.effects)
            self.assertIn("--dry-run", out)

    def test_preview_alone_cannot_start_team(self):
        rc, out = self.call("lead", *self.team.args, "--dry-run")
        self.assertEqual(rc, 0, out)
        rc, out = self.call("lead", *self.team.args)
        self.assertNotEqual(rc, 0, out)
        self.assertFalse(self.team.effects)
        self.assertIn("dispatch", out)

    def dispatch(self):
        rc, out = self.call("lead", *self.team.args, "--dry-run")
        self.assertEqual(rc, 0, out)
        rc, out = self.call("dispatch", *self.team.args)
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.team.effects, ["launch"])
        self.team.effects.clear()

    def test_changed_rerun_parameters(self):
        self.dispatch()
        rc, out = self.call("lead", *self.team.args, "--base", "other")
        self.assertNotEqual(rc, 0, out)
        self.assertFalse(self.team.effects)
        self.assertRegex(out, "base|dispatch|派工")

    def test_alternate_state_is_rejected(self):
        self.dispatch()
        self.state = self.team.src / "state.json"
        for cmd, args in (("dispatch", self.team.args), ("status", ["--ws", str(self.team.ws)])):
            with self.subTest(command=cmd):
                rc, out = self.call(cmd, *args)
                self.assertNotEqual(rc, 0, out)
                self.assertIn(".box/coord/state.json", out)
                self.assertFalse(self.state.exists())

    def test_status_with_dot_ws_only_accepts_workspace_root(self):
        tree = self.team.ws / "worktree/7/demo"
        for cwd in (self.team.ws, self.team.src, tree):
            with self.subTest(directory=str(cwd.relative_to(self.team.ws))):
                (cwd / ".box/coord").mkdir(parents=True, exist_ok=True)
                result = subprocess.run(
                    [sys.executable, "-I", coordinator.__file__, "status",
                     "--ws", ".", "--state", ".box/coord/state.json"],
                    cwd=cwd, capture_output=True, text=True,
                )
                output = result.stdout + result.stderr
                if cwd == self.team.ws:
                    self.assertEqual(result.returncode, 0, output)
                else:
                    self.assertNotEqual(result.returncode, 0, output)
                    self.assertIn(".box/coord/state.json", output)
                    self.assertFalse((cwd / ".box/coord/state.json").exists())

    def test_state_in_src_subdirectory_is_rejected(self):
        nested = self.team.src / "docs"
        (nested / ".box/coord").mkdir(parents=True)
        for ws in (".", str(nested)):
            with self.subTest(ws="relative" if ws == "." else "absolute"):
                result = subprocess.run(
                    [sys.executable, "-I", coordinator.__file__, "status",
                     "--ws", ws, "--state", ".box/coord/state.json"],
                    cwd=nested, capture_output=True, text=True,
                )
                output = result.stdout + result.stderr
                self.assertNotEqual(result.returncode, 0, output)
                self.assertIn(".box/coord/state.json", output)
                self.assertFalse((nested / ".box/coord/state.json").exists())

    def test_sweep_requires_abandonment_record(self):
        self.dispatch()
        rc, out = self.call("sweep", "--done", "7", "--close", "--ws", str(self.team.ws))
        self.assertNotEqual(rc, 0, out)
        self.assertRegex(out, "記錄|紀錄|留言|abandon|comment")
        rc, status = self.call("status", "--ws", str(self.team.ws))
        self.assertEqual(rc, 0, status)
        self.assertIn("| #7 | 進行中 |", status)

    def test_handoff_does_not_authorize_unrelated_closed_pr(self):
        self.team.handoff("tester", "test", None)
        self.team.prs = [fixtures.pr(2824, "CLOSED", self.team.branch, body="Closes #99")]
        rc, out = self.call("dispatch", *self.team.args)
        self.assertNotEqual(rc, 0, out)
        self.assertFalse(self.team.effects)
        self.assertIn("2824", out)
        self.assertRegex(out, "--ignore-pr|--slug")

    def test_legacy_resume_still_requires_preflight(self):
        self.team.in_src("worktree", "add", "-q", "-b", self.team.branch,
                         str(self.team.ws / "worktree/7/demo"))
        self.team.handoff("tester", "test", None)
        self.team.offline = True
        rc, out = self.call("lead", *self.team.args)
        self.assertNotEqual(rc, 0, out)
        self.assertFalse(self.team.effects)
        self.assertRegex(out, "herdr|preflight|預檢")

    def test_plan_is_visible_before_launch_without_preview(self):
        shown = []
        launch = self.team.launch

        def record(*args, **kwargs):
            shown.append(sys.stdout.getvalue())
            return launch(*args, **kwargs)

        self.team.launch = record
        rc, out = self.call("dispatch", *self.team.args)
        if rc == 0:
            self.assertRegex(shown[0], r'"dry_run"\s*:\s*true')
            self.assertIn("fix/7-demo", shown[0])
        else:
            self.assertFalse(self.team.effects)
            self.assertIn("--dry-run", out)

    def lead_effects(self, *args):
        self.team.effects.clear()
        with redirect_stdout(io.StringIO()) as out, redirect_stderr(out), patch("subprocess.run", self.team.command):
            try:
                rc = lead_run.main([*self.team.args, *args], home=self.team.home)
            except KeyboardInterrupt:
                rc = 130
        return rc, out.getvalue(), list(self.team.effects)

    def test_direct_launch_needs_dispatch_but_running_workspace_continues(self):
        rc, out, effects = self.lead_effects()
        with self.subTest(workspace="new"):
            self.assertEqual(effects, [])
            self.assertNotIn(rc, (0, 130), out)
            self.assertIn("dispatch", out)
        running = fixtures.FirstDispatch()
        running.setUp()
        self.addCleanup(running.doCleanups)
        running.in_src("worktree", "add", "-q", "-b", running.branch, str(running.ws / "worktree/7/demo"))
        running.handoff("tester", "test", None)
        self.team = running
        with self.subTest(workspace="running"):
            rc, out, effects = self.lead_effects()
            self.assertEqual(effects, ["agent"], out)

    def test_every_dispatched_option_is_kept_on_rerun(self):
        other = self.team.ws / "other.toml"
        other.write_bytes((self.team.ws / "c.toml").read_bytes())
        self.dispatch()
        rc, out, effects = self.lead_effects("--decision", "依原驗收條件繼續")
        self.assertIn("agent", effects, out)
        rc, out = self.call("dispatch", *self.team.args)
        self.assertEqual(rc, 0, out)
        for change in (["--slug", "again"], ["--branch-type", "feat"], ["--base", "other"], ["--no-behavior"],
                       ["--cwd", str(self.team.src)], ["--config", str(other)]):
            with self.subTest(change=change, entry="dispatch"):
                self.team.effects.clear()
                rc, out = self.call("dispatch", *self.team.args, *change)
                self.assertEqual(self.team.effects, [], out)
                self.assertNotEqual(rc, 0, out)
            with self.subTest(change=change, entry="lead_run"):
                rc, out, effects = self.lead_effects(*change)
                self.assertEqual(effects, [], out)
                self.assertNotIn(rc, (0, 130), out)

    def batch(self):
        self.record_topic()
        args = [*self.team.args]
        at = args.index("--issue")
        args[at:at + 4] = ["--issues", "7:demo"]
        with redirect_stdout(io.StringIO()) as out, redirect_stderr(out), patch("subprocess.run", self.team.command):
            rc = coordinator.main(["dispatch", *args, "--state", str(self.state)], launcher=self.team.launch,
                                  run=lambda argv: (0, '{"result":{"agents":[],"tabs":[],"panes":[]}}'),
                                  resources=lambda *a, **kw: {"slots": 8, "source": "test"})
        return rc, out.getvalue()

    def test_only_shared_state_file_is_accepted(self):
        shared = self.state
        for path in (self.team.ws / ".box/other.json", self.team.ws / "state.json"):
            with self.subTest(path=path.name):
                self.state = path
                self.team.effects.clear()
                rc, out = self.call("dispatch", *self.team.args)
                self.assertNotEqual(rc, 0, out)
                self.assertEqual(self.team.effects, [], out)
                self.assertIn(".box/coord/state.json", out)
                self.assertFalse(path.exists())
        self.state = shared
        self.team.effects.clear()
        rc, out = self.batch()
        self.assertEqual((rc, self.team.effects), (0, ["launch"]), out)
        moved = self.team.ws / ".box/moved"
        shutil.copytree(shared.parent, moved)
        self.state = moved / "state.json"
        with self.subTest(command="expand"):
            rc, out = self.call("expand")
            self.assertNotEqual(rc, 0, out)
            self.assertIn(".box/coord/state.json", out)

    def test_sweep_needs_abandonment_or_completion_record(self):
        self.dispatch()
        close = ("sweep", "--done", "7", "--close", "--ws", str(self.team.ws))
        notice = abandon_notice(7, "改由 #8 處理")
        final = fixtures._comment(fixtures._block("supervisor", "report", pr=None))
        before = self.state.read_bytes()
        for name, body, closed in (("unrelated", "進度更新：仍在實作", False),
                                   ("other issue", abandon_notice(8), False),
                                   ("other author", notice, False),
                                   ("missing reason", notice.replace("原因：改由 #8 處理", ""), False),
                                   ("missing marker", notice.replace("abandon:", "other:"), False),
                                   ("abandoned", notice, True),
                                   ("finished", final, True)):
            with self.subTest(record=name):
                self.state.write_bytes(before)
                author = "bld" if name == "other author" else "lead-acct"
                self.team.comments = [{"author": {"login": author}, "body": body}]
                rc, out = self.call(*close)
                self.assertEqual(rc == 0, closed, out)
                rc, status = self.call("status", "--ws", str(self.team.ws))
                self.assertIn("| #7 | 完成 |" if closed else "| #7 | 進行中 |", status)

    def test_failed_preflight_blocks_batch_dispatch(self):
        self.team.offline = True
        rc, out = self.batch()
        self.assertNotEqual(rc, 0, out)
        self.assertEqual(self.team.effects, [], out)
        self.assertRegex(out, "restart herdr|offline")

    def keep_comments(self, cleanup_error=None):
        external = self.team.external

        def run(argv, **kwargs):
            cmd = list(map(str, argv))
            if cleanup_error and any(arg.endswith("cleanup.py") for arg in cmd):
                return subprocess.CompletedProcess(argv, 1, "", cleanup_error)
            if cmd[:3] == ["gh", "pr", "view"]:
                return subprocess.CompletedProcess(argv, 0, '{"state": "CLOSED"}', "")
            if cmd[:3] == ["gh", "issue", "comment"]:
                self.team.comments = [*self.team.comments, {"author": {"login": "lead-acct"}, "body": kwargs["input"]}]
            return external(argv, **kwargs)

        self.team.external = run

    def test_abandonment_recorded_before_failed_cleanup_can_be_closed(self):
        self.dispatch()
        self.keep_comments(cleanup_error="unpushed commits")
        rc, out, _ = self.lead_effects("--abandon", "改由 #8 處理")
        self.assertNotEqual(rc, 0, out)
        self.assertIn("原因：改由 #8 處理", self.team.comments[0]["body"])
        rc, out = self.call("sweep", "--done", "7", "--close", "--ws", str(self.team.ws))
        self.assertEqual(rc, 0, out)
        rc, status = self.call("status", "--ws", str(self.team.ws))
        self.assertIn("| #7 | 完成 |", status)

    def test_failed_launch_can_be_closed_once_recorded(self):
        with patch.object(self.team, "launch", side_effect=RuntimeError("agent_not_ready")):
            rc, out = self.call("dispatch", *self.team.args)
        self.assertNotEqual(rc, 0, out)
        close = ("sweep", "--done", "7", "--close", "--ws", str(self.team.ws))
        with self.subTest(record="none"):
            rc, out = self.call(*close)
            self.assertNotEqual(rc, 0, out)
            self.assertIn("--abandon", out)
        self.team.handoff("supervisor", "report", None)
        self.team.comments[0]["author"]["login"] = "lead-acct"
        with self.subTest(record="finished"):
            rc, out = self.call(*close)
            self.assertEqual(rc, 0, out)
            rc, status = self.call("status", "--ws", str(self.team.ws))
            self.assertIn("| #7 | 完成 |", status)

    def test_sandbox_blocked_dispatch_can_be_closed_once_recorded(self):
        config = self.team.ws / "c.toml"
        config.write_text(config.read_text(encoding="utf-8") +
                          '\n[sandbox]\nenabled = true\nbase_image = "proj:devel"\n', encoding="utf-8")
        external = self.team.external

        def run(argv, **kwargs):
            if str(argv[0]) == "docker":
                raise FileNotFoundError("docker")
            return external(argv, **kwargs)

        self.team.external = run
        rc, out = self.call("dispatch", *self.team.args)
        self.assertNotEqual(rc, 0, out)
        self.assertIn("sandbox-preflight-failed", out)
        self.assertEqual(self.team.effects, [], out)
        close = ("sweep", "--done", "7", "--close", "--ws", str(self.team.ws))
        with self.subTest(record="none"):
            rc, out = self.call(*close)
            self.assertNotEqual(rc, 0, out)
            self.assertIn("--abandon", out)
        self.team.comments = [{"author": {"login": "lead-acct"}, "body": abandon_notice(7)}]
        with self.subTest(record="abandoned"):
            rc, out = self.call(*close)
            self.assertEqual(rc, 0, out)
            rc, status = self.call("status", "--ws", str(self.team.ws))
            self.assertEqual(rc, 0, status)
            self.assertIn("| #7 | 完成 |", status)

    def test_following_ignore_pr_hint_unblocks_dispatch(self):
        self.keep_comments()
        self.team.prs = [fixtures.pr(2824, "CLOSED", self.team.branch)]
        rc, out = self.call("dispatch", *self.team.args)
        self.assertNotEqual(rc, 0, out)
        self.assertIn("--ignore-pr", out)
        rc, hinted, effects = self.lead_effects("--ignore-pr", "2824")
        self.assertNotIn("agent", effects, hinted)
        self.team.effects.clear()
        rc, out = self.call("dispatch", *self.team.args)
        self.assertEqual((rc, self.team.effects), (0, ["launch"]), hinted + out)

    def rerun_is_refused(self, *change):
        self.dispatch()
        rc, out, effects = self.lead_effects(*change)
        self.assertEqual(effects, [], out)
        self.assertNotIn(rc, (0, 130), out)

    def test_rerun_keeps_dispatched_box(self):
        self.rerun_is_refused("--box", str(self.team.ws / "other"))
        rc, out, effects = self.lead_effects("--box", str(self.team.ws / ".box"))
        self.assertIn("agent", effects, out)

    def test_rerun_keeps_dispatched_test_host(self):
        self.rerun_is_refused("--test-host", "other")
        rc, out, effects = self.lead_effects()
        self.assertIn("agent", effects, out)
