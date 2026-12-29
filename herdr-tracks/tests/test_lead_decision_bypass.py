import unittest

import _paths  # noqa: F401
import test_lead_decision_checks as base


class StrengthenBypass(unittest.TestCase):
    check = base.DecisionChecks.check

    def test_only_runnable_tests_count(self):
        evidence = dict(scope=[base.FILE], reversible=True, external_writes=[],
                        red_names=["test_path"], replay={"red": ["test_path"], "green": True})
        prefix = "from unittest import skip as omit\n"
        for case, replacement in (
            ("alias", "    @omit('disabled')\n    def test_other(self):\n        pass\n"),
            ("nested", "    def helper(self):\n        def test_other():\n            pass\n"),
        ):
            with self.subTest(case=case):
                source = prefix + base.OLD.split("    def test_other")[0] + replacement
                self.check("strengthen_tests", {base.FILE: prefix + base.OLD},
                           {base.FILE: source}, evidence, False)

    def test_disguised_weakening_is_denied(self):
        impl, more = "src/path.py", "tests/test_more.py"
        before = {base.FILE: base.OLD, impl: "x = 1\n", more: base.OLD}
        evidence = dict(scope=[base.FILE, impl, more], reversible=True, external_writes=["push", "comment"],
                        red_names=["test_path"], replay={"red": ["test_path"], "green": True})

        def verify(allowed, source=base.NEW, **files):
            after = {base.FILE: source, impl: "x = 1\n", more: base.OLD}
            for name, data in files.items():
                after[{"impl": impl, "more": more, "gate": ".claude/tests/test_hook.py"}[name]] = data
            after = {name: data for name, data in after.items() if data is not None}
            scope = evidence["scope"] + [name for name in after if name not in before]
            self.check("strengthen_tests", before, after, evidence | {"scope": scope}, allowed)

        verify(True, base.NEW.replace("        pass\n", "        self.assertTrue(True)\n"))
        verify(False, base.NEW.replace("        value = ", "        self.skipTest('x')\n        value = "))
        verify(False, base.NEW.replace("self.assertEqual(value, 'a')", "self.assertTrue(value)"))
        verify(False, impl="x = 2\n")
        verify(False, more=None)
        verify(False, gate=base.NEW)


class StashBypass(unittest.TestCase):
    check = base.DecisionChecks.check

    def test_common_conditions_apply_to_stash(self):
        path, other, gate = "src/path.py", "src/other.py", ".github/workflows/ci.yml"
        original = {path: "x = 1\n", other: "y = 1\n"}
        evidence = dict(scope=[path, other], reversible=True, external_writes=[], issue=7, worktree_issue=7,
                        pushed_uncommitted=False)

        def verify(allowed, before=original, after=original, **changes):
            self.check("stash_builder", before, after, evidence | changes, allowed)

        verify(True)
        verify(False, reversible=False)
        gated = {path: "x = 1\n", gate: "on: push\n"}
        verify(False, gated, gated, scope=[path, gate])
        verify(False, after={path: "x = 1\n", other: "y = 2\n"})
        verify(False, after={path: "x = 1\n", other: "y = 1\n", "src/new.py": "z = 1\n"})


if __name__ == "__main__":
    unittest.main()
