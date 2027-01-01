from unittest.mock import patch as patch_environment
import json
import os
import shlex
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(__file__))
import _paths  # noqa: F401

HOOK_DIR = os.path.join(os.path.dirname(__file__), "..", "hooks")
sys.path.insert(0, os.path.abspath(HOOK_DIR))
import coordinator_stop  # noqa: E402
import ws_harness  # noqa: E402

HOOK = os.path.abspath(os.path.join(HOOK_DIR, "coordinator_stop.py"))
DOC = os.path.join(os.path.dirname(__file__), "..", "..", "skills", "tdd-workflow", "references", "hooks.md")


def plan_with(ready, deferred=()):
    return lambda state: {"ready": list(ready), "deferred": list(deferred), "capacity": {"recommended_parallel": 4}}


class StopGhTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(_paths.tmpdir())
        self.calls = self.root / "calls"
        self.calls.touch()
        gh = self.root / "gh"
        gh.write_text("""#!/bin/sh
echo "$1 $2" >> "$CALLS"
case "$1 $2" in
    "auth token") echo dummy ;;
    "api user") echo lead ;;
    "api graphql") echo '{"data":{"repository":{"issue":{"state":"CLOSED"}}}}' ;;
    *) exit 1 ;;
esac
""")
        gh.chmod(0o700)
        self.cfg = self.root / "sf.toml"
        self.cfg.write_text('[forge]\nrepo="o/r"\n[forge.accounts]\nlead="lead"\n'
                            '[coordinator]\nname="sf-coordinator"\n')
        (self.root / "state.json").write_text("{}")
        self.queue(771)

    def queue(self, number):
        data = {"options": {"config": str(self.cfg)},
                "issues": {str(number): {"status": "queued", "slug": "demo"}}}
        (self.root / "state.queue.json").write_text(json.dumps(data))

    def stop(self, name):
        event = {"hook_event_name": "Stop", "session_name": name, "stop_hook_active": False}
        env = dict(os.environ, PATH=str(self.root), CALLS=str(self.calls))
        p = subprocess.run([sys.executable, "-I", HOOK, "--state", str(self.root / "state.json")],
                           input=json.dumps(event), capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual((p.returncode, p.stdout), (0, ""), p.stderr)
        return self.calls.read_text().splitlines()

    def test_non_coordinator_skips_gh(self):
        for name in ("sf-i771-lead", "another-lead", "sf-i771-reviewer"):
            with self.subTest(name=name):
                self.calls.write_text("")
                self.assertEqual(self.stop(name), [])

    @patch_environment.dict("os.environ", HERDR_TRACKS_ROLE="dispatcher")
    def test_coordinator_reuses_plan_until_queue_changes(self):
        first = self.stop("sf-coordinator")
        self.assertIn("api graphql", first)
        second = self.stop("sf-coordinator")
        self.queue(772)
        changed = self.stop("sf-coordinator")
        self.assertIn("api graphql", changed[len(second):])
        self.assertEqual(second[len(first):], [])


class TranscriptStopTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(_paths.tmpdir())
        self.calls = self.root / "calls"
        self.calls.touch()
        self.program("gh", """echo "$1 $2" >> "$CALLS"
case "$1 $2" in
    "auth token") echo dummy ;;
    "api user") echo lead ;;
    "api graphql") echo '{"data":{"repository":{"issue":{"number":771,"state":"OPEN","title":"demo","body":""}}}}' ;;
    *) exit 1 ;;
esac
""")
        self.program("sh", """echo cpu_cores=64
echo load_1m=0
echo mem_total_kb=268435456
echo mem_available_kb=268435456
echo swap_total_kb=0
echo swap_free_kb=0
echo probe_ok=1
""")
        self.configure("sf-coordinator")
        (self.root / "state.json").write_text("{}")
        (self.root / "state.queue.json").write_text(json.dumps(
            {"options": {"config": str(self.root / "sf.toml")}, "issues": {"771": {"status": "queued", "slug": "demo"}}}))

    def program(self, name, body):
        path = self.root / name
        path.write_text("#!/bin/sh\n" + body)
        path.chmod(0o700)

    def configure(self, coordinator):
        (self.root / "sf.toml").write_text('[forge]\nrepo="o/r"\n[forge.accounts]\nlead="lead"\n'
                                           f'[coordinator]\nname="{coordinator}"\n')

    def stop(self, title):
        rows = [{"type": "user", "origin": {"kind": "peer"}, "isMeta": True,
                 "message": {"role": "user", "content": "回報給 sf-coordinator"}, "sessionId": "s1"}]
        if title:
            rows += [{"type": "custom-title", "customTitle": title, "sessionId": "s1"},
                     {"type": "agent-name", "agentName": title, "sessionId": "s1"}]
        transcript = self.root / "s1.jsonl"
        transcript.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
        event = {"session_id": "s1", "transcript_path": str(transcript), "cwd": str(self.root),
                 "permission_mode": "default", "hook_event_name": "Stop", "stop_hook_active": False,
                 "last_assistant_message": "ok", "background_tasks": [], "session_crons": []}
        return self.run_hook(event)

    def run_hook(self, event):
        self.calls.write_text("")
        env = dict(os.environ, PATH=str(self.root), CALLS=str(self.calls))
        p = subprocess.run([sys.executable, "-I", HOOK, "--state", str(self.root / "state.json")],
                           input=json.dumps(event), capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.hook_stderr = p.stderr
        return p.stdout, self.calls.read_text().splitlines()

    def assert_blocked(self, out):
        self.assertTrue(out)
        decision = json.loads(out)
        self.assertEqual(decision["decision"], "block")
        self.assertIn("#771", decision["reason"])

    def test_main_conversation_is_free_with_ready_queue(self):
        for turn in range(2):
            with self.subTest(turn=turn):
                self.assertEqual(self.discuss(("user", "目前進度如何？"))[0], "")
        out, _ = self.discuss(("user", "請調整優先順序"))
        reason = json.loads(out)["reason"]
        self.assertIn("要求", reason)
        self.assertNotIn("expand", reason)

    def test_discussion_reminder_once_per_unrecorded_turn(self):
        (self.root / "state.queue.json").write_text(json.dumps(
            {"options": {"config": str(self.root / "sf.toml")}, "issues": {}}))
        transcript = self.root / "s1.jsonl"
        request = "請把匯出功能排到第一優先"
        decision = "我決定保留舊格式"
        skip = "不需記錄：重複確認，沒有新資訊"

        def message(role, content, session="s1", **extra):
            return {"type": role, "sessionId": session, **extra,
                    "message": {"role": role, "content": content}}

        def write(command, failed=False, output="https://github.com/o/r/issues/858"):
            return [message("assistant", [{"type": "tool_use", "id": "t1", "name": "Bash",
                                           "input": {"command": command}}]),
                    message("user", [{"type": "tool_result", "tool_use_id": "t1",
                                      "is_error": failed, "content": "error" if failed else output}])]

        def stop(rows, active=False, last="完成"):
            title = {"type": "custom-title", "customTitle": "sf-coordinator", "sessionId": "s1"}
            transcript.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n"
                                          for row in [title, *rows, message("assistant", last)]))
            event = {"session_id": "s1", "transcript_path": str(transcript), "cwd": str(self.root),
                     "hook_event_name": "Stop", "stop_hook_active": active, "last_assistant_message": last}
            return self.run_hook(event)[0]

        command = "gh issue comment 858 -R o/r --body-file note.md"
        ask = message("user", request)
        choose = message("user", decision)
        for label, rows in [
            ("要求", [ask]), ("決定", [choose]),
            ("原話", [message("user", "明確記錄所有討論都要有記錄到 issue, 除非是沒有意義的")]),
            ("寫入失敗", [ask, *write(command, failed=True)]),
            ("其他 repo", [ask, *write(command.replace("o/r", "o/other"), output="https://github.com/o/other/issues/858")]),
            ("本機", [ask, *write("touch note.md", output="")]),
            ("前輪已寫", [choose, *write(command), message("assistant", "已記錄"), ask]),
            ("多則", [ask, choose, message("user", "謝謝")]),
        ]:
            with self.subTest(case=label):
                out = stop(rows)
                self.assertTrue(out, "缺少討論記錄提醒")
                block = json.loads(out)
                self.assertEqual(block["decision"], "block")
                self.assertIn("issue", block["reason"].lower())
                if label == "原話":
                    self.assertIn("要求", block["reason"])
                if label == "多則":
                    self.assertRegex(block["reason"], "要求|優先")
                    self.assertRegex(block["reason"], "決定|舊格式")
                self.assertEqual(stop(rows, active=True), "")
        self.assertEqual(stop([ask, *write(command)]), "")
        self.assertEqual(stop([ask, *write("gh issue create -R o/r --title demo --body-file note.md")]), "")
        self.assertEqual(stop([ask], last=skip), "")
        self.assertEqual(stop([message("user", request, session="s2")]), "")
        self.assertEqual(stop([message("user", "<system-reminder>" + request + "</system-reminder>",
                                       isMeta=True)]), "")
        self.assertEqual(stop([message("user", "目前進度如何？")]), "")

    def discuss(self, *rows, title="sf-coordinator"):
        transcript = self.root / "s1.jsonl"
        lines = [{"type": "custom-title", "customTitle": title, "sessionId": "s1"}]
        for role, content, *metadata in [*rows, ("assistant", "完成")]:
            lines.append({"type": role, "sessionId": "s1", "message": {"role": role, "content": content},
                          **(metadata[0] if metadata else {})})
        transcript.write_text("".join(json.dumps(line, ensure_ascii=False) + "\n" for line in lines))
        return self.run_hook({"session_id": "s1", "transcript_path": str(transcript), "cwd": str(self.root),
                              "hook_event_name": "Stop", "stop_hook_active": False,
                              "last_assistant_message": "完成"})

    def test_request_source(self):
        self.empty_queue()
        request = "請調整優先順序"
        for text, fields in (
            (request, {"origin": {"kind": "peer"}}),
            (request, {"origin": {"kind": "task-notification"}}),
            (request, {"isCompactSummary": True}),
            ("[Request interrupted by user for tool use]", {}),
        ):
            with self.subTest(text=text, fields=fields):
                self.assertEqual(self.discuss(("user", text, fields))[0], "")
        out, _ = self.discuss(("user", request, {"origin": {"kind": "human"}}))
        self.assertTrue(out)
        self.assertEqual(json.loads(out)["decision"], "block")

    def test_unlisted_origin_is_not_a_request(self):
        self.empty_queue()
        self.assertEqual(self.discuss(("user", "請調整優先順序", {"origin": {"kind": "other"}}))[0], "")

    def test_non_user_rows_do_not_hide_a_request(self):
        self.empty_queue()
        for uuid, text, fields in (
            ("u1", "背景工作已完成", {"origin": {"kind": "task-notification"}}),
            ("u2", "先前對話的摘要", {"isCompactSummary": True}),
            ("u3", "[Request interrupted by user]", {}),
        ):
            with self.subTest(text=text):
                ask = ("user", "我決定保留舊格式", {"uuid": uuid, "origin": {"kind": "human"}})
                out, _ = self.discuss(ask, ("assistant", "處理中"), ("user", text, {"uuid": "n1", **fields}))
                self.assertTrue(out, "缺少討論記錄提醒")
                self.assertIn("決定", json.loads(out)["reason"])

    def test_remind_once_per_uuid(self):
        self.empty_queue()
        request = "請調整優先順序"
        ask = ("user", request, {"uuid": "u1", "origin": {"kind": "human"}})
        lead = ("user", "needs-decision #858 https://github.com/o/r/issues/858#issuecomment-1",
                {"uuid": "p1", "origin": {"kind": "peer"}, "isMeta": True})
        again = ("user", request, {"uuid": "u2", "origin": {"kind": "human"}})
        rows = [ask, ("assistant", "完成"), lead]
        for step, history, remind in (
            ("首次", [ask], True),
            ("上報", rows, False),
            ("新要求", [*rows, again], True),
        ):
            with self.subTest(step=step):
                out, _ = self.discuss(*history)
                if remind:
                    self.assertTrue(out)
                    self.assertEqual(json.loads(out)["decision"], "block")
                else:
                    self.assertEqual(out, "")

    @patch_environment.dict("os.environ", HERDR_TRACKS_ROLE="dispatcher")
    def test_reminded_request_stays_silent_when_queue_changes(self):
        ask = ("user", "請調整優先順序", {"uuid": "u1", "origin": {"kind": "human"}})
        out, _ = self.discuss(ask)
        self.assert_blocked(out)
        self.assertRegex(json.loads(out)["reason"], "要求|優先")
        queue = self.root / "state.queue.json"
        data = json.loads(queue.read_text())
        data["issues"]["771"]["slug"] = "renamed"
        queue.write_text(json.dumps(data))
        for step in ("佇列變更", "沿用計畫"):
            with self.subTest(step=step):
                out, _ = self.discuss(ask)
                self.assert_blocked(out)
                self.assertNotRegex(json.loads(out)["reason"], "要求|優先")

    def test_null_message_does_not_hide_request(self):
        self.empty_queue()
        out, _ = self.discuss(("user", "", {"message": None}), ("user", "請更新優先順序"))
        self.assertTrue(self.hook_stderr.strip())
        self.assertTrue(out, "缺少討論記錄提醒")
        self.assertEqual(json.loads(out)["decision"], "block")
        self.assertIn("要求", json.loads(out)["reason"])

    def test_malformed_row_does_not_hide_request(self):
        self.empty_queue()
        ask = ("user", "請更新優先順序")
        for label, bad in (
            ("message 為 null", ("user", "", {"message": None})),
            ("message 為字串", ("user", "", {"message": "x"})),
            ("文字區塊缺少 text", ("user", [{"type": "text"}])),
            ("工具輸入為 null", ("assistant", [{"type": "tool_use", "id": "t1", "name": "Bash", "input": None}])),
        ):
            for order, rows in (("要求在前", (ask, bad)), ("要求在後", (bad, ask))):
                with self.subTest(row=label, order=order):
                    out, _ = self.discuss(*rows)
                    self.assertTrue(self.hook_stderr.strip())
                    self.assertTrue(out, "缺少討論記錄提醒")
                    self.assertEqual(json.loads(out)["decision"], "block")
                    self.assertIn("要求", json.loads(out)["reason"])

    def test_reminder_directory_failure_still_warns(self):
        self.empty_queue()
        (self.root / "state.reminders").touch()
        out, _ = self.discuss(("user", "請更新優先順序", {"uuid": "request-1"}))
        self.assertIn("無法保存提醒紀錄", self.hook_stderr)
        self.assertEqual(json.loads(out)["decision"], "block")
        self.assertIn("要求", json.loads(out)["reason"])

    @patch_environment.dict("os.environ", HERDR_TRACKS_ROLE="dispatcher")
    def test_null_message_preserves_expand(self):
        out, _ = self.discuss(("user", "", {"message": None}))
        self.assertTrue(self.hook_stderr.strip())
        self.assert_blocked(out)
        self.assertIn("expand", json.loads(out)["reason"])

    @patch_environment.dict("os.environ", HERDR_TRACKS_ROLE="dispatcher")
    def test_ready_issue_and_unrecorded_request_are_reported_together(self):
        ask = ("user", "請把匯出功能排到第一優先")
        out, _ = self.discuss(ask)
        self.assert_blocked(out)
        reason = json.loads(out)["reason"]
        self.assertIn("expand", reason)
        self.assertRegex(reason, "要求|優先")
        self.assertEqual(self.discuss(ask, title="sf-i771-lead"), ("", []))

    def empty_queue(self):
        (self.root / "state.queue.json").write_text(json.dumps(
            {"options": {"config": str(self.root / "sf.toml")}, "issues": {}}))

    def test_documented_record_commands_count_only_when_they_succeed_in_repo(self):
        self.empty_queue()
        ask = ("user", "請把匯出功能排到第一優先")
        decide = (f"python3 -I .herdr-tracks/app/use/coordinator.py decide --config {self.root / 'sf.toml'} "
                  "--issue 858 --kind return --by owner --basis '使用者要求' '匯出功能排第一'")
        comment = "GH_TOKEN=$(gh auth token --user lead) gh issue comment 858 -R o/r --body-file note.md"

        def ran(command, failed=False, output="ok"):
            return [("assistant", [{"type": "tool_use", "id": "t1", "name": "Bash",
                                    "input": {"command": command}}]),
                    ("user", [{"type": "tool_result", "tool_use_id": "t1", "is_error": failed,
                               "content": "error" if failed else output}])]

        for label, rows in (
            ("decide 失敗", ran(decide, failed=True)),
            ("留言 --help", ran(comment + " --help")),
            ("留言 -h", ran(comment + " -h")),
            ("建立 issue --help", ran("gh issue create -R o/r --help")),
            ("建立 issue -h", ran("gh issue create -R o/r -h")),
            ("decide --help", ran(decide + " --help")),
            ("decide -h", ran(decide + " -h")),
            ("帶帳號寫到其他 repo", ran(comment.replace("o/r", "o/other"), output="https://github.com/o/other/issues/858")),
            ("只讀取 issue", ran("GH_TOKEN=$(gh auth token --user lead) gh issue view 858 -R o/r --comments")),
        ):
            with self.subTest(unrecorded=label):
                out, _ = self.discuss(ask, *rows)
                self.assertTrue(out, "缺少討論記錄提醒")
                self.assertEqual(json.loads(out)["decision"], "block")
        for label, command in (("decide", decide), ("帶帳號留言", comment)):
            with self.subTest(recorded=label):
                self.assertEqual(self.discuss(ask, *ran(command, output="https://github.com/o/r/issues/858#issuecomment-1"))[0], "")

    def test_record_requires_matching_success_url(self):
        self.empty_queue()
        comment = "gh issue comment 858 -R o/r --body-file note.md"
        url = "https://github.com/o/r/issues/858#issuecomment-1"
        for command, result, failed, recorded in (
            (f"cd work; GH_TOKEN=$(gh auth token --user lead) {comment} | tail -1", url, False, True),
            ('gh issue create -R o/r --title "A & B" --body-file note.md', "https://github.com/o/r/issues/859", False, True),
            (comment, "https://github.com/o/r/pull/884#issuecomment-2", False, True),
            (comment, [{"type": "text", "text": "完成"}, {"type": "text", "text": url}], False, True),
            (comment, url.replace("o/r", "o/other"), False, False),
            (comment, url, True, False),
            (comment, "ok", False, False),
            ("cat note.md", url, False, False),
        ):
            with self.subTest(command=command, result=result, failed=failed):
                out, _ = self.discuss(
                    ("user", "請更新優先順序"),
                    ("assistant", [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": command}}]),
                    ("user", [{"type": "tool_result", "tool_use_id": "t1", "is_error": failed, "content": result}]))
                if recorded:
                    self.assertEqual(out, "")
                else:
                    self.assertTrue(out, "缺少討論記錄提醒")
                    self.assertEqual(json.loads(out)["decision"], "block")

    def test_compound_decide_counts_by_result_url(self):
        self.empty_queue()
        command = ("cd work; python3 -I .herdr-tracks/app/use/coordinator.py decide --config sf.toml "
                   "{} --kind return --basis '使用者要求' \"$(cat note.md)\" | tail -1")
        for target, number, result, recorded in (
            ("issue", 858, {"url": "https://github.com/o/r/issues/858#issuecomment-1"}, True),
            ("pr", 884, {"url": "https://github.com/o/r/pull/884#issuecomment-2"}, True),
            ("issue", 858, {"error": "decide 失敗：gh 失敗"}, False),
        ):
            with self.subTest(target=target, result=result):
                if recorded:
                    result = {"decided": number, "target": target, "by": "coordinator", **result}
                out, _ = self.discuss(
                    ("user", "請更新優先順序"),
                    ("assistant", [{"type": "tool_use", "id": "t1", "name": "Bash",
                                    "input": {"command": command.format(f"--{target} {number}")}}]),
                    ("user", [{"type": "tool_result", "tool_use_id": "t1", "is_error": False,
                               "content": json.dumps(result, ensure_ascii=False)}]))
                if recorded:
                    self.assertEqual(out, "")
                else:
                    self.assertTrue(out, "缺少討論記錄提醒")
                    self.assertEqual(json.loads(out)["decision"], "block")

    def test_discussion_reminder_does_not_call_a_model(self):
        self.empty_queue()
        models = ("claude", "codex", "agy")
        for name in models:
            self.program(name, f'echo "{name}" >> "$CALLS"\n')
        out, calls = self.discuss(("user", "請把匯出功能排到第一優先"))
        self.assertTrue(out, "缺少討論記錄提醒")
        self.assertEqual(json.loads(out)["decision"], "block")
        self.assertEqual([call for call in calls if call in models], [])

    def test_lead_session_message_neither_counts_as_nor_hides_a_request(self):
        self.empty_queue()
        ask = ("user", "請把匯出功能排到第一優先")
        relayed = ("user", "needs-decision #858 https://github.com/o/r/issues/858#issuecomment-1")
        out, _ = self.discuss(ask, ("assistant", "處理中"), relayed)
        self.assertTrue(out, "缺少討論記錄提醒")
        self.assertRegex(json.loads(out)["reason"], "要求|優先")
        self.assertEqual(self.discuss(relayed)[0], "")

    def test_skip_reason_still_holds_after_a_lead_session_message(self):
        self.empty_queue()
        ask = ("user", "請把匯出功能排到第一優先")
        skip = ("assistant", "不需記錄：重複確認，沒有新資訊")
        relayed = ("user", "needs-decision #858 https://github.com/o/r/issues/858#issuecomment-1")
        self.assertTrue(self.discuss(ask, skip, ("user", "請改做匯入功能"))[0], "新要求缺少提醒")
        self.assertEqual(self.discuss(ask, skip, relayed)[0], "", "已註明理由仍提醒")

    def test_comment_command_without_content_does_not_count_as_recorded(self):
        self.empty_queue()
        for flags in ("--delete-last --yes", "--web"):
            with self.subTest(flags=flags):
                out, _ = self.discuss(
                    ("user", "請把匯出功能排到第一優先"),
                    ("assistant", [{"type": "tool_use", "id": "t1", "name": "Bash",
                                    "input": {"command": f"gh issue comment 858 -R o/r {flags}"}}]),
                    ("user", [{"type": "tool_result", "tool_use_id": "t1", "is_error": False,
                               "content": "ok"}]))
                self.assertTrue(out, "缺少討論記錄提醒")
                self.assertEqual(json.loads(out)["decision"], "block")

    def test_progress_query_with_issue_number_is_not_a_request(self):
        self.empty_queue()
        self.assertTrue(self.discuss(("user", "請把進度查詢功能排到第一優先"))[0], "進度功能的要求缺少提醒")
        for text in ("早安", "請問 #858 的進度？"):
            with self.subTest(text=text):
                self.assertEqual(self.discuss(("user", text))[0], "")

    def test_message_during_tool_use_keeps_the_earlier_request(self):
        self.empty_queue()
        out, _ = self.discuss(
            ("user", "請把匯出功能排到第一優先"),
            ("assistant", [{"type": "text", "text": "我先看目前的排序"},
                           {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "ls"}}]),
            ("user", [{"type": "tool_result", "tool_use_id": "t1", "is_error": False, "content": "ok"}]),
            ("user", "檔案在 docs 目錄"))
        self.assertTrue(out, "缺少討論記錄提醒")
        self.assertRegex(json.loads(out)["reason"], "要求|優先")

    @patch_environment.dict("os.environ", HERDR_TRACKS_ROLE="dispatcher")
    def test_pause_suppresses_ready_reminder_until_resume(self):
        path = self.root / "state.queue.json"
        for scope in ("queue", "issue"):
            with self.subTest(scope=scope):
                queue = json.loads(path.read_text())
                target = queue if scope == "queue" else queue["issues"]["771"]
                target["pause"] = {"reason": "  ", "basis": "#863"}
                path.write_text(json.dumps(queue))
                self.assert_blocked(self.stop("sf-coordinator")[0])
                target["pause"]["reason"] = "先核對用量"
                path.write_text(json.dumps(queue))
                paused = self.stop("sf-coordinator")[0]
                del target["pause"]
                path.write_text(json.dumps(queue))
                self.assert_blocked(self.stop("sf-coordinator")[0])
                self.assertEqual(paused, "")

    @patch_environment.dict("os.environ", HERDR_TRACKS_ROLE="dispatcher")
    def test_issue_pause_keeps_other_ready_issue(self):
        path = self.root / "state.queue.json"
        queue = json.loads(path.read_text())
        queue["issues"]["772"] = {"status": "queued", "slug": "other"}
        path.write_text(json.dumps(queue))
        reason = json.loads(self.stop("sf-coordinator")[0])["reason"]
        self.assertIn("#771", reason)
        self.assertIn("#772", reason)
        queue["issues"]["771"]["pause"] = {"reason": "先核對用量", "basis": "#863"}
        path.write_text(json.dumps(queue))
        decision = json.loads(self.stop("sf-coordinator")[0])
        self.assertEqual(decision["decision"], "block")
        self.assertIn("#772", decision["reason"])
        self.assertNotIn("#771", decision["reason"])

    @patch_environment.dict("os.environ", HERDR_TRACKS_ROLE="dispatcher")
    def test_only_transcript_titled_coordinator_is_blocked(self):
        for name in ("sf-coordinator", "front-desk"):
            with self.subTest(coordinator=name):
                self.configure(name)
                self.assert_blocked(self.stop(name)[0])
        self.configure("sf-coordinator")
        for title in ("sf-i771-lead", "another-lead", "sf-i771-reviewer", None):
            with self.subTest(title=title):
                self.assertEqual(self.stop(title)[0], "")

    def test_transcript_titled_non_coordinator_skips_gh(self):
        for title in ("sf-i771-lead", "another-lead", "sf-i771-reviewer", None):
            with self.subTest(title=title):
                self.assertEqual(self.stop(title)[1], [])

    @patch_environment.dict("os.environ", HERDR_TRACKS_ROLE="dispatcher")
    def test_ready_queue_blocks_coordinator_before_first_state(self):
        (self.root / "state.json").unlink()
        self.assert_blocked(self.stop("sf-coordinator")[0])

    @patch_environment.dict("os.environ", HERDR_TRACKS_ROLE="dispatcher")
    def test_reused_plan_still_blocks_coordinator(self):
        out, calls = self.stop("sf-coordinator")
        self.assert_blocked(out)
        self.assertIn("api graphql", calls)
        out, calls = self.stop("sf-coordinator")
        self.assert_blocked(out)
        self.assertEqual(calls, [])


    @patch_environment.dict("os.environ", HERDR_TRACKS_ROLE="dispatcher")
    def test_only_coordinator_blocks_for_ready_issue(self):
        self.configure("front-desk")

        def stop(name):
            return self.run_hook({"hook_event_name": "Stop", "session_name": name, "stop_hook_active": False})

        for name in ("sf-i771-lead", "another-lead", "sf-i771-reviewer", "other-coordinator"):
            with self.subTest(name=name):
                self.assertEqual(stop(name), ("", []))
        self.assert_blocked(stop("front-desk")[0])


class StopHookTest(unittest.TestCase):
    def test_claude_stop_uses_dispatch_state(self):
        ws = "/work space/demo_ws"
        hooks = ws_harness.claude_settings(ws)["hooks"]
        self.assertIn("Stop", hooks)
        commands = [shlex.split(h["command"]) for group in hooks["Stop"]
                    for h in group["hooks"] if h["type"] == "command"]
        script = os.path.join(ws, ".herdr-tracks", "app", "hooks", "coordinator_stop.py")
        self.assertIn(["python3", "-I", script, "--state", os.path.join(ws, ".box", "coord", "state.json")],
                      commands)

    def decide(self, ready, stdin='{"hook_event_name":"Stop"}', state="/s/state.json"):
        return coordinator_stop.decide(stdin, ["--state", state], plan=plan_with(ready))

    def test_blocks_while_expand_would_dispatch(self):
        code, out, _ = self.decide([3, 5])
        self.assertEqual(code, 0)
        d = json.loads(out)
        self.assertEqual(d["decision"], "block")
        self.assertIn("expand", d["reason"])
        self.assertIn("#3", d["reason"])
        self.assertIn("/s/state.json", d["reason"])

    def test_allows_when_nothing_ready(self):
        code, out, _ = self.decide([])
        self.assertEqual((code, out), (0, ""))

    def test_stop_hook_active_lets_the_stop_through(self):
        code, out, err = self.decide([3], stdin='{"hook_event_name":"Stop","stop_hook_active":true}')
        self.assertEqual((code, out), (0, ""))
        self.assertIn("stop_hook_active", err)

    def test_bypass_stop_hook_active_false_or_string_still_blocks(self):
        for stdin in ('{"stop_hook_active":false}', '{"stop_hook_active":"true"}', '{"stop_hook_active":1}'):
            code, out, _ = self.decide([3], stdin=stdin)
            self.assertEqual(json.loads(out)["decision"], "block", stdin)

    def test_bypass_malformed_stdin_still_evaluated(self):
        code, out, _ = self.decide([3], stdin="不是 JSON")
        self.assertEqual(json.loads(out)["decision"], "block")

    def test_plan_error_allows_with_warning(self):
        def boom(state):
            raise RuntimeError("gh 失敗")
        code, out, err = coordinator_stop.decide("{}", ["--state", "/s/x.json"], plan=boom)
        self.assertEqual((code, out), (0, ""))
        self.assertIn("expand", err)

    def test_missing_state_argument_allows(self):
        code, out, err = coordinator_stop.decide("{}", [], plan=plan_with([1]))
        self.assertEqual((code, out), (0, ""))
        self.assertIn("--state", err)

    def test_real_script_without_queue_allows(self):
        tmp = _paths.tmpdir()
        p = subprocess.run([sys.executable, "-I", HOOK, "--state", os.path.join(tmp, "s.json")], input="{}",
                           capture_output=True, text=True, timeout=60)
        self.assertEqual((p.returncode, p.stdout), (0, ""), p.stderr)

    def test_doc_describes_install_and_rule(self):
        with open(DOC, encoding="utf-8") as f:
            text = f.read()
        for needle in ("coordinator_stop.py", '"Stop"', "expand", "--state", "stop_hook_active"):
            self.assertIn(needle, text)


if __name__ == "__main__":
    unittest.main()
