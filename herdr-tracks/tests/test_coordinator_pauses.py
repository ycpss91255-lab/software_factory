import json

import _paths  # noqa: F401
from init_helpers import fake_gh_login
from test_expand import Env, issue


def setUpModule():
    fake_gh_login()


class PauseTest(Env):
    def test_stop_tracks_queue_and_issue_pauses_independently(self):
        from unittest.mock import patch
        from test_coordinator_stop_hook import coordinator_stop

        def stop():
            event = json.dumps({"hook_event_name": "Stop", "session_name": "coord-main"})
            with patch("coordinator._default_gh", return_value=self.gh), patch("expand.capacity", self.resources):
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
