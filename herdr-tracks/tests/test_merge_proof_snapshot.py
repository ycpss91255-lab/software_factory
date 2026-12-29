import json
from _snapshot_gh import snapshot_reply
from pathlib import Path
import subprocess
import tempfile
import unittest

import _paths  # noqa: F401
import lead_run  # noqa: E402
import pr_gates  # noqa: E402

PATH = "tests/test_a.py"
OTHER = "tests/test_b.py"
CFG = {"test_writer_accounts": ["tw-acct"], "builder_account": "bld-acct"}


class MergeProofSnapshotTest(unittest.TestCase):
    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.repo, text=True, stderr=subprocess.PIPE).strip()

    def commit(self, who, *messages):
        args = [part for message in messages for part in ("-m", message)]
        email = f"1001+{who}@users.noreply.github.com"
        self.git("-c", f"user.name={who}", "-c", f"user.email={email}",
                 "commit", "--allow-empty", f"--author={who} <{email}>", *args)
        return self.git("rev-parse", "HEAD")

    def put(self, text, *paths):
        for path in paths:
            self.repo.joinpath(path).write_text(text)
            self.git("add", path)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        self.git("init", "-b", "agent")
        self.repo.joinpath("tests").mkdir()
        self.repo.joinpath("src").mkdir()
        self.put("a = 1\n", PATH, OTHER)
        self.root = self.commit("base-acct", "initial")
        self.git("checkout", "-b", "feature")
        self.put("a = 2\n", PATH, OTHER)
        self.own = self.commit("tw-acct", "test(x): premise — 調整案例（#7）", "原因：更新測試前提")
        self.advance_base("a = 3\n")

    def advance_base(self, text):
        self.git("checkout", "agent")
        self.put(text, PATH, OTHER)
        self.commit("base-acct", "base")
        self.git("checkout", "feature")

    def start_merge(self):
        result = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                                 "merge", "--no-commit", "agent"], cwd=self.repo, capture_output=True, text=True)
        self.assertIn("CONFLICT", result.stdout, result.stderr)

    def merge(self, text):
        self.start_merge()
        self.put(text, PATH, OTHER)
        return self.commit("bld-acct", "Merge branch 'agent' into feature")

    def blob(self, commit, path):
        return self.git("rev-parse", f"{commit}:{path}")

    def confirm(self, *records, who="tw-acct"):
        lines = "\n".join("Merge-Proof: " + " ".join(record) for record in records)
        return self.commit(who, "test(x): premise — 確認合併（#7）", "原因：確認測試衝突解法", lines)

    def names(self, old, new):
        return [{"filename": p} for p in self.git("diff", "--name-only", "--no-renames", old, new).splitlines()]

    def gh(self, *args):
        if args[:2] in (("pr", "view"), ("api", "graphql")):
            own = self.git("rev-list", "--reverse", "--first-parent", f"{self.root}..HEAD").splitlines()
            return snapshot_reply(args, {"title": "T", "body": "Closes #7", "headRefOid": own[-1],
                               "files": [{"path": f["filename"]} for f in self.names("agent", "HEAD")],
                               "commits": [{"oid": sha} for sha in own]})
        if args[:2] == ("pr", "diff"):
            return ""
        kind, _, ref = args[1].split("?")[0].removeprefix("repos/o/r/").partition("/")
        if kind == "compare":
            old, new = ref.split("...")
            return json.dumps({"files": self.names(self.git("merge-base", old, new), new)})
        if kind == "commits":
            parents = self.git("show", "-s", "--format=%P", ref).split()
            return json.dumps({"commit": {"message": self.git("show", "-s", "--format=%B", ref),
                                          "author": {"email": self.git("show", "-s", "--format=%ae", ref)}},
                               "parents": [{"sha": p} for p in parents], "files": self.names(parents[0], ref)})
        raise AssertionError(args)

    def check(self, expected, gate="builder_no_red_test_change"):
        snap = lead_run.fetch_snapshot(self, "o/r", 3, str(self.repo))
        result = next(r for r in pr_gates.evaluate(snap, CFG) if r["name"] == gate)
        self.assertIn(result["status"], expected, result)

    def test_real_merge_passes_only_when_every_resolved_test_is_confirmed(self):
        merged = self.merge("a = 5\n")
        records = [(merged, self.blob(merged, path), path) for path in (PATH, OTHER)]
        self.check(("fail",))
        self.confirm(records[0])
        self.check(("fail",))
        self.confirm(*records, who="bld-acct")
        self.check(("fail",))
        self.git("reset", "--hard", merged)
        self.confirm(*records)
        self.check(("pass",))

    def test_later_merge_with_new_test_content_needs_its_own_confirmation(self):
        first = self.merge("a = 5\n")
        self.confirm(*[(first, self.blob(first, path), path) for path in (PATH, OTHER)])
        self.check(("pass",))
        self.advance_base("a = 6\n")
        second = self.merge("a = 7\n")
        self.check(("fail",))
        self.confirm(*[(second, self.blob(first, path), path) for path in (PATH, OTHER)])
        self.check(("fail",))
        self.confirm(*[(second, self.blob(second, path), path) for path in (PATH, OTHER)])
        self.check(("pass",))

    def test_deleting_or_renaming_a_test_is_not_covered_by_its_previous_blob(self):
        for target in (None, "src/a.py", "tests/test_moved.py"):
            with self.subTest(target=target):
                self.git("checkout", "-B", "feature", self.own)
                self.start_merge()
                self.put("a = 5\n", OTHER)
                self.git("rm", "-f", PATH)
                if target:
                    self.put("a = 2\n", target)
                merged = self.commit("bld-acct", "Merge branch 'agent' into feature")
                self.confirm((merged, self.blob(self.own, PATH), PATH), (merged, self.blob(merged, OTHER), OTHER))
                self.check(("fail",))

    def test_confirmed_merge_keeps_a_premise_only_pr_free_of_the_red_green_chain(self):
        merged = self.merge("a = 5\n")
        self.confirm(*[(merged, self.blob(merged, path), path) for path in (PATH, OTHER)])
        self.check(("pass", "skip"), gate="commit_chain")


if __name__ == "__main__":
    unittest.main()
