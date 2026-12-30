import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(__file__)
import _paths  # noqa: F401
import decisions  # noqa: E402
import handoff  # noqa: E402
import lead  # noqa: E402
from test_lead import FakeIO  # noqa: E402
from test_lead_run import make  # noqa: E402

TOOL = os.path.join(HERE, "..", "use", "decisions.py")


def dec(**kw):
    d = {"id": "d1", "kind": "approve", "by": "supervisor", "summary": "核准 builder 在 worktree 內安裝測試相依"}
    d.update(kw)
    return d


def block(*decs, status="ok"):
    return {"phase": "build", "role": "supervisor", "issue": 7, "pr": 12, "head_sha": "abc1234",
            "status": status, "decisions": list(decs), "blockers": [], "next": "reviewer 審查", "task_hash": "h1"}


def comment_for(d, date="2026-12-03"):
    return decisions.format_comment(d, date, basis="見 #118", reason="只在 worktree 內，無外部影響")


class AuthorityTest(unittest.TestCase):
    def test_admin_decides_everything(self):
        for kind in decisions.KINDS:
            self.assertTrue(decisions.can_decide("admin", kind), kind)

    def test_supervisor_limited(self):
        for kind in ("approve", "reject", "return"):
            self.assertTrue(decisions.can_decide("supervisor", kind), kind)
        for kind in ("scope_change", "seam_change", "skip", "destructive", "merge"):
            self.assertFalse(decisions.can_decide("supervisor", kind), kind)

    def test_others_only_propose(self):
        for role in ("builder", "tester", "reviewer", "researcher"):
            for kind in decisions.KINDS:
                self.assertFalse(decisions.can_decide(role, kind), (role, kind))


class CheckTest(unittest.TestCase):
    def test_ok(self):
        self.assertEqual(decisions.check_decision(dec()), [])

    def test_missing_fields_and_bad_values(self):
        self.assertTrue(decisions.check_decision({"id": "d1"}))
        self.assertTrue(decisions.check_decision(dec(kind="whatever")))
        self.assertTrue(decisions.check_decision(dec(by="agent")))
        self.assertTrue(decisions.check_decision("核准了"))

    def test_unauthorized_decision_is_rejected(self):
        errs = decisions.check_decision(dec(by="builder", kind="approve"))
        self.assertTrue(any("無權" in e for e in errs))
        self.assertTrue(decisions.check_decision(dec(by="supervisor", kind="scope_change")))


class CommentTest(unittest.TestCase):
    def test_title_follows_16_and_has_marker(self):
        c = comment_for(dec(by="admin", kind="scope_change"))
        self.assertIn("owner 決定（2026-12-03）", c.splitlines())
        self.assertIn("[decision:d1]", c)
        self.assertIn("只在 worktree 內", c)
        self.assertIn("見 #118", c)

    def test_supervisor_title(self):
        self.assertIn("supervisor 決定（2026-12-03）", comment_for(dec()).splitlines())

    def test_refuses_unauthorized(self):
        with self.assertRaises(ValueError):
            comment_for(dec(by="builder"))


class AuditTest(unittest.TestCase):
    def test_complete_when_every_decision_has_comment(self):
        b = block(dec(), dec(id="d2", kind="return", summary="退回補測試"))
        cs = [handoff.render("交接", b), comment_for(dec()), comment_for(dec(id="d2", kind="return"))]
        r = decisions.audit([b], cs)
        self.assertEqual((r["missing"], r["unauthorized"], r["invalid"]), ([], [], []))
        self.assertTrue(r["complete"])

    def test_missing_comment_is_incomplete(self):
        b = block(dec(), dec(id="d2", kind="return"))
        r = decisions.audit([b], [comment_for(dec())])
        self.assertEqual(r["missing"], ["d2"])
        self.assertFalse(r["complete"])

    def test_unauthorized_and_invalid_reported(self):
        b = block(dec(by="builder"), {"id": "incomplete"})
        r = decisions.audit([b], [])
        self.assertEqual(r["unauthorized"], ["d1"])
        self.assertEqual(len(r["invalid"]), 1)
        self.assertFalse(r["complete"])

    def test_blocked_without_blockers_or_decisions_is_invalid(self):
        b = block(status="blocked")
        r = decisions.audit([b], [])
        self.assertFalse(r["complete"])

    def test_decision_in_pane_only_does_not_count(self):
        b = block(dec())
        self.assertEqual(decisions.audit([b], [handoff.render("交接", b)])["missing"], ["d1"])


class CliTest(unittest.TestCase):
    def run_cli(self, comments):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "c.json")
            json.dump(comments, open(p, "w", encoding="utf-8"), ensure_ascii=False)
            r = subprocess.run([sys.executable, "-I", TOOL, "audit", "--comments-file", p],
                               capture_output=True, text=True)
        return r.returncode, json.loads(r.stdout)

    def test_legacy_strings_are_counted_without_skipping_objects(self):
        comments = [handoff.render("交接", block("已核准", dec())), handoff.render("覆核", block("已退回"))]
        for extra, missing in (([], ["d1"]), ([comment_for(dec())], [])):
            with self.subTest(missing=missing):
                rc, out = self.run_cli(comments + extra)
                self.assertEqual(out["invalid"], [])
                self.assertEqual(out["missing"], missing)
                self.assertEqual(out.get("string_count"), 2)
                self.assertEqual((rc, out["complete"]), (int(bool(missing)), not missing))

    def test_dispatch_closing_and_documented_decisions_audit_as_strings(self):
        runner, _, _ = make(_paths.tmpdir())
        task = runner.writer_task({"order": 1, "gh_user": "tw"}, None)
        self.assertRegex(task, r"decisions(?:、blockers)?\s*是字串陣列")
        template = handoff.parse(task)
        self.assertEqual(template["decisions"], [])
        summary = "保留驗收項目"
        io = FakeIO([])
        lead.close_team(7, io, "merged", 12, "abc1234", False, decisions=[summary])
        closing = io.comments[0]
        sent = handoff.parse(closing)["decisions"]
        self.assertEqual(len(sent), 1)
        self.assertIn(summary, sent[0])
        doc = Path(HERE).parents[1] / "skills/tdd-workflow/references/decisions.md"
        example = json.loads(handoff.blocks(doc.read_text(encoding="utf-8"))[0])
        documented = example.get("decisions", example) if isinstance(example, dict) else example
        for source, entries in (("派工", [summary]), ("收尾", sent), ("文件", documented)):
            with self.subTest(source=source):
                self.assertIsInstance(entries, list)
                self.assertTrue(entries)
                for entry in entries:
                    self.assertIsInstance(entry, str)
                    self.assertTrue(entry.strip())
                body = closing if source == "收尾" else handoff.render(
                    "交接", dict(template, head_sha="abc1234", decisions=entries, next="審查"))
                rc, result = self.run_cli([body])
                self.assertEqual((rc, result["complete"], result["string_count"]), (0, True, len(entries)))

    def test_documented_rule_matches_dispatched_string_format(self):
        doc = Path(HERE).parents[1] / "skills/tdd-workflow/references/decisions.md"
        sections = doc.read_text(encoding="utf-8").split("\n## ")
        rules = next(section for section in sections if handoff.blocks(section))
        prose = handoff.JSON_BLOCK.sub("", rules)
        current = [s for s in re.split(r"[。\n]", prose) if not re.search("舊格式|舊留言|既有|已存在", s)]
        for sentence in current:
            with self.subTest(sentence=sentence):
                self.assertNotRegex(sentence, r"每一?筆(?:都)?(?:必須)?是物件|不能只是一句話")
        self.assertRegex(prose, r"`decisions`[^\n]*(?:字串陣列|每一?筆[^\n]*是字串)")

    def test_cli_exit_codes(self):
        b = block(dec())
        rc, out = self.run_cli([handoff.render("交接", b), comment_for(dec())])
        self.assertEqual((rc, out["complete"]), (0, True))
        rc, out = self.run_cli([handoff.render("交接", b)])
        self.assertEqual((rc, out["missing"]), (1, ["d1"]))


if __name__ == "__main__":
    unittest.main()
