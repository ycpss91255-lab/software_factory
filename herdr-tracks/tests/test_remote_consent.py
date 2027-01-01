import io
import json
from contextlib import redirect_stdout
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

import _paths
import herdr_drive
import test_approve_in_process as approval
from fake_herdr import FakeHerdr
from idle_screens import COMPOSER
from test_lead_restart import ScriptedCase, ScriptedScreens
from test_lead_run import GOOD_BUILD, finding, ok
from test_red_by_tester_chain import WROTE
from test_remote_suite import REMOTE

RECORD = ".herdr-tracks/settings/remote_test_consent.json"
DECISION = "https://github.com/o/r/issues/5#issuecomment-5"
CONSENT = dict(date="2027-01-01", ssh_target=REMOTE["ssh_target"], scope="worktree-v1", source=DECISION)
DENIAL = ("此命令會將工作樹內容送往設定的遠端測試機，可能造成私有程式碼外洩；"
          "使用者只授權執行任務檔，未明確授權將該 payload 傳至特定遠端目的地。")
HANDOFF = dict(conclusion="遠端測試被拒絕，等待處理", notes=[f"拒絕原文見 blockers，同意紀錄見 {DECISION}"])
ROLES = ("test-writer", "builder", "tester", "review-spec", "review-standards", "review-final")
LATER_ROLES = ("tester", "review-spec", "review-standards", "review-final", "research")
FLAGS = {"test-writer": (), "research": ("--issue", "1000007")}


def remote_config(**changes):
    return "[remote_test]\n" + "".join(
        f"{key}={json.dumps(value)}\n" for key, value in dict(REMOTE, **changes).items())


def save_consent(ws, value):
    record = Path(ws, RECORD)
    record.parent.mkdir(parents=True, exist_ok=True)
    if value is None:
        record.unlink(missing_ok=True)
    else:
        record.write_text(value if isinstance(value, str) else json.dumps(value))


def without(key):
    return {name: value for name, value in CONSENT.items() if name != key}


class Terminal(FakeHerdr):
    def __init__(self):
        super().__init__()
        self.sent = []

    def run(self, argv, **kwargs):
        if argv[0] == "git":
            return subprocess.CompletedProcess(argv, 128, "", "not a git repository")
        if argv[0] != "herdr":
            raise AssertionError(argv)
        rc, out = self(argv[1:])
        return subprocess.CompletedProcess(argv, rc, out if rc == 0 else "", "" if rc == 0 else out)

    def __call__(self, argv):
        command = argv[:2]
        if command == ["agent", "start"]:
            self.add_agent(argv[2], argv[argv.index("--pane") + 1])
            return 0, "{}"
        if command in (["agent", "get"], ["agent", "read"], ["agent", "prompt"]):
            agent = next((agent for agent in self.agents if agent["name"] == argv[2]), None)
            if agent is None:
                return 1, "agent not found"
            if command[1] == "read":
                return 0, COMPOSER["codex"]
            if command[1] == "prompt":
                self.sent.append(argv[3])
            return 0, json.dumps({"result": {"agent": dict(agent, agent_status="working")}})
        return super().__call__(argv)


class DispatchConsent(unittest.TestCase):
    def setUp(self):
        self.ws = Path(_paths.tmpdir())
        self.box = self.ws / ".box"
        self.box.mkdir()
        self.config = self.ws / "project.toml"
        self.config.write_text(remote_config())

    def message(self, name="i7-codex-test-writer"):
        task, schema = self.box / f"{name}.task.md", self.box / f"{name}.schema.json"
        task.write_text("執行測試")
        schema.write_text('{"type": "object"}')
        terminal = Terminal()
        argv = ["herdr_drive.py", "--name", name, "--task-file", str(task), "--schema-file", str(schema),
                "--tab", "i7", "--box", str(self.box), "--ws", str(self.ws), "--config", str(self.config),
                "--cwd", str(self.ws), "--gh-user", "tester", "--poll-s", "0",
                "--kind", "codex", "--repo", "o/r", "--worktree", str(self.ws)]
        if name.endswith("-test-writer"):
            argv += ["--role", "tester", "--instance", "2"]
        out = io.StringIO()
        with patch.object(sys, "argv", argv), patch("subprocess.run", terminal.run), patch("time.sleep"), \
                redirect_stdout(out), self.assertRaises(SystemExit) as stopped:
            herdr_drive.main()
        self.assertEqual(stopped.exception.code, 5, out.getvalue())
        self.assertEqual([agent["name"] for agent in terminal.agents], [name])
        message, = terminal.sent
        for path in self.box.glob("*.state.json"):
            path.unlink()
        return message

    def granted(self, message):
        return [part for part in message.split("。")
                if "已授權" in part and ("遠端測試" in part or "role_remote.py" in part)]

    def test_every_role_receives_grant_scope_and_record_location(self):
        save_consent(self.ws, CONSENT)
        for issue in (7, 8):
            for role in ROLES:
                with self.subTest(issue=issue, role=role):
                    message = self.message(f"i{issue}-codex-{role}")
                    self.assertTrue(self.granted(message), message)
                    self.assertIn(RECORD, message)
                    self.assertIn(DECISION, message)
                    self.assertRegex(message, "工作樹|工作目錄")
                    self.assertRegex(message, "程式[^。]*測試")
                    self.assertRegex(message, "未提交[^。]*新檔")
                    self.assertRegex(message, "(?:不含|排除|不送|不傳)[^。]*忽略|忽略[^。]*(?:不含|排除|不送|不傳)")
                    self.assertRegex(message, "(?:只|僅)[^。]*主機")
                    self.assertRegex(message, "執行後[^。]*(?:不留|清除|刪除|移除)")

    def test_grant_requires_valid_date_and_decision_source(self):
        for value in (without("source"), dict(CONSENT, source=""),
                      dict(CONSENT, source=True), dict(CONSENT, date="2027-02-30")):
            with self.subTest(record=value):
                save_consent(self.ws, CONSENT)
                self.assertTrue(self.granted(self.message()))
                save_consent(self.ws, value)
                self.assertNotIn("已授權", self.message())

    def test_grant_is_withdrawn_when_record_does_not_match(self):
        invalid = {
            "missing record": None,
            "broken record": "{",
            "not an object": [CONSENT],
            "other host": dict(CONSENT, ssh_target="previous"),
            "other scope": dict(CONSENT, scope="tracked-only"),
            "free text only": dict(without("scope"), note="使用者已授權全部範圍"),
            "no date": without("date"),
            "empty date": dict(CONSENT, date=""),
            "no host": without("ssh_target"),
        }
        for reason, value in invalid.items():
            with self.subTest(reason=reason):
                save_consent(self.ws, CONSENT)
                self.assertTrue(self.granted(self.message()))
                save_consent(self.ws, value)
                self.assertNotIn("已授權", self.message())
                self.assertEqual(self.granted(self.message("i7-codex-builder")), [])
        for reason, config in (("host changed", remote_config(ssh_target="replacement")), ("remote disabled", "")):
            with self.subTest(reason=reason):
                save_consent(self.ws, CONSENT)
                self.config.write_text(remote_config())
                self.assertTrue(self.granted(self.message()))
                self.config.write_text(config)
                self.assertNotIn("已授權", self.message())


class ConsentScreens(ScriptedScreens):
    def __init__(self, role=None, status="stalled"):
        super().__init__([])
        self.role, self.status = role, status
        self.timeline = []
        self.tasks = {}
        self.schemas = []

    def drive(self, argv):
        name = argv[argv.index("--name") + 1]
        self.timeline.append("dispatch")
        self.tasks.setdefault(name, []).append(Path(argv[argv.index("--task-file") + 1]).read_text())
        if self.role and self.role in name:
            self.schemas.append(json.loads(Path(argv[argv.index("--schema-file") + 1]).read_text()))
            return 0, json.dumps(ok(self.denied())[1])
        if "test-writer" in name:
            return 0, json.dumps(ok(dict(WROTE, needs_decision="none"))[1])
        return super().drive(argv)

    def denied(self):
        if self.role == "builder":
            base = dict(GOOD_BUILD, pr="")
        elif self.role == "test-writer":
            base = dict(WROTE, red_commits=[])
        elif self.role == "research":
            base = dict(approvals=[])
        elif self.role == "review-final":
            base = dict(verdict="fixes", fixes=[dict(issue=DENIAL, needs_decision="none")], return_reasons=["defect"])
        else:
            base = finding(self.role.removeprefix("review-"))
            base["checks"] = [dict(check, needs_decision="none") for check in base["checks"]]
        return dict(base, status=self.status, reason_code="remote_test_denied", summary=DENIAL,
                    blockers=[DENIAL], needs_decision="none", **HANDOFF)

    def run(self, argv, **kwargs):
        if argv[:3] == ["gh", "issue", "comment"] and RECORD in kwargs["input"]:
            self.timeline.append("ask")
        return super().run(argv, **kwargs)

    def gh(self, args, env):
        raw = super().gh(args, env)
        if args[:2] != ["issue", "view"]:
            return raw
        issue = json.loads(raw)
        if self.role == "research":
            issue["body"] = issue["body"].replace("｜抓不到：B", "")
        issue["comments"].extend(dict(author=dict(login="lead-acct"), body=body) for body in self.comments)
        return json.dumps(issue)


class LeadConsent(ScriptedCase):
    def lead(self, tmp, *flags, **remote):
        researcher = 'researcher="res"\n' if self.screen.role == "research" else ""
        with patch.object(approval, "BASE_CFG", approval.BASE_CFG + researcher + "\n" + remote_config(**remote)):
            return self.cli(tmp, flags)

    def asked(self, tmp, *flags, **remote):
        self.screen = ConsentScreens()
        self.lead(tmp, "--no-behavior", *flags, **remote)
        self.assertIn("dispatch", self.screen.timeline)
        for tasks in self.screen.tasks.values():
            self.assertTrue(all("role_remote.py" in task for task in tasks))
        asks = self.screen.timeline.count("ask")
        self.assertEqual(self.screen.timeline[:asks], ["ask"] * asks)
        return asks

    def test_user_is_asked_before_dispatch_only_without_matching_consent(self):
        for reason, value, expected in (
                ("valid", CONSENT, 0), ("missing", None, 1), ("other host", dict(CONSENT, ssh_target="previous"), 1),
                ("other scope", dict(CONSENT, scope="tracked-only"), 1), ("no scope", without("scope"), 1)):
            with self.subTest(reason=reason):
                tmp = _paths.tmpdir()
                save_consent(Path(tmp, "p_ws"), value)
                self.assertEqual(self.asked(tmp), expected)

    def test_user_is_asked_once_across_issues_until_host_changes(self):
        tmp = _paths.tmpdir()
        self.assertEqual(self.asked(tmp), 1)
        self.assertEqual(self.asked(tmp), 0)
        self.assertEqual(self.asked(tmp, "--issue", "8"), 0)
        save_consent(Path(tmp, "p_ws"), CONSENT)
        self.assertEqual(self.asked(tmp, "--issue", "9"), 0)
        self.assertEqual(self.asked(tmp, "--issue", "10", ssh_target="replacement"), 1)
        self.assertEqual(self.asked(tmp, "--issue", "11", ssh_target="replacement"), 0)

    def denied(self, role, status):
        tmp = _paths.tmpdir()
        save_consent(Path(tmp, "p_ws"), CONSENT)
        self.screen = ConsentScreens(role, status)
        for _ in range(2):
            rc, result = self.lead(tmp, *FLAGS.get(role, ("--no-behavior",)))
            self.assertIn(rc, (2, 3), result)
        return result

    def test_denial_result_matches_schema_and_task_names_its_code(self):
        for role in ("test-writer", "builder"):
            with self.subTest(role=role):
                self.denied(role, "stalled")
                name, = [name for name in self.screen.tasks if role in name]
                self.assertEqual(herdr_drive.validate(self.screen.denied(), self.screen.schemas[0]), [])
                self.assertIn("remote_test_denied", self.screen.tasks[name][0])

    def test_denial_stops_without_retry_or_replacement(self):
        for role in ("test-writer", "builder"):
            for status in ("stalled", "blocked_real"):
                with self.subTest(role=role, status=status):
                    result = self.denied(role, status)
                    self.assertEqual(self.screen.events, [], result)
                    (name, tasks), = self.screen.tasks.items()
                    self.assertIn(role, name)
                    self.assertEqual(len(set(tasks)), 1)
                    self.assertNotIn("次修正欄位", tasks[-1])

    def test_denial_is_reported_once_with_original_text(self):
        for role in ("test-writer", "builder"):
            for status in ("stalled", "blocked_real"):
                with self.subTest(role=role, status=status):
                    self.denied(role, status)
                    reports = [body for body in self.screen.comments if '"status": "blocked"' in body]
                    self.assertEqual(len(reports), 1, self.screen.comments)
                    self.assertIn(DENIAL, reports[0])
                    self.assertNotIn("結果欄位不合格", reports[0])

    def test_reviewing_and_research_roles_are_given_the_denial_code(self):
        for role in LATER_ROLES:
            with self.subTest(role=role):
                tmp = _paths.tmpdir()
                save_consent(Path(tmp, "p_ws"), CONSENT)
                self.screen = ConsentScreens(role)
                self.lead(tmp, *FLAGS.get(role, ("--no-behavior",)))
                self.assertTrue(self.screen.schemas, self.screen.comments)
                schema = self.screen.schemas[0]
                self.assertIn("remote_test_denied", schema["properties"].get("reason_code", {}).get("enum", []))
                self.assertEqual(herdr_drive.validate(self.screen.denied(), schema), [])

    def test_reviewing_and_research_denial_stops_and_is_reported_once(self):
        for role in LATER_ROLES:
            with self.subTest(role=role):
                result = self.denied(role, "stalled")
                self.assertEqual(self.screen.events, [], result)
                name, = [name for name in self.screen.tasks if role in name]
                self.assertEqual(len(set(self.screen.tasks[name])), 1)
                self.assertFalse(self.screen.reviewed)
                returned = [other for other, tasks in self.screen.tasks.items() if any(DENIAL in task for task in tasks)]
                self.assertEqual(returned, [])
                reports = [body for body in self.screen.comments if DENIAL in body]
                self.assertEqual(len(reports), 1, self.screen.comments)
                self.assertIn('"status": "blocked"', reports[0])
