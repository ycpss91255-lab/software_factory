import io
import json
from contextlib import redirect_stdout

from test_expand import Env, FakeGh, issue, setUpModule
import coordinator
import forge_state


def waiting():
    data = issue(790, body="## 驗收標準\n- [ ] 部署後由 coordinator 實測\n\nBlocked by #801",
                 blocked_by=[(801, "OPEN")])
    data.update(labels=[{"name": "等待啟用"}], comments=[
        {"author": {"login": "lead-acct"}, "body": "PR #800 已合併，等待啟用，受 #801 阻擋。"}])
    return data


class WaitingGh(FakeGh):
    def __call__(self, *args):
        out = super().__call__(*args)
        if args[:3] == ("issue", "view", "790"):
            return json.dumps(waiting())
        data = json.loads(out)
        node = data.get("data", {}).get("repository", {}).get("issue", {})
        for key in ("labels", "comments"):
            if key in node:
                node[key] = {"nodes": node[key]}
        return json.dumps(data)


class ActivationQueue(Env):
    def refreshed(self, data, now):
        def read(*args):
            if args[:2] == ("pr", "view"):
                return json.dumps({"state": "MERGED"})
            return json.dumps([data] if args[1] == "list" else data)

        stream = io.StringIO()
        with redirect_stdout(stream):
            rc = coordinator.main(["status", "--state", self.state, "--refresh"], run=self.herdr,
                                  forge=forge_state.GitHubForge("o/r", read, {"lead-acct"}), now=now)
        self.assertEqual(rc, 0, stream.getvalue())
        return stream.getvalue()

    def test_expand_prioritizes_activation_blocker(self):
        self.gh = FakeGh({790: issue(790)})
        rc, out, err = self.batch("790")
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(self.launched, [790])
        self.refreshed(waiting(), 101)
        self.CAP = 0
        self.gh = WaitingGh({10: issue(10), 20: issue(20, blocked_by=[(10, "OPEN")]), 790: waiting(),
                             801: issue(801), 900: issue(900)})
        rc, out, err = self.batch("10,20,801,900")
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(self.launched, [790])
        self.CAP = 1
        rc, out, err = self.call("expand", "--state", self.state, "--dry-run")
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(self.summary(out)["ready"], [801])

    def after_final_handoff(self):
        self.gh = FakeGh({790: issue(790)})
        rc, out, err = self.batch("790")
        self.assertEqual(rc, 0, out + err)
        block = {"phase": "report", "role": "supervisor", "issue": 790, "pr": 800, "head_sha": "a" * 40,
                 "status": "ok", "decisions": [], "blockers": [], "next": "", "task_hash": "abcdef0123456789"}
        data = waiting()
        data["comments"].append({"author": {"login": "lead-acct"},
                                 "body": "結論：PR #800 已合併。\n\n```json\n" + json.dumps(block) + "\n```"})
        return data

    def test_status_keeps_waiting_until_closed_with_test_result(self):
        data = self.after_final_handoff()
        for now in (101, 102):
            with self.subTest(now=now):
                out = self.refreshed(data, now)
                self.assertIn("等待啟用", out)
                self.assertIn("#801", out)
        data["comments"].append({"author": {"login": "lead-acct"},
                                 "body": "部署後由 coordinator 實測結果：執行 `grep -c policy_guard.py .codex/hooks.json`，輸出 1。"})
        data.update(state="CLOSED", labels=[])
        out = self.refreshed(data, 103)
        self.assertIn("| #790 | 完成 |", out)
        self.assertNotIn("等待啟用", out)

    def test_closed_with_result_quoting_merge_notice_completes(self):
        data = self.after_final_handoff()
        self.assertIn("等待啟用", self.refreshed(data, 101))
        data["comments"].append({"author": {"login": "lead-acct"}, "body":
                                 "> PR #800 已合併，等待啟用，受 #801 阻擋。\n\n"
                                 "實測結果：執行 `grep -c policy_guard.py .codex/hooks.json`，輸出 1。"})
        data.update(state="CLOSED", labels=[])
        self.assertIn("| #790 | 完成 |", self.refreshed(data, 102))

    def assert_closed_without_result_waits(self, comment=None):
        data = self.after_final_handoff()
        self.assertIn("等待啟用", self.refreshed(data, 101))
        if comment:
            data["comments"].append({"author": {"login": "lead-acct"}, "body": comment})
        data.update(state="CLOSED", labels=[])
        out = self.refreshed(data, 102)
        self.assertNotIn("| #790 | 完成 |", out)
        self.assertIn("等待啟用", out)
        self.assertIn("#801", out)

    def test_closed_without_result_still_waits(self):
        self.assert_closed_without_result_waits()

    def test_closed_with_only_done_still_waits(self):
        self.assert_closed_without_result_waits("完成")

    def test_closed_with_tested_claim_but_no_result_still_waits(self):
        self.assert_closed_without_result_waits("部署後由 coordinator 實測完成。")

    def test_closed_with_quoted_template_still_waits(self):
        self.assert_closed_without_result_waits(
            "> 部署後由 coordinator 實測結果：執行 `<指令>`，輸出 <結果>。")

    def test_closed_with_pending_output_still_waits(self):
        self.assert_closed_without_result_waits(
            "部署後由 coordinator 實測結果：`grep -c policy_guard.py .codex/hooks.json` 尚未執行，輸出待補。")

    def test_closed_with_inline_template_still_waits(self):
        self.assert_closed_without_result_waits(
            "尚未部署，之後補上「實測結果：執行 `<指令>`，輸出 <結果>」。")

    def test_closed_with_command_not_yet_run_still_waits(self):
        self.assert_closed_without_result_waits("實測結果：尚未執行 `grep -c x y`，輸出待補。")

    def test_closed_with_unexecuted_output_still_waits(self):
        self.assert_closed_without_result_waits(
            "部署後由 coordinator 實測結果：執行 `grep -c policy_guard.py .codex/hooks.json`，輸出 尚未執行。")

    def test_closed_with_backticked_output_placeholder_still_waits(self):
        self.assert_closed_without_result_waits(
            "部署後由 coordinator 實測結果：執行 `grep -c policy_guard.py .codex/hooks.json`，輸出 `<結果>`。")

    def test_closed_with_output_to_be_filled_still_waits(self):
        self.assert_closed_without_result_waits(
            "部署後由 coordinator 實測結果：執行 `grep -c policy_guard.py .codex/hooks.json`，輸出 待補。")

    def test_closed_blocker_does_not_complete_untested_feature(self):
        data = self.after_final_handoff()
        data["blockedBy"]["nodes"][0]["state"] = "CLOSED"
        for now, state in ((101, "OPEN"), (102, "CLOSED")):
            with self.subTest(state=state):
                data.update(state=state)
                out = self.refreshed(data, now)
                self.assertNotIn("| #790 | 完成 |", out)
                self.assertIn("| #790 | 等待啟用 |", out)

    def test_status_lists_waiting_feature_and_blocker(self):
        self.gh = FakeGh({790: issue(790)})
        rc, out, err = self.batch("790")
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(self.launched, [790])

        def read(*args):
            if args[:2] == ("pr", "view"):
                return json.dumps({"state": "MERGED"})
            return json.dumps([waiting()] if args[1] == "list" else waiting())

        stream = io.StringIO()
        with redirect_stdout(stream):
            rc = coordinator.main(["status", "--state", self.state, "--refresh"], run=self.herdr,
                                  forge=forge_state.GitHubForge("o/r", read, {"lead-acct"}), now=101)
        self.assertEqual(rc, 0)
        self.assertIn("#790", stream.getvalue())
        self.assertIn("等待啟用", stream.getvalue())
        self.assertIn("#801", stream.getvalue())
