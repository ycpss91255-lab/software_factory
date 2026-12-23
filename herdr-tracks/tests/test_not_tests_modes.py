import test_not_tests_gates as gates
from test_not_tests_gates import G, SCRIPT, green, red, snap, status

DOC = "doc/test/unit.md"
CONFIG = {**gates.CFG, "test": {"not_tests": ["script/test/", "doc/test/"]}}
CASES = ((SCRIPT, "120000", "fail"), (SCRIPT, None, "fail"), (SCRIPT, "100755", "pass"), (DOC, "100644", "pass"))


class DeclaredFileModes(gates.checks.unittest.TestCase):
    def test_merge_gate_requires_regular_file_in_declared_directory(self):
        for path, mode, expected in CASES:
            with self.subTest(path=path, mode=mode):
                merge = green(sha="d" * 40, subject="Merge branch 'agent'", files=(), body="")
                merge.update(parents=[G, "f" * 40], remerge_paths=[path], remerge_blobs={})
                if mode in ("100644", "100755"):
                    merge["remerge_blobs"] = {path: "b" * 40}
                if mode:
                    merge["remerge_modes"] = {path: mode}
                res = gates.pr_gates.evaluate(snap([red(), green(), merge]), CONFIG)
                self.assertEqual(status(res, "builder_no_red_test_change"), expected)

    def test_refactor_gate_requires_regular_file_in_declared_directory(self):
        for path, mode, expected in CASES:
            with self.subTest(path=path, mode=mode):
                change = green(sha="c" * 40, subject="refactor(x): 整理（REFACTOR）（#7）", files=(path,),
                               body=f"Green: {G}\n")
                change["files"][0]["status"] = "modified"
                if mode:
                    change["files"][0]["mode"] = mode
                res = gates.pr_gates.evaluate(snap([red(), green(), change]), CONFIG)
                self.assertEqual(status(res, "refactor_no_test_change"), expected)
