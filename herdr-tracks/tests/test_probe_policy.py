import unittest

import test_role_duties as fixture


class ProbePolicy(unittest.TestCase):
    def test_only_tester_can_run_fixed_probe(self):
        hook = fixture.RoleDuties().hook
        command = ("python3 -I /w/.herdr-tracks/app/tools/probe.py "
                   f"--worktree {fixture.WT} --head {'a' * 40} --timeout 2 "
                   "<<'PY'\nprint(1)\nPY")
        for role, cmd in (("tester", "echo x > data"), ("tester", "echo x > /w/.box/data"),
                          ("builder", command), ("reviewer", command),
                          ("tester", command + "\necho x > data"),
                          ("tester", command.replace(fixture.WT, "/w/worktree/2/y"))):
            with self.subTest(role=role, cmd=cmd):
                self.assertEqual(hook(role, cmd).returncode, 2)
        result = hook("tester", command)
        self.assertEqual(result.returncode, 0, result.stderr)
