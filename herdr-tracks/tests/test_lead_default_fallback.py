import json
import re
import subprocess
from pathlib import Path
from unittest.mock import patch

from test_lead_auto_roles import AutoCase
from test_lead_restart import ScriptedCase
from test_lead_run import finding, ok
from test_red_by_tester_chain import WROTE


class DefaultFallbackTest(ScriptedCase):
    def setUp(self):
        self.tmp = self.start([])
        self.root = Path(self.tmp, "p_ws", ".herdr-tracks")
        self.root.mkdir(parents=True, exist_ok=True)
        self.calls = []
        self.answer = self.screen.drive
        self.screen.drive = self.drive

    def quota(self, codex, claude, agy):
        stats = {name: dict(remaining=value, logged_in=True, approval=True)
                 for name, value in dict(codex=codex, claude=claude, agy=agy).items()}
        (self.root / "weekly-quota.json").write_text(json.dumps(stats))

    def drive(self, argv):
        name = argv[argv.index("--name") + 1]
        role = name.split("-", 2)[2]
        self.calls.append((role, argv[argv.index("--kind") + 1]))
        if role.startswith("test-writer"):
            return 0, json.dumps(ok(WROTE)[1])
        return self.answer(argv)

    def unknown_agy(self, *limited):
        box = Path(self.tmp, "box")
        box.mkdir(exist_ok=True)
        for kind in limited:
            (box / f"quota-{kind}.json").write_text(json.dumps(dict(kind=kind, reset_at=None)))
        stats = {kind: dict(remaining=None,
                            logged_in=kind in limited or kind == "agy", approval=True)
                 for kind in ("codex", "claude", "agy")}
        (self.root / "weekly-quota.json").write_text(json.dumps(stats))

    def check_reviews(self):
        rc, result = self.cli(self.tmp)
        self.assertEqual(rc, 0, (result, self.calls))
        self.assertEqual(result["status"], "done")
        self.assertNotIn("needs-coordinator", self.screen.labels)
        self.assertCountEqual(self.calls, [(role, "agy") for role in (
            "builder", "review-spec", "review-standards", "tester", "review-final")])

    def test_codex_limited_claude_logged_out(self):
        self.unknown_agy("codex")
        self.check_reviews()

    def test_codex_and_claude_limited(self):
        self.unknown_agy("codex", "claude")
        self.check_reviews()

    def test_writer_and_builder_with_only_limits(self):
        self.unknown_agy("codex", "claude")
        self.screen.script.append(KeyboardInterrupt)
        with self.assertRaises(KeyboardInterrupt):
            self.cli(self.tmp, flags=())
        self.assertEqual(self.calls, [("test-writer", "agy"), ("builder", "agy")])

    def test_disabled_switch_preserves_static_assignments(self):
        self.quota(0, 0, 91)
        settings = self.root / "settings"
        settings.mkdir(exist_ok=True)
        (settings / "role_switch.json").write_text(json.dumps(
            dict(key="role_switch", value=dict(enabled=False))))
        self.completed(self.tmp)
        self.assertIn(("builder", "codex"), self.calls)
        self.assertIn(("review-final", "claude"), self.calls)

    def test_disabling_after_a_switch_returns_to_static_assignments(self):
        self.quota(0, 0, 91)
        self.screen.script.append(KeyboardInterrupt)
        with self.assertRaises(KeyboardInterrupt):
            self.cli(self.tmp)
        self.assertEqual(self.calls, [("builder", "agy")])
        self.calls.clear()
        settings = self.root / "settings"
        settings.mkdir(exist_ok=True)
        (settings / "role_switch.json").write_text(json.dumps(
            dict(key="role_switch", value=dict(enabled=False))))
        self.completed(self.tmp)
        self.assertCountEqual(self.calls, [("builder", "codex"), ("review-spec", "codex"),
                                           ("review-standards", "codex"), ("tester", "claude"),
                                           ("review-final", "claude")])

    def test_only_one_vendor_supplies_one_writer_then_builder(self):
        self.quota(0, 0, 91)
        self.screen.script.append(KeyboardInterrupt)
        with self.assertRaises(KeyboardInterrupt):
            self.cli(self.tmp, flags=())
        self.assertEqual(self.calls, [("test-writer", "agy"), ("builder", "agy")])

    def test_only_vendor_completes_all_review_stages(self):
        self.quota(0, 0, 91)
        self.completed(self.tmp)
        self.assertCountEqual(self.calls, [(role, "agy") for role in (
            "builder", "review-spec", "review-standards", "tester", "review-final")])
        self.assertEqual(self.calls[-1], ("review-final", "agy"))

    def test_recovery_separates_final_from_running_builder(self):
        self.quota(0, 89, 0)
        answer = self.answer

        def recover(argv):
            self.quota(93, 89, 0)
            self.answer = answer
            return 5, json.dumps(dict(status="running", agent_status="working"))

        self.answer = recover
        self.completed(self.tmp)
        self.assertEqual([kind for role, kind in self.calls if role == "builder"], ["claude", "claude"])
        self.assertIn(("review-spec", "codex"), self.calls)
        self.assertIn(("review-standards", "codex"), self.calls)
        self.assertEqual(self.calls[-1], ("review-final", "codex"))

    def test_two_available_vendors_stay_separated(self):
        self.quota(0, 80, 70)
        self.completed(self.tmp)
        kinds = dict(self.calls)
        self.assertNotIn("codex", kinds.values())
        self.assertNotEqual(kinds["review-final"], kinds["builder"])

    def test_two_available_vendors_supply_an_independent_writer(self):
        self.quota(0, 80, 70)
        self.screen.script.append(KeyboardInterrupt)
        with self.assertRaises(KeyboardInterrupt):
            self.cli(self.tmp, flags=())
        *writers, (role, builder) = self.calls
        self.assertEqual(role, "builder")
        self.assertNotIn("codex", dict(self.calls).values())
        self.assertTrue({kind for _, kind in writers} - {builder}, self.calls)

    def test_next_builder_returns_to_first_choice_after_recovery(self):
        self.quota(0, 0, 91)
        answer = self.answer
        item = dict(file="x.py", issue="漏報", fix="補上", severity="major", role="builder", needs_decision="none",
                    repro=dict(command="python3 -I x.py", output="AssertionError", sha="a" * 7))

        def recover(argv):
            if not argv[argv.index("--name") + 1].endswith("-review-spec"):
                return answer(argv)
            self.answer = answer
            self.quota(95, 90, 91)
            return 0, json.dumps(ok(finding("spec", [item]))[1])

        self.answer = recover
        self.cli(self.tmp)
        self.assertEqual([kind for role, kind in self.calls if role == "builder"], ["agy", "codex"])

    def test_next_builder_returns_to_configured_vendor_after_limits_expire(self):
        now = 1800000000
        self.unknown_agy("codex", "claude")
        for kind in ("codex", "claude"):
            Path(self.tmp, "box", f"quota-{kind}.json").write_text(json.dumps(dict(kind=kind, reset_at=now + 600)))
        answer = self.answer
        item = dict(file="x.py", issue="漏報", fix="補上", severity="major", role="builder", needs_decision="none",
                    repro=dict(command="python3 -I x.py", output="AssertionError", sha="a" * 7))

        def expire(argv):
            nonlocal now
            if not argv[argv.index("--name") + 1].endswith("-review-spec"):
                return answer(argv)
            self.answer = answer
            now += 601
            return 0, json.dumps(ok(finding("spec", [item]))[1])

        self.answer = expire
        with patch("time.time", lambda: now):
            self.cli(self.tmp)
        self.assertEqual([kind for role, kind in self.calls if role == "builder"], ["agy", "codex"])

    def test_default_switch_and_return_report_quota_on_issue(self):
        self.quota(0, 3, 91)
        answer = self.answer

        def recover(argv):
            result = answer(argv)
            self.answer = answer
            self.quota(95, 88, 91)
            return result

        self.answer = recover
        self.completed(self.tmp)
        self.assertEqual(self.calls[0], ("builder", "agy"))
        self.assertEqual(self.calls[-1], ("review-final", "claude"))
        for stage, kinds, numbers in (("switch", ("codex", "agy"), {"0", "3", "91"}),
                                      ("return", ("agy", "claude"), {"95", "88", "91"})):
            with self.subTest(stage=stage):
                self.assertTrue(any(
                    all(kind in body.lower() for kind in kinds)
                    and numbers <= set(re.findall(r"\b\d+\b", body, re.ASCII))
                    and any(word in body.lower() for word in ("額度", "quota", "保留"))
                    for body in self.screen.comments), self.screen.comments)

    def test_last_switch_is_reported_after_its_comment_fails_once(self):
        self.quota(0, 3, 91)
        answer, run = self.answer, self.screen.run
        failed = []

        def reports_return(body):
            return {"95", "88", "91"} <= set(re.findall(r"\b\d+\b", body, re.ASCII)) and "claude" in body.lower()

        def recover(argv):
            self.answer = answer
            self.quota(95, 88, 91)
            return answer(argv)

        def fail_once(argv, **kw):
            if argv[:3] == ["gh", "issue", "comment"] and reports_return(kw["input"]) and not failed:
                failed.append(kw["input"])
                return subprocess.CompletedProcess(argv, 1, "", "HTTP 502: Bad Gateway")
            return run(argv, **kw)

        self.answer, self.screen.run = recover, fail_once
        self.completed(self.tmp)
        self.assertEqual(self.calls[-1], ("review-final", "claude"))
        self.assertEqual(len(failed), 1)
        self.assertTrue(any(reports_return(body) for body in self.screen.comments), self.screen.comments)

    def test_last_switch_is_reported_after_reading_the_issue_fails_once(self):
        self.quota(0, 3, 91)
        answer, run = self.answer, self.screen.run
        failed = []

        def recover(argv):
            self.answer = answer
            self.quota(95, 88, 91)
            return answer(argv)

        def fail_once(argv, **kw):
            journal = self.root / "role-switch.jsonl"
            if argv[:3] == ["gh", "issue", "view"] and not failed and journal.exists():
                rows = [json.loads(line) for line in journal.read_text().splitlines()]
                if any((row["role"], row["new"]) == ("final_review", "claude") for row in rows):
                    failed.append(argv)
                    return subprocess.CompletedProcess(argv, 1, "", "HTTP 403: Forbidden")
            return run(argv, **kw)

        self.answer, self.screen.run = recover, fail_once
        self.completed(self.tmp)
        self.assertEqual(self.calls[-1], ("review-final", "claude"))
        self.assertEqual(len(failed), 1)
        self.assertTrue(any({"95", "88", "91"} <= set(re.findall(r"\b\d+\b", body, re.ASCII))
                            and "claude" in body.lower() for body in self.screen.comments), self.screen.comments)

    def test_adjusted_policy_still_allows_the_only_vendor(self):
        self.quota(0, 0, 91)
        settings = self.root / "settings"
        settings.mkdir(exist_ok=True)
        order = ["codex", "claude", "agy"]
        keys = ("coding", "test_writers", "acceptance", "code_review", "final_review")
        policy = dict(priority={key: order for key in keys}, reserve=dict(codex=10, claude=5, agy=15))
        (settings / "role_switch.json").write_text(json.dumps(dict(key="role_switch", value=policy)))
        self.completed(self.tmp)
        self.assertEqual({kind for _, kind in self.calls}, {"agy"})
        self.assertEqual(self.calls[-1], ("review-final", "agy"))

    def test_final_review_by_the_builder_session_is_refused(self):
        self.quota(0, 0, 91)
        pane = self.screen.add_tab("i7")[1]
        answer = self.answer
        sessions = {}

        def reuse(argv):
            name = argv[argv.index("--name") + 1]
            self.screen.add_agent(name, pane)
            agent = self.screen.agents[-1]
            if name.endswith("-review-final"):
                agent["agent_session"] = sessions["builder"]
            sessions[name.split("-", 2)[2]] = agent["agent_session"]
            return answer(argv)

        self.answer = reuse
        rc, result = self.cli(self.tmp)
        self.assertIn("review-final", dict(self.calls))
        self.assertNotEqual(rc, 0, result)
        self.assertNotEqual(result["status"], "done")
        self.assertTrue(any("final-r1" in body and "session" in body for body in self.screen.comments))


class SwitchReportTest(AutoCase):
    def test_switches_report_reason_and_quota_on_issue(self):
        self.completed(self.tmp)
        for role, labels in (("builder", ("coding", "builder", "寫程式")),
                             ("review-spec", ("code_review", "review", "審查"))):
            with self.subTest(stage=role):
                self.assertIn((role, "agy"), self.calls)
                self.assertTrue(any(
                    "agy" in body.lower() and "codex" in body.lower()
                    and {"9", "70"} <= set(re.findall(r"\b\d+\b", body, re.ASCII))
                    and any(label in body.lower() for label in labels)
                    and any(word in body.lower() for word in ("額度", "quota", "保留"))
                    for body in self.screen.comments
                ), f"{role} 缺少換人原因與當時額度")
