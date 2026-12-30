import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(__file__)
import _paths  # noqa: F401
import decisions  # noqa: E402
import handoff  # noqa: E402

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

    def test_cli_exit_codes(self):
        b = block(dec())
        rc, out = self.run_cli([handoff.render("交接", b), comment_for(dec())])
        self.assertEqual((rc, out["complete"]), (0, True))
        rc, out = self.run_cli([handoff.render("交接", b)])
        self.assertEqual((rc, out["missing"]), (1, ["d1"]))


if __name__ == "__main__":
    unittest.main()
