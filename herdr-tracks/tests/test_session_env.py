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


LEAKS = {"HERDR_TRACKS_AGENT": "1", "HERDR_TRACKS_ISSUE": "999", "HERDR_GH_USER": "leak-user",
         "HERDR_WORKSPACE_ID": "wleak", "HERDR_COORDINATOR": "1", "HERDR_TRACKS_PUSH_TOKEN": "leak-token",
         "HERDR_ENV": "1", "HERDR_PANE_ID": "wleak:p1", "HERDR_SOCKET_PATH": "/nonexistent/leak.sock"}
PROBE = ("import json, os, sys; sys.path.insert(0, sys.argv[1]); import _paths; "
         "print(json.dumps({k: v for k, v in os.environ.items() if k.startswith('HERDR_')}))")


def probe(env):
    import json
    p = subprocess.run([sys.executable, "-I", "-c", PROBE, TESTS], env=env, capture_output=True, text=True, timeout=60)
    if p.returncode != 0:
        raise AssertionError(p.stderr[-2000:])
    return json.loads(p.stdout.strip().splitlines()[-1])


class SessionVarsTest(unittest.TestCase):
    def test_outermost_test_process_drops_every_session_herdr_var(self):
        seen = probe(session_env(**LEAKS))
        self.assertEqual(sorted(k for k in seen if k in LEAKS), [])
        self.assertEqual(sorted(seen), sorted(OWN))

    def test_child_process_keeps_herdr_vars_its_test_set_on_purpose(self):
        env = {**os.environ, "HERDR_TRACKS_AGENT": "1", "HERDR_TRACKS_ISSUE": "7"}
        seen = probe(env)
        self.assertEqual(seen.get("HERDR_TRACKS_AGENT"), "1")
        self.assertEqual(seen.get("HERDR_TRACKS_ISSUE"), "7")
        self.assertEqual(seen.get("HERDR_TRACKS_TEST_LANG_CONFIG"), os.environ["HERDR_TRACKS_TEST_LANG_CONFIG"])


if __name__ == "__main__":
    unittest.main()
