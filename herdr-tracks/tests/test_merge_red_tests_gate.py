import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "gates"))
import pr_gates  # noqa: E402
from test_red_by_tester_gates import CFG, G, green, premise, red, snap, status  # noqa: E402

BASE_TIP = "f" * 40


def fake_merge(files=("tests/test_a.py",), parents=None):
    c = green(sha="d" * 40, subject="Merge 調整測試（#7）", files=files, body="")
    if parents is not None:
        c["parents"] = parents
    return c


class MergeProofTest(unittest.TestCase):
    path = "tests/test_a.py"
    blob = "b" * 40
    merge_sha = "d" * 40

    def history(self, premise_only=False):
        commits = [premise()] if premise_only else [red(), green()]
        merge = fake_merge(files=(), parents=[commits[-1]["sha"], BASE_TIP])
        merge.update(remerge_paths=[self.path], remerge_blobs={self.path: self.blob})
        return [*commits, merge]

    def proof(self, author="tw-acct", sha=merge_sha, path=path, blob=blob):
        record = premise(author=author)
        record.update(sha="e" * 40, files=[], body=(
            f"原因：確認測試衝突解法\n\nMerge-Proof: {sha} {blob} {path}"))
        return record

    def check_gate(self, commits, expected):
        result = pr_gates.gate_builder_tests(snap(commits), CFG)
        self.assertEqual(result["status"], expected, result)
        return result["detail"]

    def test_only_matching_writer_proof_unlocks_red_merge(self):
        history = self.history()
        for invalid in (self.proof(author="bld-acct"), self.proof(sha="d" * 39 + "1"),
                        self.proof(blob="b" * 39 + "1"), self.proof(path="tests/test_b.py")):
            with self.subTest(record=invalid):
                self.check_gate([*history, invalid], "fail")
        self.check_gate([*history, self.proof()], "pass")

    def test_retroactive_premise_proof_covers_only_the_resolved_version(self):
        history = self.history(premise_only=True)
        self.check_gate(history, "fail")
        confirmed = [*history, self.proof()]
        for change in ({"path": self.path, "status": "modified"},
                       {"path": self.path, "status": "removed"},
                       {"path": "src/a.py", "previous_filename": self.path, "status": "renamed"}):
            with self.subTest(change=change):
                edit = green()
                edit["files"] = [change]
                self.check_gate([*confirmed, edit], "fail")
        self.check_gate(confirmed, "pass")

    def test_missing_proof_explains_how_to_confirm(self):
        detail = self.check_gate(self.history(), "fail")
        self.assertIn(self.path, detail)
        self.assertRegex(detail, "tester|test_writer")
        self.assertIn("確認", detail)
        self.assertRegex(detail, r"python3? |git ")
        self.assertNotIn("builder 修改", detail)


class FakeMergeSubjectTest(unittest.TestCase):
    def test_single_parent_commit_with_merge_subject_touching_red_test_fails(self):
        res = pr_gates.evaluate(snap([red(), green(), fake_merge(parents=[G])]), CFG)
        self.assertEqual(status(res, "builder_no_red_test_change"), "fail")
        self.assertEqual(status(res, "commit_messages"), "fail")

    def test_merge_subject_without_parent_information_is_not_trusted(self):
        res = pr_gates.evaluate(snap([red(), green(), fake_merge()]), CFG)
        self.assertEqual(status(res, "builder_no_red_test_change"), "fail")
        self.assertEqual(status(res, "commit_messages"), "fail")

    def test_real_merge_subject_with_two_parents_passes_commit_messages(self):
        m = fake_merge(files=("src/b.py",), parents=[G, BASE_TIP])
        m["base_files"] = ["src/b.py"]
        res = pr_gates.evaluate(snap([red(), green(), m]), CFG)
        self.assertEqual(status(res, "commit_messages"), "pass")
        self.assertEqual(status(res, "builder_no_red_test_change"), "pass")


class EvilMergeTest(unittest.TestCase):
    def merge(self, files, base_files):
        m = fake_merge(files=files, parents=[G, BASE_TIP])
        m["subject"] = "Merge remote-tracking branch 'origin/agent' into feat/7-x"
        m["base_files"] = list(base_files)
        return m

    def detail(self, res, name):
        return next(r for r in res if r["name"] == name)

    def test_merge_may_change_existing_non_red_tests_only_from_base(self):
        old = "tests/test_old.py"
        for change in (
            {"path": old, "status": "modified", "additions": 1, "deletions": 2},
            {"path": old, "status": "removed", "additions": 0, "deletions": 8},
            {"path": "src/old.py", "previous_filename": old, "status": "renamed",
             "additions": 0, "deletions": 0},
        ):
            for inherited in (True, False):
                with self.subTest(change=change["status"], inherited=inherited):
                    merge = self.merge(("src/b.py",), ("src/b.py",))
                    merge["files"].append(change)
                    pr = snap([red(), green(), merge])
                    pr["files"].extend(pr["commits"][0]["files"])
                    if inherited:
                        merge["base_files"].extend(sorted({old, change["path"]}))
                    else:
                        pr["files"].append(change)
                    res = pr_gates.evaluate(pr, CFG)
                    self.assertEqual(status(res, "builder_no_red_test_change"), "pass" if inherited else "fail")

    def test_merge_adding_only_lines_to_an_existing_test_needs_that_change_from_base(self):
        old = "tests/test_old.py"
        for inherited in (True, False):
            with self.subTest(inherited=inherited):
                merge = self.merge(("src/b.py",), ("src/b.py",))
                change = {"path": old, "status": "modified", "additions": 1, "deletions": 0}
                merge["files"].append(change)
                pr = snap([red(), green(), merge])
                pr["files"].extend(pr["commits"][0]["files"])
                if inherited:
                    merge["base_files"].append(old)
                else:
                    pr["files"].append(change)
                res = pr_gates.evaluate(pr, CFG)
                self.assertEqual(status(res, "builder_no_red_test_change"), "pass" if inherited else "fail")

    def test_merge_changing_a_red_test_file_that_base_did_not_change_fails(self):
        res = pr_gates.evaluate(snap([red(), green(), self.merge(("tests/test_a.py", "src/b.py"), ("src/b.py",))]), CFG)
        r = self.detail(res, "builder_no_red_test_change")
        self.assertEqual(r["status"], "fail")
        self.assertIn("tests/test_a.py", r["detail"])

    def test_merge_without_base_file_list_changing_a_red_test_file_fails(self):
        m = self.merge(("tests/test_a.py",), ())
        del m["base_files"]
        res = pr_gates.evaluate(snap([red(), green(), m]), CFG)
        self.assertEqual(status(res, "builder_no_red_test_change"), "fail")

    def test_merge_with_unknown_base_file_list_touching_a_red_test_file_warns_why(self):
        m = self.merge(("tests/test_a.py",), ())
        del m["base_files"]
        res = pr_gates.evaluate(snap([red(), green(), m]), CFG)
        self.assertEqual(status(res, "builder_no_red_test_change"), "fail")
        w = self.detail(res, "merge_red_test_overlap")
        self.assertEqual((w["level"], w["status"]), ("warn", "warn"))
        self.assertIn("tests/test_a.py", w["detail"])
        self.assertIn("base 端變更清單", w["detail"])

    def test_merge_with_unknown_base_file_list_not_touching_red_test_files_has_no_warning(self):
        m = self.merge(("src/b.py",), ())
        del m["base_files"]
        res = pr_gates.evaluate(snap([red(), green(), m]), CFG)
        self.assertEqual(status(res, "merge_red_test_overlap"), "pass")

    def test_merge_bringing_base_changes_to_a_red_test_file_passes_with_a_warning(self):
        res = pr_gates.evaluate(snap([red(), green(), self.merge(("tests/test_a.py",), ("tests/test_a.py",))]), CFG)
        self.assertEqual(status(res, "builder_no_red_test_change"), "pass")
        w = self.detail(res, "merge_red_test_overlap")
        self.assertEqual((w["level"], w["status"]), ("warn", "warn"))
        self.assertIn("tests/test_a.py", w["detail"])

    def renamed(self, base_files, additions=0):
        m = self.merge(("tests/test_moved.py",), base_files)
        m["files"][0].update(previous_filename="tests/test_a.py", additions=additions, deletions=0)
        return m

    def test_merge_renaming_a_red_test_file_away_fails(self):
        res = pr_gates.evaluate(snap([red(), green(), self.renamed(("src/b.py",))]), CFG)
        r = self.detail(res, "builder_no_red_test_change")
        self.assertEqual(r["status"], "fail")
        self.assertIn("tests/test_a.py", r["detail"])

    def test_merge_renaming_a_red_test_file_away_and_editing_it_fails(self):
        res = pr_gates.evaluate(snap([red(), green(), self.renamed(("src/b.py",), additions=4)]), CFG)
        r = self.detail(res, "builder_no_red_test_change")
        self.assertEqual(r["status"], "fail")
        self.assertIn("tests/test_a.py", r["detail"])

    def test_merge_bringing_the_same_rename_from_base_passes_with_a_warning(self):
        res = pr_gates.evaluate(snap([red(), green(), self.renamed(("tests/test_moved.py", "tests/test_a.py"))]), CFG)
        self.assertEqual(status(res, "builder_no_red_test_change"), "pass")
        w = self.detail(res, "merge_red_test_overlap")
        self.assertEqual(w["status"], "warn")
        self.assertIn("tests/test_a.py", w["detail"])

    def test_merge_not_touching_red_test_files_has_no_warning(self):
        res = pr_gates.evaluate(snap([red(), green(), self.merge(("src/b.py",), ("src/b.py",))]), CFG)
        self.assertEqual(status(res, "builder_no_red_test_change"), "pass")
        self.assertEqual(status(res, "merge_red_test_overlap"), "pass")


if __name__ == "__main__":
    unittest.main()
