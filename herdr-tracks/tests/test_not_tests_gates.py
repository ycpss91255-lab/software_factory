import test_not_tests_checks as checks
from test_not_tests_checks import SCRIPT, pr_gates
from test_red_by_tester_gates import CFG, G, green, premise, red, snap, status


class DeclaredGates(checks.unittest.TestCase):
    setUp = checks.PathChecks.setUp

    def evaluate(self, commits, **extra):
        pr = snap(commits)
        for commit in commits:
            for file in commit["files"]:
                file.setdefault("mode", "100755")
        pr["files"] = [file for commit in commits for file in commit["files"]]
        return pr_gates.evaluate(pr, {**CFG, "test": {"not_tests": ["script/test/"]}, **extra})

    def edit(self, path, previous=None):
        commit = green()
        commit["files"] = [{"path": path, "status": "modified", "additions": 1, "deletions": 1}]
        if previous:
            commit["files"][0].update(status="renamed", previous_filename=previous)
        return commit

    def test_builder_gate_requires_regular_file_in_declared_directory(self):
        for mode in ("120000", None):
            with self.subTest(mode=mode):
                change = self.edit(SCRIPT)
                if mode is not None:
                    change["files"][0]["mode"] = mode
                pr = snap([red(), change])
                pr["files"] = change["files"]
                gate = pr_gates.gate_builder_tests(pr, {**CFG, "test": {"not_tests": ["script/test/"]}})
                self.assertEqual(gate["status"], "fail", gate)
                self.assertIn(SCRIPT, gate["detail"])

    def test_builder_gate_allows_only_unlocked_scripts(self):
        for path, previous, locked in (
            (SCRIPT, "tests/unit.sh", False),
            ("Script/test/test.sh", None, False),
            ("my/script/test/test.sh", None, False),
            ("script/test/test_a.py", None, False),
            ("script/test/a_test.py", None, False),
            ("script/test/a.bats", None, False),
            (SCRIPT, None, True),
        ):
            with self.subTest(path=path, previous=previous, locked=locked):
                first = red(files=("tests/test_a.py", SCRIPT) if locked else ("tests/test_a.py",))
                res = self.evaluate([first, self.edit(path, previous)])
                self.assertEqual(status(res, "builder_no_red_test_change"), "fail")
        res = self.evaluate([red(files=("script/test/test_a.py", "script/test/a.bats")), self.edit(SCRIPT)])
        self.assertEqual(status(res, "red_tests_only"), "pass")
        self.assertEqual(status(res, "builder_no_red_test_change"), "pass")

    def test_refactor_gate_allows_scripts_but_not_test_names(self):
        for path, expected in (("script/test/a.bats", "fail"), ("script/test/test_a.py", "fail"), (SCRIPT, "pass")):
            with self.subTest(path=path):
                change = green(sha="c" * 40, subject="refactor(x): 整理（REFACTOR）（#7）", files=(path,),
                               body=f"Green: {G}\n")
                res = self.evaluate([red(), green(), change])
                self.assertEqual(status(res, "refactor_no_test_change"), expected)

    def test_script_change_without_red_is_code(self):
        res = self.evaluate([self.edit(SCRIPT)], require_red=False)
        with self.subTest(case="no_behavior"):
            self.assertEqual(status(res, "commit_chain"), "fail")
        res = self.evaluate([premise(path=SCRIPT)])
        with self.subTest(case="premise"):
            self.assertEqual(status(res, "commit_chain"), "fail")

    def test_merge_of_script_needs_no_tester_proof(self):
        for path, expected in (("script/test/a.bats", "fail"), (SCRIPT, "pass")):
            with self.subTest(path=path):
                merge = green(sha="d" * 40, subject="Merge branch 'agent'", files=(), body="")
                merge.update(parents=[G, "f" * 40], remerge_paths=[path], remerge_blobs={path: "b" * 40})
                merge["remerge_modes"] = {path: "100755"}
                res = self.evaluate([red(), green(), merge])
                self.assertEqual(status(res, "builder_no_red_test_change"), expected)
