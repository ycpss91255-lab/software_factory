"""init 註冊表項目 issue-lint-since（#242）：既有 issue 豁免門檻由 init 引導式設定寫入，不寫死 231。
檢查：<ws>/.herdr-tracks/settings/issue_lint_since.json 存在且為正整數；缺少是引導式問題，預設值由唯讀 gh 查詢（最大 issue／PR 編號加一）
計算並顯示給使用者確認，agent 不代答、不寫入；非互動環境照 #252 只輸出待回答清單。以假 gh 測試，不連 GitHub。"""
import io
import json
import os
import sys
import unittest
from unittest import mock

from init_helpers import WsCase, complete_marker, init, snapshot

import guided
import init_items
import use_check

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "gates"))
import body_lint  # noqa: E402

NAME = "issue-lint-since"
KEY = "issue_lint_since"


class FakeTTY(io.StringIO):
    def isatty(self):
        return True


def fake_gh(issue=240, pr=241, rc=0):
    """假的唯讀 gh：issue list／pr list 各回最新一筆的編號；記錄呼叫。"""
    calls = []

    def run(args, cwd):
        calls.append((list(args), cwd))
        if rc:
            return rc, "gh: not logged in"
        n = issue if args[0] == "issue" else pr
        return 0, json.dumps([] if n is None else [{"number": n}])
    run.calls = calls
    return run


class Base(WsCase):
    def setUp(self):
        super().setUp()
        init.reset_registry()
        self.addCleanup(init.reset_registry)

    def item(self):
        return [i for i in init.items() if i.name == NAME][0]

    def patch_gh(self, **kw):
        run = fake_gh(**kw)
        p = mock.patch.object(init_items, "run_gh", run)
        p.start()
        self.addCleanup(p.stop)
        return run

    def session(self, text, env=None):
        out = io.StringIO()
        res = guided.session(self.ws, FakeTTY(text), out, home=self.home, items=[self.item()], env={} if env is None else env)
        return res, out.getvalue()


class RegistrationTest(Base):
    def test_item_is_registered_with_one_question_for_the_setting(self):
        it = self.item()
        self.assertEqual([(q.id, q.key) for q in it.questions], [("issue-lint-since", KEY)])

    def test_registering_does_not_query_github(self):
        run = self.patch_gh()
        init.items()
        self.assertEqual(run.calls, [])

    def test_the_hardcoded_231_is_gone_from_the_registry_item(self):
        self.assertNotEqual(self.item().questions[0].default, "231")


class CheckTest(Base):
    def write(self, raw):
        os.makedirs(os.path.dirname(guided.settings_path(self.ws, KEY)), exist_ok=True)
        with open(guided.settings_path(self.ws, KEY), "w", encoding="utf-8") as f:
            f.write(raw)

    def state(self):
        return init.evaluate(self.item(), init.Context(self.ws, self.home)).state

    def test_missing_when_the_file_is_absent(self):
        self.assertEqual(self.state(), "missing")

    def test_done_when_the_value_is_a_positive_integer(self):
        self.write(json.dumps({"key": KEY, "value": "242"}))
        self.assertEqual(self.state(), "done")

    def test_bad_values_are_conflicts_never_done(self):
        for v in ("0", "-5", "abc", "1.5", ""):
            self.write(json.dumps({"key": KEY, "value": v}))
            self.assertEqual(self.state(), "conflict", v)
        self.write("not json")
        self.assertEqual(self.state(), "conflict")


class NextNumberTest(Base):
    def test_default_is_the_largest_issue_or_pr_number_plus_one(self):
        self.patch_gh(issue=240, pr=241)
        self.assertEqual(init_items.next_number_default(self.ws), "242")
        self.patch_gh(issue=300, pr=120)
        self.assertEqual(init_items.next_number_default(self.ws), "301")

    def test_query_is_read_only_and_runs_in_the_repo_src(self):
        run = self.patch_gh()
        init_items.next_number_default(self.ws)
        self.assertEqual(len(run.calls), 2)
        for args, cwd in run.calls:
            self.assertEqual(args[:2] in (["issue", "list"], ["pr", "list"]), True, args)
            for bad in ("create", "edit", "comment", "close", "merge", "api", "-X"):
                self.assertNotIn(bad, args)
            self.assertEqual(cwd, os.path.join(self.ws, "src"))

    def test_empty_repo_starts_at_one(self):
        self.patch_gh(issue=None, pr=None)
        self.assertEqual(init_items.next_number_default(self.ws), "1")

    def test_query_failure_gives_no_default_instead_of_a_guess(self):
        self.patch_gh(rc=1)
        self.assertIsNone(init_items.next_number_default(self.ws))

    def test_garbage_output_gives_no_default(self):
        with mock.patch.object(init_items, "run_gh", lambda a, c: (0, "not json")):
            self.assertIsNone(init_items.next_number_default(self.ws))


class GuidedFlowTest(Base):
    def test_non_interactive_lists_the_question_with_the_computed_default_and_writes_nothing(self):
        self.patch_gh(issue=240, pr=241)
        before = snapshot(self.tmp)
        rows = [r for r in guided.pending_list(self.ws, self.home) if r["item"] == NAME]
        self.assertEqual([(r["key"], r["default"]) for r in rows], [(KEY, "242")])
        self.assertIn("242", guided.render_pending(self.ws, rows))
        self.assertEqual(snapshot(self.tmp), before)

    def test_non_interactive_without_a_query_result_has_no_default(self):
        self.patch_gh(rc=1)
        rows = [r for r in guided.pending_list(self.ws, self.home) if r["item"] == NAME]
        self.assertIsNone(rows[0]["default"])

    def test_enter_accepts_the_computed_default_after_the_user_confirms(self):
        self.patch_gh(issue=240, pr=241)
        res, out = self.session("\ny\n")
        self.assertIn("242", out)
        self.assertEqual(body_lint.issue_lint_since(self.ws), 242)
        self.assertEqual(init.evaluate(self.item(), init.Context(self.ws, self.home)).state, "done")

    def test_the_user_can_type_another_value_and_bad_input_is_asked_again(self):
        self.patch_gh()
        res, out = self.session("0\nabc\n300\ny\n")
        self.assertEqual(body_lint.issue_lint_since(self.ws), 300)

    def test_declined_confirmation_writes_nothing(self):
        self.patch_gh()
        before = snapshot(self.tmp)
        self.session("\nn\n")
        self.assertEqual(snapshot(self.tmp), before)

    def test_without_a_default_enter_does_not_answer(self):
        self.patch_gh(rc=1)
        before = snapshot(self.tmp)
        res, _ = self.session("\n/skip\n")
        self.assertEqual(res["skipped"], ["issue-lint-since"])
        self.assertEqual(snapshot(self.tmp), before)

    def test_agent_environment_is_refused_and_nothing_is_written(self):
        self.patch_gh()
        before = snapshot(self.tmp)
        with self.assertRaises(guided.AgentRefused):
            self.session("\ny\n", env={guided.AGENT_ENV: "1"})
        self.assertEqual(snapshot(self.tmp), before)

    def test_init_apply_never_writes_the_answer(self):
        self.patch_gh()
        plan = init.run(self.ws, dry_run=False, consent=True, home=self.home, only=[NAME])
        self.assertFalse(os.path.exists(guided.settings_path(self.ws, KEY)))
        self.assertEqual([r["action"] for r in plan["items"] if r["name"] == NAME], ["ask"])


class UseGateTest(Base):
    def test_use_is_blocked_until_the_setting_exists(self):
        complete_marker(self.ws, states={NAME: "missing"})
        res = use_check.check(self.ws)
        self.assertFalse(res["ok"])
        self.assertIn(NAME, res["missing"] + res["problems"] + [str(res)])
        complete_marker(self.ws)
        self.assertTrue(use_check.check(self.ws)["ok"])


if __name__ == "__main__":
    unittest.main()
