import os
import subprocess
import sys
import unittest

import _paths  # noqa: F401

TESTS = os.path.dirname(os.path.abspath(__file__))
OWN = ("HERDR_TRACKS_TEST_LANG_CONFIG", "HERDR_TRACKS_CONFIG")


def session_env(**extra):
    env = {k: v for k, v in os.environ.items() if k not in OWN}
    env.update(extra)
    return env


def run_module(pattern, env):
    return subprocess.run([sys.executable, "-I", "-m", "unittest", "discover", "-s", TESTS, "-p", pattern],
                          env=env, capture_output=True, text=True, timeout=600)


class AgentSessionTest(unittest.TestCase):
    def test_init_tests_pass_inside_an_agent_session(self):
        env = session_env(HERDR_TRACKS_AGENT="1", PYTHONDONTWRITEBYTECODE="1")
        for pattern in ("test_init_cli.py", "test_guided_registry.py"):
            with self.subTest(pattern=pattern):
                p = run_module(pattern, env)
                self.assertEqual(p.returncode, 0, pattern + "\n" + p.stderr[-3000:])


if __name__ == "__main__":
    unittest.main()
