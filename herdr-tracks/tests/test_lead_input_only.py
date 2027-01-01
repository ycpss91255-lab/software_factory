import unittest

import test_lead_decision_checks as base


class InputOnly(unittest.TestCase):
    def test_command_input_changes_keep_the_same_expectation(self):
        command = "discover -s tests"
        for argument in ("COMMAND", repr(command)):
            with self.subTest(argument=argument):
                declaration = f"COMMAND = {command!r}" if argument == "COMMAND" else ""
                before = f"""import unittest

{declaration}

def decide(command):
    return 0 if command.startswith('discover ') else 1

class Commands(unittest.TestCase):
    def test_path(self):
        self.assertEqual(decide({argument}), 0)
"""
                after = before.replace(command, command + " -p test_a.py")
                evidence = dict(scope=[base.FILE], reversible=True, external_writes=[],
                                red_names=["test_path"], replay=dict(red=["test_path"], green=True))
                base.DecisionChecks().check("strengthen_tests", {base.FILE: before},
                                            {base.FILE: after}, evidence, True)
