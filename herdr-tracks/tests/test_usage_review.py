import json
import unittest

import test_usage


class ReviewUsageTest(unittest.TestCase):
    def test_first_user_task_assigns_workspace_review_sessions(self):
        fixture = test_usage.UsageTest()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        folder = fixture.home / ".codex/sessions/2026/12/22"
        folder.mkdir(parents=True)
        stamp = "2026-12-22T01:00:00Z"
        box = fixture.ws / ".box"
        for axis, size in (("spec", 20), ("standards", 50)):
            task = f"{box}/sf-i7-review-{axis}-r2.task.md"
            total = dict(input_tokens=size, cached_input_tokens=5, output_tokens=3, total_tokens=size + 3)
            rows = [
                dict(type="session_meta", timestamp=stamp, payload=dict(id=axis, cwd=str(fixture.ws))),
                test_usage.codex_message(stamp, 8, f"參考 {box}/sf-i70-builder.task.md", role="developer"),
                test_usage.codex_message(stamp, 10, "環境說明，不含任務檔名"),
                test_usage.codex_message(stamp, 12, f"請完整閱讀並執行 {task}。完成後寫結果檔"),
                test_usage.codex_message(stamp, 14, f"另見 {box}/sf-i70-tester.task.md"),
                dict(type="event_msg", timestamp=stamp,
                     payload=dict(type="token_count", info=dict(total_token_usage=total))),
            ]
            (folder / f"rollout-{axis}.jsonl").write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
        data = fixture.report("--issue", "7")
        self.assertEqual({role: (row["sessions"], row["tokens"]) for role, row in data["roles"].items()},
                         {"reviewer-spec": (1, 23), "reviewer-standards": (1, 53)})
        self.assertEqual(data["total"]["tokens"], 76)
