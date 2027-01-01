import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

import _paths  # noqa: F401
import lead_run  # noqa: E402
from init_helpers import complete_marker  # noqa: E402

CFG = ('[roles]\ncoding="codex"\nsupervise="claude"\nreview="claude"\ntriage="claude"\nresearch="agy"\n'
       '[forge]\nrepo="o/r"\n[forge.accounts]\nadmin="adm"\nlead="led"\nbuilder="bld"\ntest_writer="tw"\n'
       'acceptance="acc"\nfinal_reviewer="fin"\nreviewer="rev"\n')


class DryRunOfflineTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.ws = os.path.join(self.tmp, "p_ws")
        os.makedirs(os.path.join(self.ws, "src"))
        complete_marker(self.ws)
        self.cfg = os.path.join(self.tmp, "c.toml")
        with open(self.cfg, "w", encoding="utf-8") as f:
            f.write(CFG)
        self.log = os.path.join(self.tmp, "gh.log")
        bindir = os.path.join(self.tmp, "bin")
        os.makedirs(bindir)
        gh = os.path.join(bindir, "gh")
        with open(gh, "w", encoding="utf-8") as f:
            f.write(f'#!/bin/sh\necho "$@" >> "{self.log}"\nexit 1\n')
        os.chmod(gh, 0o755)
        patcher = mock.patch.dict(os.environ, {"PATH": bindir + os.pathsep + os.environ.get("PATH", "")})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.run_calls = []

    def fake_run(self, cmd, **kw):
        self.run_calls.append(list(cmd))
        return 1, "", "offline"

    def gh_calls(self):
        if not os.path.exists(self.log):
            return []
        with open(self.log, encoding="utf-8") as f:
            return f.read().splitlines()

    def dry_run(self, *extra):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = lead_run.main(["--config", self.cfg, "--issue", "7", "--slug", "demo", "--ws", self.ws,
                                "--cwd", os.path.join(self.ws, "src"), "--dry-run", *extra], run=self.fake_run)
        return rc, out.getvalue()

    def test_dry_run_with_base_never_calls_gh_and_marks_research_unchecked(self):
        rc, out = self.dry_run("--base", "agent")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.gh_calls(), [])
        self.assertEqual([c for c in self.run_calls if c[:1] == ["gh"]], [])
        plan = json.loads(out)
        self.assertEqual(plan["unchecked"], ["research"])

    def test_dry_run_without_base_never_calls_gh_and_marks_base_unchecked(self):
        rc, out = self.dry_run()
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.gh_calls(), [])
        self.assertEqual([c for c in self.run_calls if c[:1] == ["gh"]], [])
        plan = json.loads(out)
        self.assertIsNone(plan["base"])
        self.assertEqual(sorted(plan["unchecked"]), ["base", "research"])

    def assert_merge_timeout(self, expected):
        timeouts = []
        constructor = lead_run.lead_io.LeadIO

        def capture(*args, **kwargs):
            instance = constructor(*args, **kwargs)
            timeouts.append(instance.merge_timeout)
            return instance

        with mock.patch.object(lead_run.lead_io, "LeadIO", side_effect=capture):
            rc, out = self.dry_run()
        self.assertEqual(rc, 0, out)
        self.assertEqual(timeouts, [expected])

    def test_main_passes_configured_merge_timeout(self):
        with open(self.cfg, "a", encoding="utf-8") as f:
            f.write("[merge]\nmerge_timeout = 1350\n")
        self.assert_merge_timeout(1350)

    def test_main_defaults_to_900_seconds_without_merge_config(self):
        self.assert_merge_timeout(900)

    def test_dry_run_uses_configured_default_branch_without_gh(self):
        with open(self.cfg, "a", encoding="utf-8") as f:
            f.write('[workspace]\ndefault_branch = "agent"\n')
        rc, out = self.dry_run()
        self.assertEqual(rc, 0, out)
        self.assertEqual([c for c in self.run_calls if c[:1] == ["gh"]], [])
        plan = json.loads(out)
        self.assertEqual(plan["base"], "agent")
        self.assertEqual(plan["unchecked"], ["research"])


if __name__ == "__main__":
    unittest.main()
