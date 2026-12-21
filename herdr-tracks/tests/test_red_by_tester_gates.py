import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "gates"))
import pr_gates  # noqa: E402

R = "a1b2c3d4" * 5
G = "e5f6a7b8" * 5
RED_MSG = "指令：\n  python3 -I -m unittest discover -s tests\n\n失敗輸出摘要：\n  FAIL: test_new\n\n為何因預期原因失敗：\n  尚未實作\n\n對應 seam：x\n"
GREEN_MSG = "指令：\n  t\n\n通過輸出：\n  OK\n\nRed: " + R + "\n"
CFG = {"test_writer_accounts": ["tw-acct"], "builder_account": "bld-acct"}


def noreply(login, uid="1001"):
    return f"{uid}+{login}@users.noreply.github.com"


def red(author="tw-acct", files=("tests/test_a.py",), sha=R):
    return {"sha": sha, "subject": "test(x): red — 新行為（#7）", "body": RED_MSG, "author_email": noreply(author),
            "files": [{"path": p, "additions": 3, "deletions": 0} for p in files]}


def green(author="bld-acct", files=("src/a.py",), sha=G, subject="feat(x): 實作新行為（#7）", body=GREEN_MSG):
    return {"sha": sha, "subject": subject, "body": body, "author_email": noreply(author),
            "files": [{"path": p, "additions": 3, "deletions": 0} for p in files]}


def snap(commits):
    return {"title": "t", "body": "Closes #7", "commits": commits, "comments": [],
            "files": [{"path": "src/a.py", "additions": 3, "deletions": 0}]}


def status(res, name):
    return next((r["status"] for r in res if r["name"] == name), "missing")


def premise(author="tw-acct", path="tests/test_a.py", additions=1):
    return {"sha": "c" * 40, "subject": "test(x): premise — 調整既有測試（#7）",
            "body": "原因：舊介面已移除，對應案例不再適用。", "author_email": noreply(author),
            "files": [{"path": path, "additions": additions, "deletions": 2}]}


class PremiseGateTest(unittest.TestCase):
    def test_review_exempts_a_test_only_premise_edit(self):
        change = premise()
        pr = snap([change])
        pr["files"] = change["files"]
        self.assertIs(pr_gates.is_behavior_change(pr), False)

    def test_review_requires_red_evidence_for_implementation_changes(self):
        mixed = premise()
        mixed["files"].extend(green()["files"])
        for case, commits in (("premise_with_code", [mixed]), ("red_green", [red(), green()])):
            with self.subTest(case=case):
                pr = snap(commits)
                pr["files"] = [file for commit in commits for file in commit["files"]]
                self.assertIs(pr_gates.is_behavior_change(pr), True)

    def test_review_exempts_a_premise_rename_only_within_the_tests(self):
        for old, expected in (("tests/test_old.py", False), ("src/a.py", True)):
            with self.subTest(previous=old):
                change = premise()
                change["files"] = [{"path": "tests/test_new.py", "previous_filename": old,
                                    "additions": 0, "deletions": 0}]
                pr = snap([change])
                pr["files"] = change["files"]
                self.assertIs(pr_gates.is_behavior_change(pr), expected)

    def test_review_exempts_synced_base_tests_but_not_other_test_changes(self):
        synced = "tests/test_base.py"
        for case, expected in (("clean_sync", False), ("merge_edits_a_test", True), ("chore_edits_a_test", True)):
            with self.subTest(case=case):
                change = premise()
                merge = green(sha="d" * 40, subject="Merge branch 'agent'", body="", files=(synced,))
                merge.update(parents=[change["sha"], "f" * 40], base_files=[synced])
                commits = [change, merge]
                if case == "merge_edits_a_test":
                    merge["files"].append({"path": "tests/test_old.py", "additions": 1, "deletions": 0})
                if case == "chore_edits_a_test":
                    commits.append(green(sha="e" * 40, subject="chore(x): 調整測試（#7）", body="",
                                         files=("tests/test_old.py",)))
                pr = snap(commits)
                pr["files"] = [file for commit in commits for file in commit["files"] if file["path"] != synced]
                self.assertIs(pr_gates.is_behavior_change(pr), expected)

    def test_base_sync_cannot_hide_deletion_of_a_test_modified_by_base(self):
        path = "tests/test_b.py"
        for deleted in (False, True):
            change = premise()
            merge = green(sha="d" * 40, subject="Merge branch 'agent'", body="", files=())
            merge.update(parents=[change["sha"], "f" * 40], base_files=[path])
            pr = snap([change, merge])
            pr["files"] = list(change["files"])
            if deleted:
                merge["files"].append({"path": path, "status": "removed", "additions": 0, "deletions": 8})
                pr["files"].append({"path": path, "status": "removed", "additions": 0, "deletions": 9})
            else:
                merge["files"].append({"path": path, "status": "modified", "additions": 2, "deletions": 1})
            res = pr_gates.evaluate(pr, CFG)
            with self.subTest(deleted=deleted, check="is_behavior_change"):
                self.assertIs(pr_gates.is_behavior_change(pr), deleted)
            with self.subTest(deleted=deleted, check="builder_no_red_test_change"):
                self.assertEqual(status(res, "builder_no_red_test_change"), "fail" if deleted else "pass")
            with self.subTest(deleted=deleted, check="commit_chain"):
                self.assertIn(status(res, "commit_chain"), ("fail",) if deleted else ("pass", "skip"))

    def test_base_sync_cannot_hide_an_edit_on_top_of_a_test_modified_by_base(self):
        path = "tests/test_b.py"
        for case, edited in (("premise", True), ("red_green", True), ("premise", False)):
            synced = path if edited else "tests/test_a.py"
            own = [premise()] if case == "premise" else [red(), green()]
            merge = green(sha="d" * 40, subject="Merge branch 'agent'", body="", files=())
            merge.update(parents=[own[-1]["sha"], "f" * 40], base_files=[synced])
            added = {"path": synced, "status": "modified", "additions": 1, "deletions": 0}
            merge["files"].append(added)
            pr = snap([*own, merge])
            pr["files"] = [file for commit in own for file in commit["files"]]
            if edited:
                pr["files"].append(added)
            res = pr_gates.evaluate(pr, CFG)
            with self.subTest(case=case, edited=edited, check="builder_no_red_test_change"):
                self.assertEqual(status(res, "builder_no_red_test_change"), "fail" if edited else "pass")
            if case == "premise":
                with self.subTest(case=case, edited=edited, check="is_behavior_change"):
                    self.assertIs(pr_gates.is_behavior_change(pr), edited)
                with self.subTest(case=case, edited=edited, check="commit_chain"):
                    self.assertIn(status(res, "commit_chain"), ("fail",) if edited else ("pass", "skip"))

    def test_premise_after_base_sync_needs_a_pair_only_for_extra_code(self):
        for extra in (False, True):
            with self.subTest(extra=extra):
                change = premise()
                merge = green(sha="d" * 40, subject="Merge branch 'agent'", body="", files=("src/base.py",))
                merge.update(parents=[change["sha"], "f" * 40], base_files=["src/base.py"])
                pr = snap([change, merge])
                pr["files"] = list(change["files"])
                if extra:
                    code = {"path": "src/a.py", "additions": 2, "deletions": 1}
                    merge["files"].append(code)
                    pr["files"].append(code)
                res = pr_gates.evaluate(pr, CFG)
                self.assertIn(status(res, "commit_chain"), ("fail",) if extra else ("pass", "skip"))
                self.assertIs(pr_gates.is_behavior_change(pr), extra)

    def test_writer_can_change_or_delete_tests_after_green_without_another_pair(self):
        for change in (premise(), premise("tw-acct", "tests/test_old.py", 0)):
            with self.subTest(files=change["files"]):
                pr = snap([red(), green(), change])
                pr["files"].extend(change["files"])
                res = pr_gates.evaluate(pr, CFG)
                for name in ("commit_chain", "commit_messages", "red_by_test_writer",
                             "builder_no_red_test_change", "red_tests_only"):
                    self.assertEqual(status(res, name), "pass", name)

    def test_writer_can_submit_only_an_existing_test_deletion(self):
        change = premise(additions=0)
        pr = snap([change])
        pr["files"] = change["files"]
        res = pr_gates.evaluate(pr, CFG)
        self.assertIn(status(res, "commit_chain"), ("pass", "skip"))
        self.assertEqual(status(res, "red_by_test_writer"), "pass")


    def test_premise_requires_a_reason_in_the_body(self):
        for body in ("", "原因：  "):
            with self.subTest(body=body):
                change = dict(premise(), body=body)
                res = pr_gates.evaluate(snap([red(), green(), change]), CFG)
                self.assertEqual(status(res, "commit_messages"), "fail")


    def test_only_writer_can_submit_premise_even_outside_red_files(self):
        for author in ("bld-acct", "someone"):
            with self.subTest(author=author):
                change = premise(author, "tests/test_old.py", 0)
                res = pr_gates.evaluate(snap([red(), green(), change]), CFG)
                self.assertEqual(status(res, "red_by_test_writer"), "fail")

    def test_premise_cannot_include_implementation_files(self):
        change = premise()
        change["files"].append({"path": "src/a.py", "additions": 0, "deletions": 1})
        res = pr_gates.evaluate(snap([red(), green(), change]), CFG)
        self.assertEqual(status(res, "red_tests_only"), "fail")


    def test_builder_cannot_delete_an_unrelated_existing_test_in_green(self):
        from test_gates import BODY

        change = green()
        pr = snap([red(), change])
        pr["body"] = BODY
        pr["files"].extend(pr["commits"][0]["files"])
        self.assertEqual(pr_gates.exit_code(pr_gates.evaluate(pr, CFG)), 0)

        deleted = {"path": "tests/test_old.py", "additions": 0, "deletions": 8}
        change["files"].append(deleted)
        pr["files"].append(deleted)
        self.assertEqual(pr_gates.exit_code(pr_gates.evaluate(pr, CFG)), 1)


    def test_builder_cannot_change_existing_tests_in_any_commit_form(self):
        from test_gates import BODY

        modified = {"path": "tests/test_old.py", "additions": 2, "deletions": 5}
        removed = {"path": "tests/test_old.py", "additions": 0, "deletions": 8}
        moved = {"path": "src/old.py", "previous_filename": "tests/test_old.py", "additions": 0, "deletions": 0}
        for label, subject, file in (("green-modify", None, modified),
                                     ("other-delete", "chore(x): 清理（#7）", removed),
                                     ("green-rename-out", None, moved)):
            with self.subTest(case=label):
                commits = [red(), green()]
                if subject:
                    commits.append(green(sha="d" * 40, subject=subject, body="", files=()))
                pr = snap(commits)
                pr["body"] = BODY
                self.assertEqual(pr_gates.exit_code(pr_gates.evaluate(pr, CFG)), 0)

                commits[-1]["files"].append(file)
                pr["files"].append(file)
                self.assertEqual(pr_gates.exit_code(pr_gates.evaluate(pr, CFG)), 1)


    def test_premise_cannot_move_implementation_into_the_tests(self):
        change = premise()
        change["files"].append({"path": "tests/a.py", "previous_filename": "src/a.py",
                                "additions": 0, "deletions": 0})
        res = pr_gates.evaluate(snap([red(), green(), change]), CFG)
        self.assertEqual(status(res, "red_tests_only"), "fail")


    def test_premise_body_without_a_reason_section_is_rejected(self):
        change = dict(premise(), body="順手調整舊案例。")
        res = pr_gates.evaluate(snap([red(), green(), change]), CFG)
        self.assertEqual(status(res, "commit_messages"), "fail")


    def test_premise_does_not_exempt_other_commits_from_the_red_chain(self):
        change = premise(additions=0)
        pr = snap([change])
        pr["files"] = list(change["files"])
        alone = pr_gates.evaluate(pr, CFG)
        self.assertIn(status(alone, "commit_chain"), ("pass", "skip"))
        with self.subTest(case="premise_deletion"):
            self.assertIs(pr_gates.is_behavior_change(pr), False)

        code = green(sha="d" * 40, subject="chore(x): 改實作（#7）", body="")
        pr["commits"].append(code)
        pr["files"].extend(code["files"])
        mixed = pr_gates.evaluate(pr, CFG)
        self.assertEqual(status(mixed, "commit_chain"), "fail")
        self.assertIs(pr_gates.is_behavior_change(pr), True)


class RedAuthorGateTest(unittest.TestCase):
    def test_red_by_test_writer_and_green_by_builder_passes(self):
        res = pr_gates.evaluate(snap([red(), green()]), CFG)
        self.assertEqual(status(res, "red_by_test_writer"), "pass")

    def test_red_committed_by_builder_fails(self):
        res = pr_gates.evaluate(snap([red(author="bld-acct"), green()]), CFG)
        self.assertEqual(status(res, "red_by_test_writer"), "fail")

    def test_green_committed_by_test_writer_fails(self):
        res = pr_gates.evaluate(snap([red(), green(author="tw-acct")]), CFG)
        self.assertEqual(status(res, "red_by_test_writer"), "fail")

    def test_red_with_unknown_or_missing_author_fails(self):
        c = red()
        del c["author_email"]
        res = pr_gates.evaluate(snap([c, green()]), CFG)
        self.assertEqual(status(res, "red_by_test_writer"), "fail")
        res = pr_gates.evaluate(snap([red(author="someone"), green()]), CFG)
        self.assertEqual(status(res, "red_by_test_writer"), "fail")

    def test_without_test_writer_accounts_the_gate_skips(self):
        res = pr_gates.evaluate(snap([red(author="bld-acct"), green()]))
        self.assertEqual(status(res, "red_by_test_writer"), "skip")


class BuilderTestFileGateTest(unittest.TestCase):
    def test_builder_commit_touching_a_red_test_file_fails(self):
        res = pr_gates.evaluate(snap([red(), green(files=("src/a.py", "tests/test_a.py"))]), CFG)
        self.assertEqual(status(res, "builder_no_red_test_change"), "fail")

    def test_refactor_commit_touching_a_red_test_file_fails(self):
        ref = green(sha="c" * 40, subject="refactor(x): （REFACTOR）整理（#7）", files=("tests/test_a.py",),
                    body="指令：\n  t\n\n整理前後測試：\n  綠到綠\n\n未改行為與測試檔：\n  確認\n\nGreen: " + G + "\n")
        res = pr_gates.evaluate(snap([red(), green(), ref]), CFG)
        self.assertEqual(status(res, "builder_no_red_test_change"), "fail")

    def test_builder_commits_outside_red_test_files_pass(self):
        res = pr_gates.evaluate(snap([red(), green(files=("src/a.py", "tests/test_other.py"))]), CFG)
        self.assertEqual(status(res, "builder_no_red_test_change"), "pass")

    def test_merge_commit_is_not_counted(self):
        merge = green(sha="d" * 40, subject="Merge remote-tracking branch 'origin/agent' into feat/7-x",
                      files=("tests/test_a.py",), body="")
        merge["parents"] = [G, "f" * 40]
        merge["base_files"] = ["tests/test_a.py"]
        res = pr_gates.evaluate(snap([red(), green(), merge]), CFG)
        self.assertEqual(status(res, "builder_no_red_test_change"), "pass")

    def test_without_test_writer_accounts_the_gate_skips(self):
        res = pr_gates.evaluate(snap([red(), green(files=("tests/test_a.py",))]))
        self.assertEqual(status(res, "builder_no_red_test_change"), "skip")


class RedTestsOnlyGateTest(unittest.TestCase):
    def test_red_commit_touching_an_implementation_file_fails(self):
        res = pr_gates.evaluate(snap([red(files=("tests/test_a.py", "src/a.py")), green()]), CFG)
        self.assertEqual(status(res, "red_tests_only"), "fail")

    def test_red_commit_with_only_test_files_passes(self):
        res = pr_gates.evaluate(snap([red(files=("tests/test_a.py", "pkg/b_test.go")), green()]), CFG)
        self.assertEqual(status(res, "red_tests_only"), "pass")

    def test_without_test_writer_accounts_the_gate_skips(self):
        res = pr_gates.evaluate(snap([red(files=("src/a.py",)), green()]))
        self.assertEqual(status(res, "red_tests_only"), "skip")


if __name__ == "__main__":
    unittest.main()
