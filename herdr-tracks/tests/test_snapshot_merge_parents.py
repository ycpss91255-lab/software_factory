import json
from _snapshot_gh import snapshot_reply
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import _paths  # noqa: F401
import lead_io  # noqa: E402
import lead_run  # noqa: E402
import pr_gates  # noqa: E402

P1, P2, A, M = "1" * 40, "2" * 40, "a" * 40, "m" * 40


def is_compare(a, path=f"repos/o/r/compare/{A}...{P2}"):
    return len(a) >= 2 and a[0] == "api" and a[1].split("?")[0] == path


class G:
    def __init__(self):
        self.calls = []

    def gh(self, *a):
        self.calls.append(a)
        if a[:2] in (("pr", "view"), ("api", "graphql")):
            return snapshot_reply(a, {"title": "T", "body": "B", "comments": [], "files": [],
                               "commits": [{"oid": A}, {"oid": M}]})
        if a[:2] == ("pr", "diff"):
            return ""
        if a == ("api", f"repos/o/r/commits/{A}"):
            return json.dumps({"commit": {"message": "feat(x): y（#7）"}, "parents": [{"sha": P1}],
                               "files": [{"filename": "src/a.py"}]})
        if a == ("api", f"repos/o/r/commits/{M}"):
            return json.dumps({"commit": {"message": "Merge branch 'agent' into feat/7-x"},
                               "parents": [{"sha": A}, {"sha": P2}],
                               "files": [{"filename": "tests/test_a.py"}, {"filename": "src/b.py"}]})
        if is_compare(a):
            return json.dumps({"files": [{"filename": "src/b.py"}, {"filename": "docs/c.md"}]})
        raise AssertionError(f"unexpected gh call {a}")


class SnapshotMergeParentsTest(unittest.TestCase):
    def test_commits_carry_parents_and_merges_carry_base_side_files(self):
        g = G()
        a, m = lead_run.fetch_snapshot(g, "o/r", 3)["commits"]
        self.assertEqual(a["parents"], [P1])
        self.assertNotIn("base_files", a)
        self.assertEqual(m["parents"], [A, P2])
        self.assertEqual(m["base_files"], ["src/b.py", "docs/c.md"])

    def test_merge_base_files_include_the_old_name_of_files_renamed_on_the_base_side(self):
        g = G()
        real = g.gh

        def gh(*a):
            if is_compare(a):
                return json.dumps({"files": [{"filename": "tests/test_moved.py", "previous_filename": "tests/test_a.py",
                                              "status": "renamed"}, {"filename": "src/b.py"}]})
            return real(*a)

        g.gh = gh
        m = lead_run.fetch_snapshot(g, "o/r", 3)["commits"][1]
        self.assertEqual(sorted(m["base_files"]), ["src/b.py", "tests/test_a.py", "tests/test_moved.py"])


class WorktreeMergeTest(unittest.TestCase):
    path = "tests/test_a.py"

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.repo, text=True, stderr=subprocess.PIPE).strip()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        self.git("init", "-b", "agent")
        self.git("config", "user.name", "Tester")
        self.git("config", "user.email", "1001+tw-acct@users.noreply.github.com")
        self.file = self.repo / self.path
        self.file.parent.mkdir()
        initial = "a = 1\n\nb = 2\n\nc = 3\n"
        self.file.write_text(initial)
        self.git("add", self.path)
        self.git("commit", "-m", "initial")
        self.root = self.git("rev-parse", "HEAD")
        self.git("checkout", "-b", "feature")
        self.file.write_text(initial.replace("a = 1", "a = 4"))
        self.git("commit", "-am", "test(x): premise — 調整案例（#7）", "-m", "原因：更新測試前提")
        self.own = self.git("rev-parse", "HEAD")
        self.git("checkout", "agent")
        self.file.write_text(initial.replace("c = 3", "c = 5"))
        self.git("commit", "-am", "base")
        self.base = self.git("rev-parse", "HEAD")
        self.git("checkout", "feature")
        self.git("config", "user.email", "1002+bld-acct@users.noreply.github.com")
        self.git("merge", "--no-commit", "agent")

    def finish_merge(self):
        self.git("commit", "-am", "Merge branch 'agent' into feature")
        self.merge = self.git("rev-parse", "HEAD")

    def gh(self, *args):
        if args[:2] in (("pr", "view"), ("api", "graphql")):
            return snapshot_reply(args, {"title": "T", "body": "Closes #7", "headRefOid": self.merge,
                               "files": [{"path": self.path}], "commits": [{"oid": self.own}, {"oid": self.merge}]})
        if args[:2] == ("pr", "diff"):
            return ""
        if is_compare(args, f"repos/o/r/compare/{self.own}...{self.base}"):
            if not self.compare_available:
                raise lead_io.GhError("compare unavailable")
            return json.dumps({"files": [{"filename": self.path}]})
        for sha, parents in ((self.own, [self.root]), (self.merge, [self.own, self.base])):
            if args == ("api", f"repos/o/r/commits/{sha}"):
                return json.dumps({"commit": {"message": self.git("show", "-s", "--format=%B", sha),
                                              "author": {"email": self.git("show", "-s", "--format=%ae", sha)}},
                                   "parents": [{"sha": p} for p in parents], "files": [{"filename": self.path}]})
        raise AssertionError(args)

    def check_merge(self, paths, builder, chain, compare_available=True):
        self.compare_available = compare_available
        self.finish_merge()
        snap = lead_run.fetch_snapshot(self, "o/r", 3, self.repo)
        cfg = {"test_writer_accounts": ["tw-acct"], "builder_account": "bld-acct"}
        results = {r["name"]: r["status"] for r in pr_gates.evaluate(snap, cfg)}
        self.assertEqual(results["builder_no_red_test_change"], builder)
        self.assertEqual(results["commit_chain"], chain)
        self.assertEqual(snap["commits"][-1].get("remerge_paths"), paths)

    def test_clean_sync_of_same_test_is_exempt(self):
        self.check_merge([], "pass", "skip", compare_available=False)

    def test_merge_cannot_edit_test_changed_by_both_parents(self):
        self.file.write_text(self.file.read_text().replace("b = 2", "b = 6"))
        self.check_merge([self.path], "fail", "fail")

    def test_merge_cannot_delete_test_changed_by_both_parents(self):
        self.file.unlink()
        self.check_merge([self.path], "fail", "fail")

    def test_missing_local_merge_stops_snapshot(self):
        with tempfile.TemporaryDirectory() as stale:
            self.git("clone", "--no-local", ".", stale)
            self.finish_merge()
            self.compare_available = True
            with self.assertRaisesRegex(RuntimeError, self.merge[:7]):
                lead_run.fetch_snapshot(self, "o/r", 3, stale)


class CompareFailureTest(unittest.TestCase):
    def snapshot_with_compare(self, compare):
        g = G()
        real = g.gh

        def gh(*a):
            return compare(a) if is_compare(a) else real(*a)

        g.gh = gh
        return lead_run.fetch_snapshot(g, "o/r", 3)

    def test_compare_failure_leaves_base_files_unknown_instead_of_raising(self):
        def boom(a):
            raise lead_io.GhError(f"gh api repos/o/r/compare/{A}...{P2} 失敗：" + '{"url":"https://api.github.com/x","html_url":')

        a, m = self.snapshot_with_compare(boom)["commits"]
        self.assertEqual(m["parents"], [A, P2])
        self.assertNotIn("base_files", m)
        self.assertEqual(m["files"], [{"path": "tests/test_a.py", "additions": 0, "deletions": 0},
                                      {"path": "src/b.py", "additions": 0, "deletions": 0}])

    def test_unparsable_compare_output_leaves_base_files_unknown(self):
        m = self.snapshot_with_compare(lambda a: '{"url":"https://api.github.com/x","html_url":')["commits"][1]
        self.assertNotIn("base_files", m)


    def test_compare_at_the_300_file_limit_leaves_base_files_unknown(self):
        files = [{"filename": f"src/f{i}.py", "previous_filename": None} for i in range(300)]
        m = self.snapshot_with_compare(lambda a: json.dumps({"files": files}))["commits"][1]
        self.assertNotIn("base_files", m)

    def test_compare_below_the_300_file_limit_keeps_base_files(self):
        files = [{"filename": f"src/f{i}.py", "previous_filename": None} for i in range(299)]
        m = self.snapshot_with_compare(lambda a: json.dumps({"files": files}))["commits"][1]
        self.assertEqual(len(m["base_files"]), 299)


FIXTURE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "compare_diverged_fixture.json")


class CompareRequestTest(unittest.TestCase):
    def test_compare_requests_one_commit_page_and_only_file_names(self):
        g = G()
        lead_run.fetch_snapshot(g, "o/r", 3)
        call = next(a for a in g.calls if is_compare(a))
        self.assertTrue(call[1].endswith("?per_page=1"), call)
        self.assertIn("--jq", call)
        jq = call[call.index("--jq") + 1]
        self.assertIn("filename", jq)
        self.assertIn("previous_filename", jq)
        self.assertNotIn("patch", jq)

    def test_real_diverged_compare_response_is_parsed(self):
        with open(FIXTURE, encoding="utf-8") as f:
            raw = f.read()
        body = json.loads(raw)
        self.assertEqual(body["status"], "diverged")
        g = G()
        real = g.gh
        g.gh = lambda *a: raw if is_compare(a) else real(*a)
        m = lead_run.fetch_snapshot(g, "o/r", 3)["commits"][1]
        self.assertEqual(m["base_files"], [f["filename"] for f in body["files"]])


if __name__ == "__main__":
    unittest.main()
