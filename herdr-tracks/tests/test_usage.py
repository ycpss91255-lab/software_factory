from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import _paths  # noqa: F401


def codex_message(stamp, ordinal, text, role="user"):
    return dict(type="response_item", timestamp=stamp, ordinal=ordinal, metadata={},
                payload=dict(type="message", id=f"msg_{ordinal}", role=role,
                             content=[dict(type="input_text", text=text)],
                             internal_chat_message_metadata_passthrough={}))


class UsageTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / "private-account"
        self.ws = self.home / "sf_ws"
        (self.ws / ".box").mkdir(parents=True)

    def claude(self, sid, issue=39, ws=None, role="builder", size=10):
        ws = ws or self.ws
        cwd = ws / "worktree" / str(issue) / "demo"
        cwd.mkdir(parents=True, exist_ok=True)
        folder = self.home / ".claude/projects" / str(cwd).replace("/", "-")
        folder.mkdir(parents=True, exist_ok=True)
        base = dict(cwd=str(cwd), sessionId=sid, timestamp="2026-12-22T01:00:00Z")
        prompt = f"private-dialog {ws}/.box/sf-i{issue}-{role}.task.md" if role else "private-dialog"
        user = dict(base, type="user", message=dict(role="user", content=prompt))
        usage = dict(input_tokens=size, cache_creation_input_tokens=2, cache_read_input_tokens=8,
                     output_tokens=4)
        msg = dict(id="msg-" + sid, role="assistant", usage=usage,
                   content=[dict(type="text", text="Bearer fake-secret")])
        reply = dict(base, type="assistant", message=msg)
        rows = [json.dumps(user), json.dumps(reply), "{invalid", json.dumps(dict(reply, uuid="other"))]
        (folder / f"{sid}.jsonl").write_text("\n".join(rows) + "\n", encoding="utf-8")
        (folder / "empty.jsonl").touch()

    def report(self, *args, timeout=15):
        script = Path(__file__).resolve().parents[1] / "use/usage.py"
        env = dict(os.environ, HOME=str(self.home), USERPROFILE=str(self.home),
                   CODEX_HOME=str(self.home / ".codex"), CLAUDE_CONFIG_DIR=str(self.home / ".claude"))
        proc = subprocess.run([sys.executable, "-I", str(script), "--ws", str(self.ws), "--json", *args],
                              env=env, capture_output=True, text=True, timeout=timeout)
        self.assertEqual(proc.returncode, 0, proc.stderr.replace(str(script), "usage.py"))
        for value in (str(self.home), "private-account", "private-dialog", "fake-secret"):
            self.assertNotIn(value, proc.stdout + proc.stderr)
        return json.loads(proc.stdout)

    def test_large_unrelated_session_skips_per_line_parsing(self):
        self.claude("inside", issue=913)
        expected = self.report("--issue", "913", timeout=3)
        self.assertEqual(expected["roles"]["builder"]["calls"], 1)
        self.assertEqual(expected["total"]["tokens"], 24)
        folder = self.home / ".claude/projects/other"
        folder.mkdir(parents=True)
        block = b'{"type":"assistant","sessionId":"outside","cwd":"/other","message":{"usage":{}}}\n' * 1000
        with (folder / "outside.jsonl").open("wb") as stream:
            for _ in range(1000):
                stream.write(block)
        try:
            data = self.report("--issue", "913", timeout=3)
        except subprocess.TimeoutExpired:
            self.fail("加入一百萬行工作區外紀錄後，CLI 未在 3 秒內回傳彙整表")
        self.assertEqual(data, expected)

    def test_since_skips_large_session_last_modified_earlier(self):
        self.claude("inside", issue=913)
        window = ("--issue", "913", "--since", "2026-12-21T00:00:00Z")
        expected = self.report(*window, timeout=3)
        self.assertEqual(expected["roles"]["builder"]["calls"], 1)
        self.assertEqual(expected["total"]["tokens"], 24)
        folder = self.home / ".claude/projects/old"
        folder.mkdir(parents=True)
        row = dict(type="assistant", sessionId="old", cwd=str(self.ws), timestamp="2026-12-19T01:00:00Z",
                   message=dict(id="old", usage=dict(input_tokens=10, output_tokens=1)))
        block = (json.dumps(row) + "\n").encode() * 1000
        path = folder / "old.jsonl"
        with path.open("wb") as stream:
            for _ in range(1000):
                stream.write(block)
        modified = datetime(2026, 12, 20, tzinfo=timezone.utc).timestamp()
        os.utime(path, (modified, modified))
        try:
            data = self.report(*window, timeout=3)
        except subprocess.TimeoutExpired:
            self.fail("加入最後修改時間早於 --since 的一百萬行紀錄後，CLI 未在 3 秒內回傳彙整表")
        self.assertEqual(data, expected)

    def test_escaped_workspace_path_is_counted(self):
        self.ws = self.home / "工作區"
        (self.ws / ".box").mkdir(parents=True)
        folder = self.home / ".claude/projects/escaped"
        folder.mkdir(parents=True)
        for sid, size, ascii_only, slash in (("slash", 10, False, "\\/"), ("unicode", 30, True, "/")):
            row = dict(type="assistant", sessionId=sid, cwd=str(self.ws / "worktree/913/demo"),
                       timestamp="2026-12-22T01:00:00Z",
                       message=dict(id=sid, usage=dict(input_tokens=size, output_tokens=1)))
            text = json.dumps(row, ensure_ascii=ascii_only).replace("/", slash)
            self.assertNotIn(str(self.ws), text)
            (folder / f"{sid}.jsonl").write_text(text + "\n", encoding="utf-8")
        total = self.report("--issue", "913")["total"]
        self.assertEqual((total.get("sessions"), total.get("calls"), total.get("tokens")), (2, 2, 42))

    def test_coordinator_counts_only_calls_inside_workspace(self):
        folder = self.home / ".claude/projects/other"
        folder.mkdir(parents=True)
        rows = [dict(type="custom-title", customTitle="sf-coordinator", sessionId="moving")]
        for i, cwd in enumerate((self.home, self.ws, None, self.home, None)):
            row = dict(type="assistant", sessionId="moving", timestamp=f"2026-12-22T01:00:0{i}Z",
                       message=dict(id=f"m{i}", usage=dict(input_tokens=10*i, output_tokens=1)))
            if cwd is not None:
                row["cwd"] = str(cwd)
            rows.append(row)
        rows.insert(3, rows[2])
        (folder / "moving.jsonl").write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
        data = self.report("--issue", "913")
        coordinator = data["coordinator"]
        self.assertEqual((coordinator.get("calls"), coordinator.get("tokens")), (2, 32))
        self.assertEqual(data["total"], {"status": "沒有資料"})
        self.assertEqual(data["unassigned"], {"status": "沒有資料"})

    def test_codex_outside_calls_advance_baseline(self):
        folder = self.home / ".codex/sessions/2026/12/22"
        folder.mkdir(parents=True)
        rows = [dict(type="session_meta", payload=dict(id="round", cwd=str(self.ws))),
                codex_message("2026-12-22T00:00:00Z", 1, f"{self.ws}/.box/sf-i913-tester.task.md")]
        for n, cwd in ((1, self.ws), (4, self.home), (6, self.ws)):
            rows.append(dict(type="turn_context", payload=dict(cwd=str(cwd))))
            total = dict(input_tokens=20*n, cached_input_tokens=5*n, output_tokens=3*n, total_tokens=23*n)
            rows.append(dict(type="event_msg", timestamp=f"2026-12-22T01:00:0{n}Z",
                             payload=dict(type="token_count", info=dict(total_token_usage=total))))
        (folder / "rollout-round.jsonl").write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
        data = self.report("--issue", "913")
        row = data["roles"]["tester"]
        self.assertEqual((row["calls"], row["uncached_input"], row["cached_input"], row["output"]),
                         (2, 45, 15, 9))
        self.assertEqual(data["total"]["tokens"], 69)

    def test_codex_started_outside_counts_after_entering_workspace(self):
        folder = self.home / ".codex/sessions/2026/12/22"
        folder.mkdir(parents=True)
        rows = [dict(type="session_meta", payload=dict(id="entering", cwd=str(self.home))),
                codex_message("2026-12-22T00:00:00Z", 1, f"{self.ws}/.box/sf-i913-tester.task.md")]
        for n in (3, 7):
            total = dict(input_tokens=20*n, cached_input_tokens=5*n, output_tokens=3*n, total_tokens=23*n)
            rows.append(dict(type="event_msg", timestamp=f"2026-12-22T01:00:0{n}Z",
                             payload=dict(type="token_count", info=dict(total_token_usage=total))))
        rows.insert(3, dict(type="turn_context", payload=dict(cwd=str(self.ws))))
        (folder / "rollout-entering.jsonl").write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
        data = self.report("--issue", "913")
        row = data["roles"].get("tester", {})
        self.assertEqual((row.get("calls"), row.get("uncached_input"), row.get("cached_input"), row.get("output")),
                         (1, 60, 20, 12))
        self.assertEqual(data["total"]["tokens"], 92)

    def test_session_entering_worktree_is_charged_to_its_issue(self):
        folder = self.home / ".claude/projects/other"
        folder.mkdir(parents=True)
        rows = [dict(type="assistant", sessionId="visitor", cwd=str(cwd), timestamp=f"2026-12-22T01:00:0{i}Z",
                     message=dict(id=f"v{i}", usage=dict(input_tokens=size, output_tokens=1)))
                for i, (cwd, size) in enumerate(((self.home, 100), (self.ws / "worktree/913/demo", 20),
                                                 (self.home, 400)))]
        (folder / "visitor.jsonl").write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
        data = self.report("--issue", "913")
        row = data["roles"].get("未歸類", {})
        self.assertEqual((row.get("calls"), row.get("tokens")), (1, 21))
        self.assertEqual(data["unassigned"], {"status": "沒有資料"})

    def test_issue_rollup(self):
        self.claude("first")
        self.claude("second", size=20)
        self.claude("unknown", role=None)
        self.claude("near", issue=395)
        self.claude("foreign", ws=self.home / "other_ws")
        data = self.report("--issue", "39")
        row = data["roles"]["builder"]
        self.assertEqual((row["sessions"], row["calls"], row["uncached_input"], row["cached_input"],
                          row["output"], row["avg_input"], row["avg_opening_input"]), (2, 2, 34, 16, 8, 25, 25))
        self.assertEqual(data["roles"]["未歸類"]["sessions"], 1)
        self.assertEqual(data["total"]["tokens"], 82)

    def test_codex_window(self):
        folder = self.home / ".codex/sessions/2026/12/22"
        folder.mkdir(parents=True)
        cwd = self.ws / "worktree/39/demo"
        cwd.mkdir(parents=True)
        rows = [dict(type="session_meta", timestamp="2026-12-22T00:00:00Z",
                     payload=dict(id="round", cwd=str(cwd))),
                codex_message("2026-12-22T00:00:00Z", 10, "環境說明"),
                codex_message("2026-12-22T00:00:01Z", 12, f"請執行 {self.ws}/.box/sf-i39-tester.task.md。")]
        for hour, n in enumerate((1, 3, 6, 10)):
            total = dict(input_tokens=20*n, cached_input_tokens=5*n, output_tokens=3*n, total_tokens=23*n)
            rows.append(dict(type="event_msg", timestamp=f"2026-12-22T0{hour}:10:00Z",
                             payload=dict(type="token_count", info=dict(total_token_usage=total))))
        (folder / "rollout-round.jsonl").write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
        data = self.report("--issue", "39", "--since", "2026-12-22T01:00:00Z", "--until", "2026-12-22T03:00:00Z")
        row = data["roles"]["tester"]
        self.assertEqual((row["calls"], row["uncached_input"], row["cached_input"], row["output"]),
                         (2, 75, 25, 15))
        self.assertEqual(data["total"]["tokens"], 115)

    def test_dispatch_precedence_and_separate_coordinator(self):
        self.claude("assigned")
        self.claude("shared")
        records = [dict(session_id="assigned", issue=39, role="tester", kind="claude"),
                   dict(session_id="shared", issue=None, role="coordinator", kind="claude"),
                   dict(session_id="research", issue=39, role="researcher", kind="agy")]
        (self.ws / ".box/usage-sessions.jsonl").write_text("\n".join(map(json.dumps, records)), encoding="utf-8")
        data = self.report("--issue", "39")
        self.assertEqual(data["roles"]["tester"]["sessions"], 1)
        self.assertEqual(data["roles"]["researcher"]["status"], "沒有資料")
        self.assertEqual(data["coordinator"]["tokens"], 24)
        self.assertEqual(data["total"]["tokens"], 24)

    def test_issue_median(self):
        self.claude("a")
        self.claude("b", issue=395, size=20)
        self.claude("c", issue=395, size=20)
        self.claude("d", issue=41, size=100)
        self.assertEqual(self.report("--median")["median_tokens"], 68)
