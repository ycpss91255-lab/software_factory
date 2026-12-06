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


if __name__ == "__main__":
    unittest.main()
