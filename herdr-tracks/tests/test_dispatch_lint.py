import io
import json
import os
import shutil
import unittest
from contextlib import redirect_stderr
from unittest.mock import patch
from pathlib import Path
from unittest.mock import Mock

import _paths  # noqa: F401
from init_helpers import complete_marker, fake_gh_login, state_file, topic_record
from test_coordinator_cli import CFG, Env, cli
from test_expand import FakeGh, issue as relation_issue


def setUpModule():
    fake_gh_login()


class TopicAccessTest(unittest.TestCase):
    def setUp(self):
        self.tmp = _paths.tmpdir()
        self.cfg = str(Path(self.tmp, "c.toml"))
        import launch_env
        complete_marker(self.tmp)
        Path(self.cfg).write_text(launch_env.prepare(self, CFG, self.tmp), encoding="utf-8")
        self.launch = Mock(return_value="i7-claude-lead")

    def topic(self, single, agent=None):
        err = io.StringIO()
        with patch.dict(os.environ), redirect_stderr(err):
            os.environ.pop("HERDR_TRACKS_AGENT", None)
            if agent is not None:
                os.environ["HERDR_TRACKS_AGENT"] = agent
            try:
                rc, out = cli(["topic", "--config", self.cfg, "--ws", self.tmp, "--issue", "7",
                               "--single", single, "--reason", "判斷原因"],
                              gh=lambda *args: json.dumps({"body": "", "labels": [], "comments": []}))
            except SystemExit as exc:
                rc, out = exc.code, ""
        return rc, out + err.getvalue()

    def dispatch(self, prs=()):
        def gh(*args):
            if args[:2] == ("pr", "list"):
                return json.dumps(prs)
            if "graphql" in args:
                return FakeGh({7: relation_issue(7, body="")})(*args)
            return json.dumps({"body": "", "labels": [], "comments": []})

        return cli(["dispatch", "--config", self.cfg, "--issue", "7", "--slug", "demo", "--ws", self.tmp,
                    "--cwd", self.tmp, "--state", state_file(self.tmp)],
                   gh=gh, launcher=self.launch, now=100)

    @patch.dict(os.environ, HERDR_TRACKS_ROLE="dispatcher")
    def test_dispatcher_handles_topic_before_launch(self):
        rc, out = self.topic("no", agent="1")
        self.assertEqual(rc, 0, out)
        rc, out = self.dispatch()
        self.assertNotEqual(rc, 0, out)
        self.assertIn("拆分", out)
        self.launch.assert_not_called()
        rc, out = self.topic("yes", agent="1")
        self.assertEqual(rc, 0, out)
        rc, out = self.dispatch()
        self.assertEqual(rc, 0, out)
        self.launch.assert_called_once()

    def test_agent_cannot_override_coordinator_topic(self):
        rc, out = self.topic("no")
        self.assertEqual(rc, 0, out)
        for agent in ("1", ""):
            with self.subTest(agent=agent):
                rc, out = self.topic("yes", agent=agent)
                self.assertNotEqual(rc, 0, out)
                rc, out = self.dispatch()
                self.assertNotEqual(rc, 0, out)
                self.assertIn("拆分", out)
                self.launch.assert_not_called()
        rc, out = self.topic("yes")
        self.assertEqual(rc, 0, out)
        rc, out = self.dispatch()
        self.assertEqual(rc, 0, out)
        self.launch.assert_called_once()

    def test_other_issue_pr_still_requires_topic(self):
        pr = {"number": 42, "state": "OPEN", "headRefName": "feat/99-other", "body": "Closes #99"}
        rc, out = self.dispatch(prs=[pr])
        self.assertNotEqual(rc, 0, out)
        self.launch.assert_not_called()
        self.assertIn("--issue 7", out)


class DispatchLintTest(Env):
    workspace_suffix = ""
    SEAMS = "## Test seams\n- 介面：app.py query｜抓得到：查詢失敗｜抓不到：畫面排版\n"
    NO_SEAMS = ("## 任務目標\n新增查詢\n## 內容\n修改 app.py\n"
                "## 驗收標準\n- [ ] 可查詢\n## 相關\n上層：#1\n")

    def setUp(self):
        super().setUp()
        self.state = state_file(self.tmp)
        self.launch =Mock(return_value="i7-claude-lead")
        self.run = Mock(return_value=(0, "{}"))
        self.since(7)

    def since(self, number):
        path = Path(self.tmp, ".herdr-tracks", "settings", "issue_lint_since.json")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"key": "issue_lint_since", "value": str(number)}))

    def topic_record(self, body, comments=(), single=True):
        replies = [{"author": {"login": login}, "body": text} for login, text in comments]
        topic_record(self.tmp, body=body, comments=replies, single=single)

    def dispatch(self, body, *extra, target=("--issue", "7", "--slug", "demo"), labels=(), comments=(),
                 record_current=True, readable=True, prs=()):
        if record_current:
            self.topic_record(body, comments)

        def gh(*args):
            if args[:2] == ("pr", "list"):
                return json.dumps(prs)
            if "graphql" in args:
                return FakeGh({7: relation_issue(7, body=body)})(*args)
            if not readable:
                raise RuntimeError("gh 失敗")
            issue = {"number": 7, "body": body, "labels": [{"name": name} for name in labels],
                     "comments": [{"author": {"login": login}, "body": text, "createdAt": "2026-12-30T01:00:00Z",
                                   "url": f"https://github.com/o/r/issues/7#issuecomment-{number}"}
                                  for number, (login, text) in enumerate(comments, 1)],
                     "state": "OPEN"}
            return json.dumps(issue)

        return cli(["dispatch", "--config", self.cfg, *target,
                    "--ws", self.tmp, "--cwd", self.tmp, "--state", self.state, *extra],
                   gh=gh, launcher=self.launch, run=self.run, now=100,
                   resources=lambda *a, **k: {"slots": 8, "source": "test"})

    def assert_blocked(self, body, *missing, extra=(), **kw):
        rc, out = self.dispatch(body, *extra, **kw)
        self.assertNotEqual(rc, 0, out)
        self.launch.assert_not_called()
        for call in self.run.call_args_list:
            self.assertNotEqual(list(call.args[0][:2]), ["tab", "create"])
        for title in missing:
            self.assertIn(title, out)

    def assert_dispatched(self, body, *extra, **kw):
        rc, out = self.dispatch(body, *extra, **kw)
        self.assertEqual(rc, 0, out)
        self.launch.assert_called_once()
        self.launch.reset_mock()

    def test_resume_after_lead_comment(self):
        body = self.NO_SEAMS + self.SEAMS
        self.topic_record(body)
        Path(self.tmp, ".box", "lead-7.state.json").write_text('{"issue": 7}')
        self.assert_dispatched(body, comments=[("lead-acct", "已完成測試")], record_current=False)

    def test_resume_with_pr_without_record(self):
        pr = {"number": 42, "state": "OPEN", "headRefName": "feat/7-demo", "body": "Closes #7"}
        self.assert_dispatched(self.NO_SEAMS + self.SEAMS, prs=[pr], record_current=False)

    def test_first_dispatch_with_topic_summary(self):
        body = "正文標記982\n" + self.NO_SEAMS + self.SEAMS
        replies = [("adm", "留言標記982")]
        data = {"body": body, "labels": [], "comments": [{"author": {"login": "adm"}, "body": replies[0][1]}]}
        with patch.dict(os.environ):
            os.environ.pop("HERDR_TRACKS_AGENT", None)
            try:
                rc, out = cli(["topic", "--config", self.cfg, "--ws", self.tmp, "--issue", "7",
                               "--single", "yes", "--reason", "只有查詢功能"], gh=lambda *args: json.dumps(data))
            except SystemExit as exc:
                self.fail(f"topic 指令無法產生派工紀錄，退出碼 {exc.code}")
        self.assertEqual(rc, 0, out)
        self.assert_dispatched(body, comments=replies, record_current=False)
        record = Path(self.tmp, ".box", "i7-single-topic.json")
        summary = json.dumps(json.loads(record.read_text(encoding="utf-8")), ensure_ascii=False)
        self.assertIn("只有查詢功能", summary)
        self.assertNotIn("正文標記982", summary)
        self.assertNotIn("留言標記982", summary)

    def test_invalid_record_prompts_topic_command(self):
        body = self.NO_SEAMS + self.SEAMS
        path = Path(self.tmp, ".box", "i7-single-topic.json")
        path.parent.mkdir(exist_ok=True)
        for state in ("missing", "broken", "stale"):
            with self.subTest(state=state):
                if state == "broken":
                    path.write_text("{", encoding="utf-8")
                elif state == "stale":
                    self.topic_record(body + "舊版")
                self.assert_blocked(body, "topic", "--issue", record_current=False)

    def test_missing_topic_record(self):
        body = self.NO_SEAMS + self.SEAMS
        self.assert_blocked(body, "單一", "判斷", "記錄", record_current=False)

    def test_no_behavior_still_requires_topic_record(self):
        self.assert_blocked("沒有段落的內文", "單一", "判斷", "記錄", extra=("--no-behavior",), record_current=False)

    def test_skip_lint_still_requires_topic_record(self):
        self.assert_blocked(self.SEAMS, "單一", "判斷", "記錄", extra=("--skip-issue-lint", "舊格式"),
                            record_current=False)

    def test_batch_dispatch_requires_topic_record(self):
        self.assert_blocked(self.NO_SEAMS + self.SEAMS, "單一", "判斷", "記錄", target=("--issues", "7:demo"),
                            record_current=False)

    def test_multiple_topics(self):
        body = self.NO_SEAMS + self.SEAMS
        self.topic_record(body, single=False)
        self.assert_blocked(body, "拆分", record_current=False)

    def test_stale_topic_record(self):
        body = self.NO_SEAMS + self.SEAMS
        comments = [("adm", "查詢名稱")]
        self.topic_record(body, comments)
        for change, current, replies in (
            ("內文", body.replace("新增查詢", "新增進階查詢"), comments),
            ("編輯留言", body, [("adm", "查詢編號")]),
            ("新增留言", body, comments + [("outsider", "另加排序")]),
        ):
            with self.subTest(change=change):
                self.assert_blocked(current, "重新", "判斷", comments=replies, record_current=False)

    def test_exempt_missing_record(self):
        self.since(8)
        self.assert_blocked("舊格式", "單一", "判斷", "記錄", record_current=False)

    def test_exempt_multiple_topics(self):
        self.since(8)
        self.topic_record("舊格式", single=False)
        self.assert_blocked("舊格式", "拆分", record_current=False)

    def test_exempt_stale_record(self):
        self.since(8)
        self.topic_record("舊格式", [("adm", "查詢名稱")])
        for body, reply in (("更新格式", "查詢名稱"), ("舊格式", "查詢編號")):
            with self.subTest(body=body, reply=reply):
                self.launch.reset_mock()
                self.run.reset_mock()
                self.assert_blocked(body, "重新", "判斷", comments=[("adm", reply)], record_current=False)

    def test_exempt_unreadable_content(self):
        self.since(8)
        self.assert_blocked("舊格式", readable=False)

    def test_missing_sections_reported_before_launch(self):
        body = "## 任務目標\n新增查詢\n## 內容\n修改 app.py"
        self.since(8)
        rc, out = self.dispatch(body)
        self.assertEqual(rc, 0, out)
        self.launch.assert_called_once()
        self.launch.reset_mock()
        self.run.reset_mock()
        self.since(7)
        self.assert_blocked(body, "Test seams", "驗收標準", "相關")

    def test_missing_seams_alone_blocks_launch(self):
        self.assert_blocked("## 任務目標\n新增查詢\n## 內容\n修改 app.py\n"
                            "## 驗收標準\n- [ ] 可查詢\n## 相關\n上層：#1", "Test seams")

    def test_tests_only_requires_approval_before_launch(self):
        body = ("## 任務目標\n補查詢案例\n## 內容\n只修改 tests/test_query.py\n"
                "## Test seams\n- 介面：app.py query｜抓得到：查詢失敗｜抓不到：畫面排版\n"
                "## 驗收標準\n- [ ] 查詢通過\n## 相關\n上層：#1\n")
        self.assert_blocked(body, "使用者核准")
        rc, out = self.dispatch(body + "使用者核准：https://github.com/o/r/issues/7#issuecomment-9")
        self.assertEqual(rc, 0, out)
        self.launch.assert_called_once()

    def test_batch_dispatch_reports_missing_sections_before_launch(self):
        batch = ("--issues", "7:demo")
        self.assert_blocked("## 任務目標\n新增查詢\n## 內容\n修改 app.py", "Test seams", "驗收標準", "相關", target=batch)
        self.assert_dispatched(self.NO_SEAMS + self.SEAMS, target=batch)

    def test_label_and_branch_type_select_required_sections(self):
        body = self.NO_SEAMS + self.SEAMS
        for kw in ({"labels": ("bug",)}, {"extra": ("--branch-type", "fix")}):
            with self.subTest(kw=kw):
                self.assert_blocked(body, "Root cause", "最小範例", **kw)
        evidence = "https://github.com/o/r/issues/7\n"
        self.assert_dispatched(body + "## Root cause\n" + evidence + "## 最小範例\n" + evidence, labels=("bug",))
        self.assert_dispatched(self.NO_SEAMS, labels=("research",))

    def test_only_trusted_supplement_completes_the_issue(self):
        self.assert_blocked(self.NO_SEAMS, "Test seams", comments=[("outsider", self.SEAMS)])
        for login in ("lead-acct", "adm"):
            with self.subTest(login=login):
                self.assert_dispatched(self.NO_SEAMS, comments=[(login, self.SEAMS)])

    def test_skip_lint_still_requires_seams_unless_no_behavior(self):
        skip = ("--skip-issue-lint", "舊格式")
        self.assert_blocked("沒有段落的內文", "Test seams", extra=skip)
        self.assert_dispatched(self.SEAMS, *skip)
        shutil.rmtree(Path(self.tmp, ".box"))
        state_file(self.tmp)
        self.assert_dispatched("沒有段落的內文", "--no-behavior")
