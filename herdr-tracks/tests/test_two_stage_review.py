import contextlib
import io
import json
import os
import unittest

import _paths  # noqa: F401
import lead_run  # noqa: E402
import role_chain  # noqa: E402
import roles  # noqa: E402
from init_helpers import complete_marker  # noqa: E402
from test_lead_run import make  # noqa: E402
from test_red_by_tester_chain import CHAIN  # noqa: E402

TWO = json.loads(json.dumps(CHAIN))
TWO["accounts"].update(final_reviewer="fin-acct")
CODEX_REVIEW = {"coding": "codex", "review": "codex", "final_review": "claude"}


def dry_run(roles_toml, accounts=""):
    tmp = _paths.tmpdir()
    ws = os.path.join(tmp, "p_ws")
    p = os.path.join(tmp, "c.toml")
    with open(p, "w", encoding="utf-8") as f:
        f.write("[roles]\n" + roles_toml + '[forge]\nrepo = "o/r"\n[forge.accounts]\nadmin = "adm"\nlead = "led"\n'
                'builder = "bld"\nreviewer = "rev"\n' + accounts)
    complete_marker(ws)
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = lead_run.main(["--config", p, "--issue", "7", "--slug", "demo", "--ws", ws, "--cwd", tmp, "--base", "main",
                            "--dry-run"])
    return rc, out.getvalue()


class RetiredCodingReviewRuleTest(unittest.TestCase):
    def test_same_vendor_code_review_is_no_violation_when_final_review_differs(self):
        self.assertEqual(roles.violation_ids({"roles": CODEX_REVIEW}), [])
        self.assertEqual(role_chain.violation_ids(CODEX_REVIEW, None), [])

    def test_lead_run_accepts_codex_code_review_of_a_codex_builder(self):
        rc, out = dry_run('coding = "codex"\nreview = "codex"\nfinal_review = "claude"\n')
        self.assertEqual(rc, 0, out)
        self.assertNotIn("#308", out)

    def test_final_review_with_the_builder_vendor_is_still_refused(self):
        rc, out = dry_run('coding = "codex"\nreview = "claude"\nfinal_review = "codex"\n')
        self.assertEqual(rc, 1, out)
        self.assertIn("final_review", out)


class StepsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = _paths.tmpdir()

    def steps(self, resolved, rnd=1):
        r, _, _ = make(self.tmp, resolved=resolved)
        return {s["axis"]: s for s in r.steps(rnd) if s["axis"]}

    def test_two_stage_lists_code_review_then_the_final_reviewer(self):
        st = self.steps(TWO)
        self.assertEqual({k: (st[k]["kind"], st[k]["gh_user"]) for k in ("spec", "standards")},
                         {"spec": ("codex", "rev"), "standards": ("codex", "rev")})
        fin = st["final"]
        self.assertEqual((fin["name"], fin["kind"], fin["gh_user"], fin["role"]),
                         ("i7-claude-review-final", "claude", "fin-acct", "final_review"))

    def test_final_reviewer_is_a_new_agent_every_round(self):
        self.assertEqual(self.steps(TWO, 2)["final"]["name"], "i7-claude-review-final-r2")

    def test_without_final_reviewer_account_there_is_one_review_stage(self):
        st = self.steps(CHAIN)
        self.assertNotIn("final", st)
        self.assertEqual(st["spec"]["kind"], "claude")

    def test_dry_run_plan_says_two_stage_and_lists_the_final_reviewer(self):
        rc, out = dry_run('coding = "codex"\nreview = "claude"\n', 'final_reviewer = "fin-acct"\n')
        self.assertEqual(rc, 0, out)
        plan = json.loads(out.splitlines()[0])
        self.assertTrue(plan["two_stage_review"])
        self.assertIn(("i7-claude-review-final", "claude", "fin-acct"),
                      [(s["name"], s["kind"], s["gh_user"]) for s in plan["steps"]])
        rc, out = dry_run('coding = "codex"\nreview = "claude"\n')
        self.assertFalse(json.loads(out.splitlines()[0])["two_stage_review"])


if __name__ == "__main__":
    unittest.main()
