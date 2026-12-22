import json
import unittest

import _paths  # noqa: F401
import test_usage


class UsageRoundsTest(unittest.TestCase):
    def setUp(self):
        self.fixture = test_usage.UsageTest()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.ws = self.fixture.ws

    def claude(self, sid, cwd, task, calls):
        cwd.mkdir(parents=True, exist_ok=True)
        folder = self.fixture.home / ".claude/projects" / str(cwd).replace("/", "-")
        folder.mkdir(parents=True, exist_ok=True)
        base = dict(cwd=str(cwd), sessionId=sid)
        rows = [dict(base, type="user", timestamp="2026-12-22T00:30:00Z",
                     message=dict(role="user", content=f"private-dialog {self.ws}/.box/{task}.task.md"))]
        for n, (stamp, fresh, cached, output) in enumerate(calls):
            usage = dict(input_tokens=fresh, cache_creation_input_tokens=0, cache_read_input_tokens=cached,
                         output_tokens=output)
            rows.append(dict(base, type="assistant", timestamp=stamp,
                             message=dict(id=f"msg-{sid}-{n}", role="assistant", usage=usage, content=[])))
        (folder / f"{sid}.jsonl").write_text("\n".join(map(json.dumps, rows)) + "\n", encoding="utf-8")

    def test_round_suffix_and_shared_cwd_keep_role(self):
        worktree = self.ws / "worktree/39/demo"
        stamp = "2026-12-22T01:00:00Z"
        self.claude("writer-1", worktree, "sf-i39-test-writer", [(stamp, 10, 0, 1)])
        self.claude("writer-2", worktree, "sf-i39-test-writer-r2", [(stamp, 20, 0, 1)])
        self.claude("tester-3", self.ws / "src", "sf-i39-tester-r3", [(stamp, 40, 0, 1)])
        self.claude("near", self.ws / "src", "sf-i395-tester", [(stamp, 80, 0, 1)])
        data = self.fixture.report("--issue", "39")
        roles = {name.replace("-", "_"): row for name, row in data["roles"].items()}
        self.assertEqual((roles["test_writer"]["sessions"], roles["test_writer"]["uncached_input"]), (2, 30))
        self.assertEqual((roles["tester"]["sessions"], roles["tester"]["uncached_input"]), (1, 40))
        self.assertEqual(roles.get("未歸類", {}).get("sessions", 0), 0)
        self.assertEqual(data["total"]["tokens"], 73)

    def test_coordinator_mention_does_not_charge_issue(self):
        stamp = "2026-12-22T01:00:00Z"
        self.claude("shared", self.ws, "sf-i39-builder", [(stamp, 30, 5, 2)])
        path = next((self.fixture.home / ".claude/projects").rglob("shared.jsonl"))
        title = dict(type="custom-title", customTitle="sf-coordinator", sessionId="shared")
        path.write_text(json.dumps(title) + "\n" + path.read_text(encoding="utf-8"), encoding="utf-8")
        self.fixture.claude("actual")
        data = self.fixture.report("--issue", "39")
        self.assertEqual((data["coordinator"].get("tokens"), data["total"]["tokens"],
                          data["roles"]["builder"]["sessions"]), (37, 24, 1))

    def test_average_call_differs_from_average_opening(self):
        worktree = self.ws / "worktree/39/demo"
        self.claude("long", worktree, "sf-i39-builder",
                    [("2026-12-22T01:00:00Z", 10, 20, 1), ("2026-12-22T01:05:00Z", 50, 40, 1)])
        self.claude("short", worktree, "sf-i39-builder", [("2026-12-22T01:00:00Z", 60, 0, 1)])
        row = self.fixture.report("--issue", "39")["roles"]["builder"]
        self.assertEqual((row["sessions"], row["calls"], row["avg_input"], row["avg_opening_input"]),
                         (2, 3, 60, 45))

    def test_claude_calls_outside_window_are_excluded(self):
        worktree = self.ws / "worktree/39/demo"
        self.claude("spanning", worktree, "sf-i39-builder",
                    [("2026-12-22T01:00:00Z", 100, 0, 1), ("2026-12-22T02:30:00Z", 7, 5, 3),
                     ("2026-12-22T04:00:00Z", 1000, 0, 1)])
        data = self.fixture.report("--issue", "39", "--since", "2026-12-22T02:00:00Z",
                                   "--until", "2026-12-22T03:00:00Z")
        row = data["roles"]["builder"]
        self.assertEqual((row["sessions"], row["calls"], row["uncached_input"], row["cached_input"], row["output"]),
                         (1, 1, 7, 5, 3))
        self.assertEqual(data["total"]["tokens"], 15)

    def codex(self, sid, ws, issue, totals):
        folder = self.fixture.home / ".codex/sessions/2026/12/22"
        folder.mkdir(parents=True, exist_ok=True)
        cwd = ws / "worktree" / str(issue) / "demo"
        cwd.mkdir(parents=True, exist_ok=True)
        stamp = "2026-12-22T01:00:00Z"
        message = f"private-dialog {ws}/.box/sf-i{issue}-builder.task.md"
        lines = [json.dumps(dict(type="session_meta", timestamp=stamp, payload=dict(id=sid, cwd=str(cwd)))),
                 json.dumps(dict(type="event_msg", timestamp=stamp,
                                 payload=dict(type="user_message", message=message)))]
        for fresh, cached, output in totals:
            total = dict(input_tokens=fresh + cached, cached_input_tokens=cached, output_tokens=output,
                         total_tokens=fresh + cached + output)
            lines += [json.dumps(dict(type="event_msg", timestamp=stamp,
                                      payload=dict(type="token_count", info=dict(total_token_usage=total)))),
                      "{invalid"]
        (folder / f"rollout-{sid}.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
        (folder / "rollout-empty.jsonl").touch()

    def test_codex_damage_repeats_and_other_sources_are_ignored(self):
        self.codex("own", self.ws, 39, [(15, 5, 3), (15, 5, 3), (40, 10, 8)])
        self.codex("near", self.ws, 395, [(100, 0, 1)])
        self.codex("foreign", self.fixture.home / "other_ws", 39, [(1000, 0, 1)])
        data = self.fixture.report("--issue", "39")
        row = data["roles"]["builder"]
        self.assertEqual((row["sessions"], row["calls"], row["uncached_input"], row["cached_input"], row["output"]),
                         (1, 2, 40, 10, 8))
        self.assertEqual(data["total"]["tokens"], 58)
