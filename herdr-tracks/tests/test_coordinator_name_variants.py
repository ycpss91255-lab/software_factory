import unittest

import test_coordinator_name as base


setUpModule = base.setUpModule


class VariantNameTest(base.Env):
    herdr = base.WorkspaceNameTest.herdr
    configure = base.WorkspaceNameTest.configure
    precheck = base.WorkspaceNameTest.precheck

    def test_mismatch_with_other_workspace_code(self):
        self.configure("ab-coordinator")
        for entry in (self.precheck, self.dispatch):
            with self.subTest(entry=entry.__name__):
                _, out, err = entry()
                message = "\n".join(line for line in (out + err).splitlines()
                                    if not line.startswith('{"names":'))
                self.assertIn("ab-coordinator", message)
                self.assertIn("sf-coordinator", message)

    def test_dispatch_never_hands_configured_name_to_lead(self):
        self.configure("claude_workflow")
        self.dispatch()
        for call in self.launcher.call_args_list:
            self.assertEqual(call.kwargs.get("coordinator"), "sf-coordinator")

    def test_matching_name_hands_workspace_name_to_lead(self):
        self.configure("sf-coordinator")
        rc, out, err = self.dispatch()
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(self.launcher.call_args.kwargs.get("coordinator"), "sf-coordinator")


if __name__ == "__main__":
    unittest.main()
