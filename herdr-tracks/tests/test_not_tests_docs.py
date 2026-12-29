import test_not_tests_gates as gates


class DeclaredDocs(gates.checks.unittest.TestCase):
    setUp = gates.DeclaredGates.setUp
    evaluate = gates.DeclaredGates.evaluate
    edit = gates.DeclaredGates.edit

    def test_builder_syncs_existing_test_list_in_green_commit(self):
        change = self.edit("doc/test/unit.md")
        change["files"].append({"path": "src/a.py", "status": "modified", "additions": 1, "deletions": 1})
        res = self.evaluate([gates.red(), change])
        self.assertEqual(gates.status(res, "red_tests_only"), "pass")
        self.assertEqual(gates.status(res, "builder_no_red_test_change"), "pass", res)
