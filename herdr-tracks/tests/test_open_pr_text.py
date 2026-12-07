import os
import unittest

import _paths
import lead_run  # noqa: E402
import test_lead_run as tlr  # noqa: E402
from test_red_by_tester_chain import CHAIN  # noqa: E402

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(lead_run.__file__)), "open_pr.py")
CONFIG = "/c/config.toml"


class BuilderOpenPrTextTest(unittest.TestCase):
    def runner(self, **kw):
        tmp = _paths.tmpdir()
        r, _, _ = tlr.make(tmp, config=CONFIG, **kw)
        return r

    def expected(self, r):
        title = os.path.join(r.ws, ".box", f"i{r.n}-pr-title.txt")
        return (f"python3 -I {SCRIPT} --config {CONFIG} --worktree {r.wt_path} "
                f"--title-file {title} --body-file <描述檔>")

    def tasks(self):
        classic = self.runner()
        chain = self.runner(resolved=CHAIN)
        self.assertTrue(chain.writes_red())
        return {"classic": (classic, classic.build_task()), "fix": (classic, classic.build_task(feedback="修正 X")),
                "chain": (chain, chain.build_task())}

    def test_builder_task_requires_the_fixed_open_pr_entry(self):
        for name, (r, t) in self.tasks().items():
            with self.subTest(task=name):
                self.assertIn(self.expected(r), t)

    def test_builder_task_forbids_hand_built_compound_gh_pr_create(self):
        for name, (_, t) in self.tasks().items():
            with self.subTest(task=name):
                self.assertIn("不要自己拼 gh pr create", t)
                self.assertNotIn("通過後才 gh pr create", t)

    def test_body_lint_is_still_named_before_opening(self):
        for name, (_, t) in self.tasks().items():
            with self.subTest(task=name):
                self.assertIn("body_lint.py pr", t)
                self.assertLess(t.index("body_lint.py pr"), t.index("gh pr create"))


if __name__ == "__main__":
    unittest.main()
