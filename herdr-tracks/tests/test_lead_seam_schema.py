import json
import unittest
from pathlib import Path

import _paths
import test_lead_local_decisions as local
from test_lead_run import GOOD_BUILD, ok
from test_red_by_tester_chain import chain_drive

CLASSES = {"none", "seam", "scope", "acceptance", "permission", "irreversible", "rule"}


def enums(node):
    if isinstance(node, dict):
        field = node.get("needs_decision")
        if isinstance(field, dict) and "enum" in field:
            yield field["enum"]
        for child in node.values():
            yield from enums(child)


class SeamSchemaTest(unittest.TestCase):
    def test_dispatched_roles_can_report_every_decision_class(self):
        case = local.LocalDecisionTest()
        case.setUp()
        case.drive = chain_drive([ok(GOOD_BUILD)])
        dispatch = case.dispatch
        found = {}

        def respond(argv):
            schema = json.loads(Path(local.val(argv, "--schema-file")).read_text(encoding="utf-8"))
            found[local.val(argv, "--name")] = list(enums(schema))
            return dispatch(argv)

        case.dispatch = respond
        case.assert_completed(case.run_issue())
        self.assertTrue(found)
        for name, fields in found.items():
            with self.subTest(name=name):
                self.assertTrue(fields)
                for field in fields:
                    self.assertEqual(set(field), CLASSES)
