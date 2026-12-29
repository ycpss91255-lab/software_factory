import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "init"))
try:
    import init_items
finally:
    sys.path.pop(0)


class Done:
    def __init__(self, rc=0, out=""):
        self.returncode, self.stdout, self.stderr = rc, out, ""


class RunGhTest(unittest.TestCase):
    def cfg(self, text):
        d = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(d, ignore_errors=True))
        p = os.path.join(d, "c.toml")
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        return p

    def env(self, path):
        e = {k: v for k, v in os.environ.items() if k != "HERDR_TRACKS_CONFIG"}
        if path:
            e["HERDR_TRACKS_CONFIG"] = path
        return mock.patch.dict(os.environ, e, clear=True)

    def test_no_config_means_no_query_at_all(self):
        with self.env(None), mock.patch.object(subprocess, "run") as run:
            rc, _ = init_items.run_gh(["issue", "list"], "/x")
        self.assertEqual(rc, 1)
        run.assert_not_called()

    def test_config_without_accounts_means_no_query(self):
        with self.env(self.cfg('[forge]\nrepo="o/r"\n')), mock.patch.object(subprocess, "run") as run:
            self.assertEqual(init_items.run_gh(["issue", "list"], "/x")[0], 1)
        run.assert_not_called()

    def test_query_uses_the_admin_account_token_only_in_the_child_environment(self):
        calls = []

        def fake(cmd, **kw):
            calls.append((cmd, kw))
            return Done(0, "SECRET-TOKEN\n") if cmd[:3] == ["gh", "auth", "token"] else Done(0, "[]")
        with self.env(self.cfg('[forge.accounts]\nadmin="adm"\nlead="ld"\n')), mock.patch.object(subprocess, "run", fake):
            rc, out = init_items.run_gh(["issue", "list"], "/x")
        self.assertEqual((rc, out), (0, "[]"))
        self.assertEqual(calls[0][0], ["gh", "auth", "token", "--user", "adm"])
        self.assertEqual(calls[1][0], ["gh", "issue", "list"])
        self.assertEqual(calls[1][1]["env"]["GH_TOKEN"], "SECRET-TOKEN")
        self.assertNotIn("SECRET-TOKEN", " ".join(calls[1][0]))

    def test_lead_account_is_the_fallback(self):
        def fake(cmd, **kw):
            return Done(0, "T") if cmd[:3] == ["gh", "auth", "token"] else Done(0, "[]")
        with self.env(self.cfg('[forge.accounts]\nlead="ld"\n')), mock.patch.object(subprocess, "run", side_effect=fake) as run:
            init_items.run_gh(["pr", "list"], "/x")
        self.assertEqual(run.call_args_list[0].args[0], ["gh", "auth", "token", "--user", "ld"])

    def test_missing_token_means_no_query(self):
        with self.env(self.cfg('[forge.accounts]\nadmin="adm"\n')), mock.patch.object(subprocess, "run", return_value=Done(1, "")):
            self.assertEqual(init_items.run_gh(["issue", "list"], "/x")[0], 1)


if __name__ == "__main__":
    unittest.main()
