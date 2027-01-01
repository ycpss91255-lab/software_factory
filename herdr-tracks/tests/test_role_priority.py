import os
import shlex
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _paths  # noqa: F401
import herdr_drive  # noqa: E402


class RolePriorityTest(unittest.TestCase):
    def test_role_and_child_have_lower_priority_than_driver_and_pane_host(self):
        baseline = os.nice(0)
        for name in (None, "sf-i7-builder", "sf-i7-tester", "sf-i7-reviewer-spec"):
            with self.subTest(role=name or "lead"):
                init = herdr_drive.pane_init_cmd(
                    "fixture", ".", issue=7, policy_env={"AGENT_NAME": name} if name else {})
                probe = (
                    "import os, subprocess, sys; print(os.nice(0), flush=True); "
                    "subprocess.run([sys.executable, '-I', '-c', 'import os; print(os.nice(0))'], check=True)"
                )
                role = shlex.join([sys.executable, "-I", "-c", probe])
                script = f"gh() {{ :; }}; {init}; exec {role}"
                with subprocess.Popen(["bash", "-c", script], stdout=subprocess.PIPE,
                                      text=True, env={"PATH": os.defpath}) as pane:
                    output, _ = pane.communicate(timeout=10)
                self.assertEqual(pane.returncode, 0)
                worker, child = map(int, output.splitlines()[-2:])
                self.assertEqual(os.nice(0), baseline)
                self.assertGreater(worker, baseline)
                self.assertEqual(child, worker)
