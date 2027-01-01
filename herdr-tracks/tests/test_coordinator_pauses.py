from unittest.mock import patch as patch_environment
import json

import _paths  # noqa: F401
from init_helpers import fake_gh_login
from test_expand import Env, host, issue


def setUpModule():
    fake_gh_login()


class PauseTest(Env):
    def call(self, *argv):
        from unittest.mock import patch

        sample = host("local", self.CAP, local=True, cpu_busy_pct=10, mem_available_pct=60)
        with patch("resources.collect", return_value={"hosts": [sample]}):
            return super().call(*argv)

    resources = None

    def test_missing_state_directory_returns_json_error(self):
        import subprocess
        import sys
        from pathlib import Path
        import coordinator

        directory = Path(self.tmp) / "missing"
        for args in (("pause", "--queue", "--reason", "等待", "--basis", "#863"),
                     ("resume", "--queue"), ("pauses",)):
            with self.subTest(command=args[0]):
                result = subprocess.run(
                    [sys.executable, "-I", coordinator.__file__, *args, "--state", str(directory / "state.json")],
                    capture_output=True, text=True)
                self.assertFalse(directory.exists())
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn("Traceback", result.stdout + result.stderr)
                self.assertTrue(json.loads(result.stdout)["error"])

    def concurrent_pause(self, batch):
        import subprocess
        import sys
        import coordinator

        self.enqueue("8" if batch else "7,8")
        self.CAP = 1
        launch = self.launcher
        children = []

        def during_launch(n, *args, **kwargs):
            child = subprocess.Popen(
                [sys.executable, "-I", coordinator.__file__, "pause", "--issue", "8",
                 "--reason", "等待核對", "--state", self.state],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            children.append(child)
            try:
                child.wait(timeout=1)
            except subprocess.TimeoutExpired:
                pass
            return launch(n, *args, **kwargs)

        self.launcher = during_launch
        try:
            rc, out, err = self.batch("7") if batch else self.call("expand", "--state", self.state)
            self.assertEqual(rc, 0, out + err)
            self.assertEqual(self.summary(out)["dispatched"], [7])
            self.assertEqual(len(children), 1)
            child = children[0]
            stdout, stderr = child.communicate(timeout=10)
            self.assertEqual(child.returncode, 0, stderr)
            json.loads(stdout)
        finally:
            for child in children:
                if child.poll() is None:
                    child.kill()
                child.communicate()
        self.CAP = 8
        self.listed("等待核對")
        self.assertEqual(self.command("expand", "--dry-run")["expand"]["ready"], [])
        self.command("resume", "--issue", "8")
        plan = self.command("expand", "--dry-run")["expand"]
        self.assertEqual(plan["ready"], [8])
        self.assertEqual(plan["skipped"], [])

    def test_concurrent_expand_preserves_pause(self):
        self.concurrent_pause(False)

    def test_concurrent_dispatch_preserves_pause(self):
        self.concurrent_pause(True)

    def test_watch_suppresses_and_recovers_pending_report(self):
        import io
        from contextlib import redirect_stdout
        import coordinator
        from test_coordinator_stuck import FakeGit, FakeHerdr, URL, WORK

        self.single()
        run = FakeHerdr({"i7-claude-lead": WORK})
        report = {}

        def poll(now, *args):
            out = io.StringIO()
            argv = ["watch", *args, "--once", "--state", self.state, "--ws", self.ws]
            with redirect_stdout(out):
                rc = coordinator.main(argv, run=run, now=now, git=FakeGit(), forge=lambda n: report)
            self.assertEqual(rc, 0, out.getvalue())
            return out.getvalue()

        stuck = ("--all", "--stuck")
        self.assertEqual(poll(100, *stuck), "")
        self.command("pause", "--issue", "7", "--reason", "等審查")
        self.assertEqual(poll(3700, *stuck), "")
        report.update(kind="needs-coordinator", handoff_url=URL)
        self.assertEqual(poll(3701, *stuck), "")
        direct = poll(3702, "--issue", "7")
        self.assertNotIn("#7 需 coordinator 決定", direct)
        self.assertNotIn(URL, direct)
        self.command("resume", "--issue", "7")
        self.assertIn(URL, poll(3703, "--issue", "7"))
        self.command("pause", "--issue", "7", "--reason", "等核對")
        report["handoff_url"] = URL + "0"
        self.assertEqual(poll(3704, *stuck), "")
        self.command("resume", "--issue", "7")
        self.assertIn(URL + "0", poll(3705, *stuck))
        self.assertEqual(poll(3706, *stuck), "")

    @patch_environment.dict("os.environ", HERDR_TRACKS_ROLE="dispatcher")
    def test_stop_tracks_queue_and_issue_pauses_independently(self):
        from unittest.mock import patch
        from test_coordinator_stop_hook import coordinator_stop

        sample = host("local", self.CAP, local=True, cpu_busy_pct=10, mem_available_pct=60)

        def stop():
            event = json.dumps({"hook_event_name": "Stop", "session_name": "coord-main"})
            with patch("coordinator._default_gh", return_value=self.gh), patch(
                "resources.collect", return_value={"hosts": [sample]}
            ):
                code, out, err = coordinator_stop.decide(event, ["--state", self.state])
            self.assertEqual((code, err), (0, ""))
            return json.loads(out)["reason"] if out else ""

        self.enqueue("8,9")
        self.assertIn("#8", stop())
        self.command("pause", "--issue", "8", "--reason", "等審查", "--basis", "#863")
        self.assertNotIn("#8", stop())
        self.assertIn("#9", stop())
        self.command("pause", "--queue", "--reason", "等資源", "--basis", "#842")
        self.listed("等審查", "等資源")
        self.assertEqual(stop(), "")
        self.command("resume", "--queue")
        self.listed("等審查")
        self.assertIn("#9", stop())
        self.assertNotIn("#8", stop())
        self.command("resume", "--issue", "8")
        self.listed()
        self.assertIn("#8", stop())

    def test_rejected_pause_leaves_records_unchanged(self):
        self.enqueue()
        self.listed()
        for args in (("--issue", "77", "--reason", "查無議題"),
                     ("--issue", "8", "--reason", "  "),
                     ("--queue", "--reason", " ", "--basis", "#863"),
                     ("--queue", "--reason", "等待核對"),
                     ("--queue", "--reason", "等待核對", "--basis", " ")):
            with self.subTest(args=args):
                try:
                    rc, out, err = self.call("pause", *args, "--state", self.state)
                except SystemExit as exc:
                    rc = exc.code
                self.assertNotEqual(rc, 0)
                self.listed()
                plan = self.command("expand", "--dry-run")["expand"]
                self.assertEqual(plan["ready"], [8])
                self.assertEqual(plan["deferred"] + plan["skipped"], [])

    def single(self):
        self.gh.issues[7] = issue(7)
        rc, out, err = self.call("dispatch", "--config", self.cfg, "--issue", "7", "--slug", "demo",
                                 "--ws", self.ws, "--cwd", self.tmp, "--state", self.state)
        self.assertEqual(rc, 0, out + err)

    def enqueue(self, spec="8"):
        self.gh.issues.update({n: issue(n) for n in (7, 8, 9)})
        self.CAP = 0
        rc, out, err = self.batch(spec)
        self.CAP = 8
        self.assertEqual(rc, 0, out + err)
        self.assertIn(8, [item["issue"] for item in self.summary(out)["deferred"]])

    def command(self, *args):
        try:
            rc, out, err = self.call(*args, "--state", self.state)
        except SystemExit as exc:
            self.fail(f"{args[0]} 指令解析失敗，結束碼 {exc.code}")
        self.assertEqual(rc, 0, out + err)
        return json.loads(out)

    def listed(self, *values):
        rows = self.command("pauses")
        self.assertIsInstance(rows, list)
        self.assertEqual(len(rows), len(values))
        for value in values:
            self.assertIn(value, json.dumps(rows, ensure_ascii=False))

    def test_state_only_pause_never_enqueues_issue(self):
        self.single()
        self.command("pause", "--issue", "7", "--reason", "等待核對")
        self.listed("等待核對")
        self.enqueue()
        self.listed("等待核對")
        self.command("resume", "--issue", "7")
        self.listed()
        rc, out, err = self.call("expand", "--state", self.state)
        self.assertEqual(rc, 0, out + err)
        plan = self.summary(out)
        self.assertEqual(plan["dispatched"], [8])
        self.assertEqual(plan["skipped"], [])
        self.assertEqual(plan["deferred"], [])

    def test_rejected_pause_keeps_existing_pauses(self):
        self.enqueue()
        self.command("pause", "--issue", "8", "--reason", "等審查")
        self.command("pause", "--queue", "--reason", "等資源", "--basis", "#842")
        before = self.command("pauses")
        self.listed("等審查", "等資源")
        for args in (("--issue", "77", "--reason", "查無議題"),
                     ("--issue", "8", "--reason", "  "),
                     ("--queue", "--reason", " ", "--basis", "#863"),
                     ("--queue", "--reason", "等待核對"),
                     ("--queue", "--reason", "等待核對", "--basis", " ")):
            with self.subTest(args=args):
                try:
                    rc, out, err = self.call("pause", *args, "--state", self.state)
                except SystemExit as exc:
                    rc = exc.code
                self.assertNotEqual(rc, 0)
                self.assertEqual(self.command("pauses"), before)

    def test_concurrent_expand_keeps_running_queue_and_resume_changes(self):
        import subprocess
        import sys
        import coordinator

        self.single()
        self.enqueue("8,9")
        self.command("pause", "--issue", "9", "--reason", "等核對")
        launch = self.launcher
        children = []

        def during_launch(n, *args, **kwargs):
            for action in (("pause", "--issue", "7", "--reason", "等審查"),
                           ("pause", "--queue", "--reason", "等資源", "--basis", "#842"),
                           ("resume", "--issue", "9")):
                children.append(subprocess.Popen(
                    [sys.executable, "-I", coordinator.__file__, *action, "--state", self.state],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True))
            for child in children:
                try:
                    child.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    pass
            return launch(n, *args, **kwargs)

        self.launcher = during_launch
        try:
            rc, out, err = self.call("expand", "--state", self.state)
            self.assertEqual(rc, 0, out + err)
            self.assertEqual(self.summary(out)["dispatched"], [8])
            self.assertEqual(len(children), 3)
            for child in children:
                stderr = child.communicate(timeout=10)[1]
                self.assertEqual(child.returncode, 0, stderr)
        finally:
            for child in children:
                if child.poll() is None:
                    child.kill()
                child.communicate()
        self.listed("等審查", "等資源")
        self.command("resume", "--queue")
        self.listed("等審查")
        plan = self.command("expand", "--dry-run")["expand"]
        self.assertEqual(plan["ready"], [9])
        self.assertEqual(plan["skipped"], [])

    def test_pauses_pair_each_issue_with_its_reason(self):
        self.single()
        self.enqueue()
        reasons = {7: "等審查", 8: "等核對"}
        for number, reason in reasons.items():
            self.command("pause", "--issue", str(number), "--reason", reason)
        self.listed(*reasons.values())
        rows = [json.dumps(row, ensure_ascii=False) for row in self.command("pauses")]
        for number, reason in reasons.items():
            with self.subTest(issue=number):
                matched = [row for row in rows if reason in row]
                self.assertEqual(len(matched), 1)
                self.assertIn(str(number), matched[0])
