import io as _io
import json
import os
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

import _paths  # noqa: F401
from init_helpers import complete_marker  # noqa: E402
import lead  # noqa: E402
import lead_run  # noqa: E402
import report  # noqa: E402

URL = "https://example.invalid/org/repo/issues/7"
CMT = URL + "#issuecomment-9"
HOME_PATH = "/ho" + "me/someone"


def setUpModule():
    from init_helpers import fake_gh_login
    fake_gh_login()


class FakeIO:
    def __init__(self, results=(), fail=()):
        self.results = list(results)
        self.fail = set(fail)
        self.log = []
        self.comments = []

    def _maybe(self, name):
        if name in self.fail:
            raise RuntimeError(f"{name} 失敗")

    def issue_url(self, issue):
        self._maybe("issue_url")
        return f"https://example.invalid/org/repo/issues/{issue}"

    def verify(self, issue):
        self.log.append("verify")
        r = self.results.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    def fix(self, issue, feedback):
        self.log.append(("fix", feedback))

    def record_decision(self, issue, decision):
        self.log.append(("decision", decision["kind"]))

    def merge(self, issue):
        return {"pr": 12, "head_sha": "abc1234"}

    def cleanup(self, issue):
        self.log.append("cleanup")

    def comment(self, issue, body):
        self._maybe("comment")
        self.comments.append(body)
        self.log.append("comment")
        return CMT

    def add_label(self, issue, label):
        self._maybe("add_label")
        self.log.append(("label", label))

    def notify(self, line):
        self._maybe("notify")
        self.log.append(("notify", line))


def decision(kind, question="需要決定", options=None, recommendation=None):
    return {"decision": {"kind": kind, "question": question, "options": options, "recommendation": recommendation}}


class FillDefaultsTest(unittest.TestCase):
    BASE = {"kind": "needs_decision", "issue": 7, "url": URL, "question": "要不要改範圍？"}

    def test_missing_options_and_recommendation_are_filled(self):
        e = report.fill_escalation_defaults({**self.BASE, "options": None, "recommendation": None})
        self.assertEqual(report.validate_escalation(e), [])
        self.assertGreaterEqual(len(e["options"]), 2)
        self.assertTrue(e["recommendation"])

    def test_partial_option_gets_default_impact(self):
        e = report.fill_escalation_defaults({**self.BASE, "options": [{"name": "照辦"}, "不照辦"], "recommendation": "照辦"})
        self.assertEqual(report.validate_escalation(e), [])
        self.assertTrue(all(o["name"] and o["impact"] for o in e["options"]))

    def test_empty_question_gets_default(self):
        e = report.fill_escalation_defaults({**self.BASE, "question": "", "options": None})
        self.assertTrue(e["question"])
        self.assertEqual(report.validate_escalation(e), [])

    def test_seam_change_gets_seam_specific_options(self):
        e = report.fill_escalation_defaults({**self.BASE, "decision_kind": "seam_change", "options": None})
        names = " ".join(o["name"] for o in e["options"])
        self.assertIn("Test seams", names)
        self.assertIn("Test seams", e["recommendation"])

    def test_valid_input_is_unchanged_and_not_mutated(self):
        src = {**self.BASE, "options": [{"name": "甲", "impact": "x"}, {"name": "乙", "impact": "y"}], "recommendation": "甲"}
        before = json.dumps(src, sort_keys=True)
        e = report.fill_escalation_defaults(src)
        self.assertEqual(e["options"], src["options"])
        self.assertEqual(e["recommendation"], "甲")
        self.assertEqual(json.dumps(src, sort_keys=True), before)

    def test_other_kinds_only_get_question_default(self):
        e = report.fill_escalation_defaults({"kind": "unrecoverable", "issue": 7, "url": URL, "question": ""})
        self.assertEqual(report.validate_escalation(e), [])
        self.assertNotIn("options", e)


class RunIssueEscalationTest(unittest.TestCase):
    def test_seam_change_without_options_does_not_raise(self):
        io = FakeIO([decision("seam_change", "Test seams 缺漏")])
        res = lead.run_issue(7, io)
        self.assertEqual(res["status"], "needs-decision")
        self.assertIn("comment", io.log)
        self.assertIn(("label", "needs-info"), io.log)
        self.assertIn("Test seams", io.comments[0])
        self.assertIn("選項", io.comments[0])
        self.assertIn("建議", io.comments[0])

    def test_unknown_decision_kind_without_options_does_not_raise(self):
        io = FakeIO([decision("scope_change", "要不要擴大範圍")])
        res = lead.run_issue(7, io)
        self.assertEqual(res["status"], "needs-decision")
        self.assertIn(("label", "needs-decision"), io.log)

    def test_pii_in_question_falls_back_to_generic_comment(self):
        io = FakeIO([{"blocker": "路徑 " + HOME_PATH + "/secret 不存在"}])
        res = lead.run_issue(7, io)
        self.assertEqual(res["status"], "blocked")
        self.assertEqual(len(io.comments), 1)
        self.assertNotIn(HOME_PATH, io.comments[0])
        self.assertIn(("label", "ready-for-human"), io.log)
        self.assertTrue(res["report"].startswith("ready-for-human"))

    def test_home_path_in_question_is_masked_and_reason_kept(self):
        io = FakeIO([{"blocker": "路徑 " + HOME_PATH + "/secret 不存在"}])
        res = lead.run_issue(7, io)
        self.assertEqual(res["status"], "blocked")
        body = io.comments[0]
        self.assertNotIn(HOME_PATH, body)
        self.assertIn("問題：路徑 ~/secret 不存在", body)
        self.assertNotIn("泛用訊息", body)

    def test_home_path_in_options_is_masked_and_reason_kept(self):
        opts = [{"name": "改設定", "impact": "要動 " + HOME_PATH + "/cfg.toml"}, "維持現狀"]
        io = FakeIO([decision("scope_change", "要不要改 " + HOME_PATH + "/cfg.toml", opts,
                              "建議改 " + HOME_PATH + "/cfg.toml")])
        res = lead.run_issue(7, io)
        self.assertEqual(res["status"], "needs-decision")
        body = io.comments[0]
        self.assertNotIn(HOME_PATH, body)
        self.assertIn("問題：要不要改 ~/cfg.toml", body)
        self.assertIn("- 改設定：要動 ~/cfg.toml", body)
        self.assertIn("建議：建議改 ~/cfg.toml", body)

    def test_failing_comment_does_not_stop_label(self):
        io = FakeIO([decision("seam_change")], fail={"comment"})
        res = lead.run_issue(7, io)
        self.assertEqual(res["status"], "needs-decision")
        self.assertIn(("label", "needs-info"), io.log)
        self.assertFalse([x for x in io.log if isinstance(x, tuple) and x[0] == "notify"])
        self.assertIn("comment", res["incomplete"])


class EscalationLocalRecordTest(unittest.TestCase):
    TOKEN = "gh" + "p_" + "B" * 36
    LAN = "10" + ".0.0.7"

    def go(self, box):
        io = FakeIO([{"blocker": "連不到 " + self.LAN + "（" + HOME_PATH + "/x）token " + self.TOKEN}])
        if box:
            io.box = box
        err = _io.StringIO()
        with redirect_stderr(err):
            res = lead.run_issue(7, io)
        return io, res, err.getvalue()

    def test_residual_violation_keeps_original_on_stderr_and_local_record(self):
        box = _paths.tmpdir()
        io, res, err = self.go(box)
        self.assertEqual(res["status"], "blocked")
        self.assertEqual(len(io.comments), 1)
        self.assertNotIn(self.LAN, io.comments[0])
        self.assertNotIn(HOME_PATH, io.comments[0])
        self.assertIn("連不到 " + self.LAN + "（" + HOME_PATH + "/x）", err)
        with open(os.path.join(box, "escalation-7.jsonl"), encoding="utf-8") as f:
            recs = [json.loads(ln) for ln in f if ln.strip()]
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]["issue"], 7)
        self.assertIn("連不到 " + self.LAN + "（" + HOME_PATH + "/x）", recs[0]["escalation"]["question"])
        self.assertIn("內網 IP", recs[0]["error"])
        self.assertNotIn(self.TOKEN, err)
        self.assertNotIn(self.TOKEN, json.dumps(recs, ensure_ascii=False))

    def test_local_record_appends(self):
        box = _paths.tmpdir()
        self.go(box)
        self.go(box)
        with open(os.path.join(box, "escalation-7.jsonl"), encoding="utf-8") as f:
            self.assertEqual(len([ln for ln in f if ln.strip()]), 2)

    def test_without_box_original_still_goes_to_stderr(self):
        io, res, err = self.go(None)
        self.assertEqual(res["status"], "blocked")
        self.assertIn("連不到 " + self.LAN, err)


class RunIssueSafeTest(unittest.TestCase):
    def go(self, io, **kw):
        err = _io.StringIO()
        res = lead.run_issue_safe(7, io, err=err, **kw)
        return res, err.getvalue()

    def test_normal_result_passes_through(self):
        io = FakeIO([{"gates_ok": True, "review": "pass"}])
        res, err = self.go(io)
        self.assertEqual(res["status"], "done")
        self.assertEqual(err, "")

    def test_unexpected_exception_becomes_blocked_with_record(self):
        io = FakeIO([RuntimeError("boom")])
        res, err = self.go(io)
        self.assertEqual(res["status"], "blocked")
        self.assertEqual(res["reason"], "unexpected_exception")
        self.assertIn("RuntimeError", err)
        self.assertEqual(len(io.comments), 1)
        self.assertIn("RuntimeError", io.comments[0])
        self.assertIn(("label", "needs-coordinator"), io.log)
        self.assertFalse([x for x in io.log if isinstance(x, tuple) and x[0] == "notify"])

    def test_exception_message_with_pii_is_not_posted(self):
        io = FakeIO([RuntimeError("讀不到 " + HOME_PATH + "/x")])
        res, err = self.go(io)
        self.assertEqual(res["status"], "blocked")
        self.assertNotIn(HOME_PATH, "".join(io.comments))
        self.assertIn(HOME_PATH, err)

    def test_even_when_every_record_step_fails_it_still_returns_blocked(self):
        io = FakeIO([RuntimeError("boom")], fail={"comment", "add_label", "notify", "issue_url"})
        res, err = self.go(io)
        self.assertEqual(res["status"], "blocked")
        self.assertEqual(sorted(res["incomplete"]), ["comment", "issue_url", "label"])

    def test_passthrough_exceptions_are_reraised(self):
        class Wait(Exception):
            pass
        io = FakeIO([Wait("等待中")])
        with self.assertRaises(Wait):
            lead.run_issue_safe(7, io, passthrough=(Wait,), err=_io.StringIO())
        self.assertEqual(io.comments, [])


class MainGuardTest(unittest.TestCase):
    CFG = ('[roles]\ncoding="codex"\nsupervise="claude"\nreview="claude"\ntriage="claude"\nresearch="agy"\n'
           '[workspace]\ndefault_branch="main"\n'
           '[forge]\nrepo="o/r"\n[forge.accounts]\nadmin="adm"\nlead="lead-acct"\nbuilder="bld"\ntest_writer="tw"\nacceptance="acc"\nfinal_reviewer="fin"\nreviewer="rev"\n')

    def test_main_never_exits_1_silently_on_unexpected_exception(self):
        tmp = _paths.tmpdir()
        cfg = os.path.join(tmp, "c.toml")
        with open(cfg, "w", encoding="utf-8") as f:
            f.write(self.CFG)
        fake = FakeIO([RuntimeError("boom")])
        fake.first_dispatch_error = mock.Mock(return_value=None)
        out, err = _io.StringIO(), _io.StringIO()
        with mock.patch.object(lead_run, "src_trust_block", return_value=None), \
                mock.patch.object(lead_run.lead_io, "LeadIO", return_value=fake), \
                mock.patch.object(lead_run.Runner, "bind", lambda self, io: None), \
                redirect_stdout(out), redirect_stderr(err):
            complete_marker(tmp + "/p_ws", lint_since=None)
            rc = lead_run.main(["--config", cfg, "--issue", "7", "--slug", "demo", "--ws", tmp + "/p_ws", "--cwd", tmp,
                                "--no-behavior"], run=lambda *a, **k: (0, "main", ""))
        self.assertEqual(rc, lead_run.exit_code("blocked"))
        self.assertEqual(json.loads(out.getvalue().splitlines()[0])["status"], "blocked")
        self.assertIn("RuntimeError", err.getvalue())
        self.assertTrue(fake.comments)


class SeamMessageTest(unittest.TestCase):
    def test_missing_seams_message_has_error_detail_and_format_example(self):
        import test_lead_run as t
        r, d, _ = t.make(_paths.tmpdir(), io=t.FakeIO(body="沒有欄位"))
        res = r.verify(7)
        q = res["decision"]["question"]
        self.assertIn("缺少「## Test seams」欄位", q)
        self.assertIn("｜抓得到：", q)
        self.assertIn("｜抓不到：", q)
        self.assertEqual(d.calls, [])

    def test_malformed_seam_message_lists_the_bad_line(self):
        import test_lead_run as t
        r, d, _ = t.make(_paths.tmpdir(), io=t.FakeIO(body="## Test seams\n- 只有介面\n"))
        q = r.verify(7)["decision"]["question"]
        self.assertIn("只有介面", q)
        self.assertIn("｜抓得到：", q)


if __name__ == "__main__":
    unittest.main()
