import contextlib
import io
import json
import os
import unittest

import _paths  # noqa: F401
import lead_run  # noqa: E402
from init_helpers import complete_marker  # noqa: E402

ROLES = '[roles]\ncoding="codex"\nsupervise="claude"\nreview="claude"\ntriage="claude"\nresearch="agy"\n'
ACCOUNTS = {"admin": "adm", "lead": "lead-acct", "builder": "bld", "test_writer": "tw", "acceptance": "acc",
            "final_reviewer": "fin", "reviewer": "rev"}


def config_text(drop=(), **override):
    accts = {k: v for k, v in dict(ACCOUNTS, **override).items() if k not in drop}
    return (ROLES + '[workspace]\ndefault_branch="main"\n[forge]\nrepo="o/r"\n[forge.accounts]\n'
            + "".join(f'{k}="{v}"\n' for k, v in accts.items()))


def dry_run(text):
    tmp = _paths.tmpdir()
    ws = os.path.join(tmp, "p_ws")
    p = os.path.join(tmp, "c.toml")
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)
    complete_marker(ws)
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = lead_run.main(["--config", p, "--issue", "7", "--slug", "demo", "--ws", ws, "--cwd", tmp, "--dry-run"])
    return rc, json.loads(out.getvalue().splitlines()[0])


class LeadRunFinalReviewerTest(unittest.TestCase):
    def test_missing_final_reviewer_refuses_even_a_dry_run(self):
        rc, res = dry_run(config_text(drop=("final_reviewer",)))
        self.assertEqual(rc, 1, res)
        self.assertNotIn("steps", res)
        self.assertIn("[forge.accounts] final_reviewer", res["error"])
        self.assertIn("#432", res["error"])

    def test_missing_final_reviewer_never_falls_back_to_one_review_stage(self):
        rc, res = dry_run(config_text(drop=("final_reviewer",)))
        self.assertNotIn("two_stage_review", res)
        self.assertNotEqual(rc, 0)

    def test_with_final_reviewer_the_plan_has_two_review_stages(self):
        rc, res = dry_run(config_text())
        self.assertEqual(rc, 0, res)
        self.assertTrue(res["two_stage_review"])


if __name__ == "__main__":
    unittest.main()
