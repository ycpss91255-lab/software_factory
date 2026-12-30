import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import chdir, redirect_stdout

import _paths  # noqa: F401
import coordinator  # noqa: E402
import decisions  # noqa: E402
import forge_state  # noqa: E402

URL = "https://github.com/o/r/issues/7"


def issue(n, state, body="", title="t", comments=()):
    return {"number": n, "state": state, "title": title, "body": body,
            "comments": [{"author": {"login": a}, "body": b, "url": f"https://github.com/o/r/issues/{n}#issuecomment-{i}"}
                         for i, (a, b) in enumerate(comments, 1)]}


ISSUES = [
    issue(226, "CLOSED", "## 決議\n紅綠分開 commit，先 red 後 green\n", title="TDD 紀律"),
    issue(300, "OPEN", "紅綠分開 commit 的討論還沒定案\n"),
    issue(301, "OPEN", "其他", comments=[("lead-acct", "owner 決定（2026-12-01）\n\n決定：紅綠分開 commit\n\n[decision:owner-abc]\n"),
                                       ("bld", "我覺得紅綠分開 commit 沒必要")]),
]


class LookupTest(unittest.TestCase):
    def setUp(self):
        self.refs = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.refs)
        with open(os.path.join(self.refs, "rules.md"), "w", encoding="utf-8") as f:
            f.write("# 規則\n\n- 紅綠分開 commit（#226）\n- 其他\n")
        with open(os.path.join(self.refs, "notes.txt"), "w", encoding="utf-8") as f:
            f.write("紅綠分開 commit\n")

    def wheres(self, r):
        return [h["where"] for h in r["hits"]]

    def test_searches_references_closed_issues_and_decision_comments(self):
        r = decisions.lookup(["紅綠分開"], self.refs, ISSUES)
        w = self.wheres(r)
        self.assertIn("references/rules.md:3", w)
        self.assertIn("#226:2", w)
        self.assertIn("https://github.com/o/r/issues/301#issuecomment-1", w)
        self.assertEqual(r["sources"], {"references": 1, "issues": 3})

    def test_open_issue_bodies_and_plain_comments_are_not_decisions(self):
        w = self.wheres(decisions.lookup(["紅綠分開"], self.refs, ISSUES))
        self.assertFalse([x for x in w if x.startswith("#300")])
        self.assertNotIn("https://github.com/o/r/issues/301#issuecomment-2", w)

    def test_negated_decision_does_not_match_any_open_issue_line(self):
        for prefix in ("非", "未", "尚未", "待"):
            with self.subTest(prefix=prefix):
                body = f"發版門檻：{prefix}已決定\n候選方案：加跑整合測試"
                result = decisions.lookup(["發版門檻", "候選方案"], self.refs, [issue(300, "OPEN", body)])
                self.assertEqual([], [w for w in self.wheres(result) if w.startswith("#300:")])

    def test_unchecked_item_mentioning_decision_does_not_match_open_issue(self):
        body = "## 包含內容\n- 規模上限（數值於本 issue 決定）\n## 驗收標準\n- [ ] 規模上限數值已決定並寫入文件"
        result = decisions.lookup(["規模上限"], self.refs, [issue(51, "OPEN", body)])
        self.assertEqual([], [w for w in self.wheres(result) if w.startswith("#51:")])

    def test_open_issue_grading_table(self):
        body = "## 包含內容\n1. **分級表**\n| merge | CI，完整測試 |\n已決定：保留必要檢查"
        result = decisions.lookup(["完整測試", "測試分級"], self.refs, [issue(59, "OPEN", body)])
        self.assertIn("#59:3", self.wheres(result))

    def test_open_issue_dated_decision_items(self):
        for dated, inline in (("（2026-11-26）", "（已決定，推翻先前決議）"), ("(2026-11-26)", "(已決定，推翻先前決議)")):
            with self.subTest(dated=dated):
                body = ("## 包含內容\n"
                        "| merge | CI，完整測試 | 必要檢查 |\n"
                        f"6. **release 的重型檢查{inline}**\n"
                        "## 待討論\n"
                        f"- 已決定{dated}：release 加跑系統整合測試\n")
                result = decisions.lookup(["完整測試", "測試分級"], self.refs, [issue(59, "OPEN", body)])
                self.assertIn("#59:2", self.wheres(result))

    def assert_decision_comment_hit(self, marker):
        for prefix in ("", "議題背景\n\n"):
            with self.subTest(marker=marker, prefix=prefix):
                body = f"{prefix}{marker}\n\n發版前執行全量變異測試"
                comments = [("owner", body), ("owner", "正在討論全量變異測試")]
                result = decisions.lookup(["全量變異測試"], self.refs, [issue(16, "OPEN", comments=comments)])
                self.assertIn("https://github.com/o/r/issues/16#issuecomment-1", self.wheres(result))
                self.assertNotIn("https://github.com/o/r/issues/16#issuecomment-2", self.wheres(result))

    def test_revision_comment(self):
        self.assert_decision_comment_hit("Revision 12")

    def test_revision_heading_comment(self):
        self.assert_decision_comment_hit("## Revision 1：owner 已決定，升級為全部 repo 的標準（2026-11-29）")
        self.assert_decision_comment_hit("## Revision 1：owner 已決定，升級為全部 repo 的標準(2026-11-29)")

    def test_owner_heading_comment(self):
        self.assert_decision_comment_hit("## owner 決定（2026-12-05）")
        self.assert_decision_comment_hit("## owner 決定(2026-12-05)")

    def test_owner_heading_with_subject_comment(self):
        self.assert_decision_comment_hit("## owner 決定：決策記錄在 issue，不再新增 ADR（2026-11-29）")
        self.assert_decision_comment_hit("## owner 決定：決策記錄在 issue，不再新增 ADR(2026-11-29)")

    def test_user_decision_comment(self):
        self.assert_decision_comment_hit("使用者決定（2026-12-05）")
        self.assert_decision_comment_hit("使用者決定(2026-12-05)")

    def test_user_supplement_comment(self):
        self.assert_decision_comment_hit("補充（使用者決定）")
        self.assert_decision_comment_hit("補充(使用者決定)")

    def test_target_repo_agents_clause(self):
        with tempfile.TemporaryDirectory() as repo:
            with open(os.path.join(repo, "AGENTS.md"), "w", encoding="utf-8") as f:
                f.write("# 合併規範\n- 發版分支須雙人複核\n")
            with chdir(repo):
                result = decisions.lookup(["雙人複核"], self.refs, [])
            hits = [h["text"] for h in result["hits"] if "AGENTS.md" in h["where"]]
            self.assertIn("- 發版分支須雙人複核", hits)

    def test_dropping_a_source_loses_its_hit(self):
        self.assertNotIn("#226:2", self.wheres(decisions.lookup(["紅綠分開"], self.refs, [])))
        empty = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, empty)
        self.assertNotIn("references/rules.md:3", self.wheres(decisions.lookup(["紅綠分開"], empty, ISSUES)))

    def test_case_insensitive_and_closed_issue_title(self):
        r = decisions.lookup(["tdd"], self.refs, ISSUES)
        self.assertIn("#226 標題", self.wheres(r))

    def test_blank_keywords_are_refused(self):
        for kws in ([], [""], ["  "]):
            with self.subTest(kws=kws):
                with self.assertRaises(ValueError):
                    decisions.lookup(kws, self.refs, ISSUES)

    def test_cli_with_issues_file(self):
        path = os.path.join(self.refs, "issues.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(ISSUES, f)
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = decisions.main(["lookup", "紅綠分開", "--refs", self.refs, "--issues-file", path])
        self.assertEqual(rc, 0)
        self.assertIn("#226:2", self.wheres(json.loads(buf.getvalue())))

    def test_cli_requires_an_issue_source(self):
        with self.assertRaises(SystemExit):
            decisions.main(["lookup", "紅綠分開", "--refs", self.refs])


class ForgeIssuesTest(unittest.TestCase):
    def test_issues_reads_all_issues_read_only(self):
        calls = []

        def gh(*args):
            calls.append(list(args))
            return json.dumps(ISSUES)
        f = forge_state.GitHubForge("o/r", gh, {"lead-acct"})
        self.assertEqual([i["number"] for i in f.issues()], [226, 300, 301])
        self.assertEqual(calls[0][:2], ["issue", "list"])
        self.assertEqual(calls[0][calls[0].index("-R") + 1], "o/r")
        self.assertIn("comments", calls[0][calls[0].index("--json") + 1])
        with self.assertRaises(forge_state.ForgeWriteRefused):
            f._read("issue", "comment", "7")


def looked(keywords=("紅綠分開",), hits=None):
    return {"keywords": list(keywords), "sources": {"references": 3, "issues": 10},
            "hits": hits if hits is not None else [{"where": "references/rules.md:3", "keyword": "紅綠分開", "text": "紅綠分開 commit"}]}


class RelayLookupTest(unittest.TestCase):
    Q = "紅綠分開 commit 是否可以合併成一個？"

    def test_only_internal_coordinator_notice_can_omit_classification(self):
        self.assertEqual(coordinator.relay_to_user(f"needs-coordinator #7 {URL}"),
                         f"issue #7 需要 coordinator 依 contract 決定，請見 {URL}")
        for label in ("needs-coordinator", "needs-info", "ready-for-human"):
            with self.subTest(label=label):
                line = f"{label} #7 {URL}"
                msg = coordinator.relay_to_user(line, self.Q, looked(), decision_kind="preference")
                self.assertIn(self.Q, msg)
                self.assertIn("已查：", msg)
                with self.assertRaises(ValueError) as rejected:
                    coordinator.relay_to_user(line, self.Q, looked())
                for token in ("--decision-kind", "preference", "--is-defect"):
                    self.assertIn(token, str(rejected.exception))

    def test_relay_carries_the_lookup_result(self):
        msg = coordinator.relay_to_user(f"needs-decision #7 {URL}", question=self.Q, decision_kind="preference",
                                        lookup=looked())
        self.assertIn("#7", msg)
        self.assertIn(URL, msg)
        self.assertIn("已查：", msg)
        self.assertIn("references/rules.md:3", msg)

    def test_zero_hits_still_relays(self):
        msg = coordinator.relay_to_user(f"needs-info #7 {URL}", question=self.Q, lookup=looked(hits=[]),
                                        decision_kind="seam_change")
        self.assertIn("無命中", msg)

    def test_bypass_missing_lookup_is_refused(self):
        for kw in ({}, {"question": self.Q}, {"lookup": looked()}):
            with self.subTest(kw=list(kw)):
                with self.assertRaises(ValueError):
                    coordinator.relay_to_user(f"needs-decision #7 {URL}", decision_kind="preference", **kw)

    def test_bypass_empty_lookup_is_refused(self):
        for lk in ({}, looked(keywords=()), looked(keywords=("  ",)), {"keywords": ["紅綠分開"], "hits": []},
                   dict(looked(), sources={"references": 0, "issues": 10}), dict(looked(), sources={"references": 3}),
                   dict(looked(), sources={"references": 3, "issues": 0})):
            with self.subTest(lk=lk):
                with self.assertRaises(ValueError):
                    coordinator.relay_to_user(f"ready-for-human #7 {URL}", question=self.Q, lookup=lk,
                                              decision_kind="preference")

    def test_bypass_lookup_unrelated_to_question_is_refused(self):
        with self.assertRaises(ValueError):
            coordinator.relay_to_user(f"needs-decision #7 {URL}", question=self.Q, decision_kind="preference",
                                      lookup=looked(keywords=("docker",)))

    def test_needs_coordinator_without_question_stays_internal(self):
        self.assertIn(coordinator.COORDINATOR_ASK, coordinator.relay_to_user(f"needs-coordinator #7 {URL}"))
        with self.assertRaises(ValueError):
            coordinator.relay_to_user(f"needs-coordinator #7 {URL}", question=self.Q, decision_kind="preference")

    def test_cli_relay_refuses_without_matching_lookup(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        path = os.path.join(d, "lookup.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(looked(keywords=("docker",)), f)
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = coordinator.main(["relay", "--line", f"needs-decision #7 {URL}", "--question", self.Q, "--lookup-file", path,
                                   "--decision-kind", "preference"])
        self.assertEqual(rc, 1)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(looked(), f)
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = coordinator.main(["relay", "--line", f"needs-decision #7 {URL}", "--question", self.Q, "--lookup-file", path,
                                   "--decision-kind", "preference"])
        self.assertEqual(rc, 0)
        self.assertIn("已查：", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
