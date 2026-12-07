import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout

import _paths  # noqa: F401
import post_review  # noqa: E402

HEAD = "29c61bc6cc37cf5a7145d5693e13e3f0d604e054"
OTHER = "0123456789abcdef0123456789abcdef01234567"
REPO = "owner-lab-01/software_factory_x"
PR_URL = f"https://github.com/{REPO}/pull/533"
REVIEW_URL = f"{PR_URL}#pullrequestreview-4242"
TOKEN = "fake-token-for-tests"


class FakeGh:
    def __init__(self, head=HEAD, state="OPEN", review_rc=0, posted_commit=HEAD, login="reviewer-acct-01"):
        self.head, self.state, self.review_rc, self.posted_commit, self.login = head, state, review_rc, posted_commit, login
        self.calls = []

    def __call__(self, argv, env=None):
        self.calls.append((list(argv), dict(env or {})))
        a = list(argv)
        if a[:3] == ["gh", "pr", "view"]:
            return 0, json.dumps({"headRefOid": self.head, "url": PR_URL, "state": self.state}), ""
        if a[:3] == ["gh", "pr", "review"]:
            return self.review_rc, "", "" if self.review_rc == 0 else "HTTP 422"
        if a[:3] == ["gh", "api", "user"]:
            return 0, self.login + "\n", ""
        if a[:2] == ["gh", "api"] and any(x.endswith("/reviews") for x in a):
            rows = [{"html_url": f"{PR_URL}#pullrequestreview-1", "commit_id": OTHER, "login": "someone-else"},
                    {"html_url": f"{PR_URL}#pullrequestreview-2", "commit_id": OTHER, "login": self.login}]
            if self.review_rc == 0 and any(c[0][:3] == ["gh", "pr", "review"] for c in self.calls):
                rows.append({"html_url": REVIEW_URL, "commit_id": self.posted_commit, "login": self.login})
            return 0, "\n".join(json.dumps(r) for r in rows) + "\n", ""
        return 1, "", "unexpected"

    def reviews(self):
        return [c for c in self.calls if c[0][:3] == ["gh", "pr", "review"]]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.body = os.path.join(self.tmp, "i391-codex-review-spec-r2.0123456789abcdef.comment.md")
        with open(self.body, "w", encoding="utf-8") as f:
            f.write("## Spec 審查\n\n建議通過。\n")
        self.env = {"GH_TOKEN": TOKEN, "PATH": "/usr/bin"}

    def run_main(self, argv, gh, env=None):
        out = io.StringIO()
        with redirect_stdout(out):
            rc = post_review.main(argv, run=gh, environ=self.env if env is None else env)
        lines = out.getvalue().splitlines()
        return rc, (json.loads(lines[0]) if lines else None), lines

    def argv(self, head=HEAD, body=None):
        return ["--pr", "533", "--head", head, "--body-file", body or self.body]


class PostWhenHeadMatchesTest(Base):
    def test_posts_comment_review_with_env_token_and_prints_url(self):
        gh = FakeGh()
        rc, res, lines = self.run_main(self.argv(), gh)
        self.assertEqual(rc, 0, res)
        self.assertEqual(res["status"], "posted")
        self.assertEqual(res["url"], REVIEW_URL)
        self.assertIn(REVIEW_URL, lines)
        [(argv, env)] = gh.reviews()
        self.assertEqual(argv[:4], ["gh", "pr", "review", "533"])
        self.assertIn("--comment", argv)
        self.assertEqual(argv[argv.index("--body-file") + 1], self.body)
        self.assertNotIn("--body", argv)
        self.assertNotIn("--approve", argv)
        self.assertNotIn("--request-changes", argv)
        self.assertEqual(argv[argv.index("-R") + 1], REPO)
        for a, e in gh.calls:
            self.assertEqual(e.get("GH_TOKEN"), TOKEN, a)
        self.assertNotIn(TOKEN, "\n".join(lines))

    def test_head_check_happens_before_posting(self):
        gh = FakeGh()
        self.run_main(self.argv(), gh)
        kinds = [c[0][:3] for c in gh.calls]
        self.assertLess(kinds.index(["gh", "pr", "view"]), kinds.index(["gh", "pr", "review"]))

    def test_posted_review_on_another_commit_exits_1_with_url(self):
        gh = FakeGh(posted_commit=OTHER)
        rc, res, _ = self.run_main(self.argv(), gh)
        self.assertEqual(rc, 1, res)
        self.assertEqual(res["url"], REVIEW_URL)
        self.assertIn(OTHER, json.dumps(res))


class RefuseWithoutPostingTest(Base):
    def assert_refused(self, argv, gh=None, env=None):
        gh = gh or FakeGh()
        rc, res, _ = self.run_main(argv, gh, env)
        self.assertEqual(rc, 2, res)
        self.assertEqual(res["status"], "refused")
        self.assertEqual(gh.reviews(), [])
        return res

    def test_head_mismatch_refused(self):
        res = self.assert_refused(self.argv(), FakeGh(head=OTHER))
        self.assertIn(OTHER, res["reason"])
        self.assertIn(HEAD, res["reason"])

    def test_missing_token_refused_without_any_gh_call(self):
        gh = FakeGh()
        self.assert_refused(self.argv(), gh, {"PATH": "/usr/bin"})
        self.assertEqual(gh.calls, [])

    def test_closed_pr_refused(self):
        self.assert_refused(self.argv(), FakeGh(state="MERGED"))

    def test_short_or_bad_head_refused(self):
        for head in (HEAD[:7], HEAD + "0", "Z" * 40, ""):
            with self.subTest(head=head):
                self.assert_refused(self.argv(head=head))

    def test_missing_or_empty_body_file_refused(self):
        empty = os.path.join(self.tmp, "empty.md")
        open(empty, "w").close()
        for body in (os.path.join(self.tmp, "nope.md"), empty, self.tmp):
            with self.subTest(body=os.path.basename(body)):
                self.assert_refused(self.argv(body=body))

    def test_other_arguments_refused(self):
        bad = (["--pr", "533", "--head", HEAD],
               self.argv() + ["--approve"],
               self.argv() + ["--body", "x"],
               self.argv() + ["-R", "other/repo"],
               ["--p", "533", "--head", HEAD, "--body-file", "x"],
               ["--pr", "0", "--head", HEAD, "--body-file", "x"],
               ["--pr", "abc", "--head", HEAD, "--body-file", "x"])
        for argv in bad:
            with self.subTest(argv=argv):
                self.assert_refused(argv)

    def test_review_failure_exits_1(self):
        gh = FakeGh(review_rc=1)
        rc, res, _ = self.run_main(self.argv(), gh)
        self.assertEqual(rc, 1, res)
        self.assertEqual(res["status"], "failed")


if __name__ == "__main__":
    unittest.main()
