import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import time
import unittest
from unittest.mock import patch

import _paths
from _snapshot_gh import snapshot_reply
from init_helpers import complete_marker, dispatched, fake_gh_login
from sandbox_helpers import DOCKERFILE, FakeDocker
import lead_run
from test_swap_admission import sample
import test_remote_suite as remote
from test_two_stage_review import LeadIO, called, two_stage


def setUpModule():
    fake_gh_login()


class RemoteLead(unittest.TestCase):
    def exercise(self, *modes, resume=False, restart=0):
        suites = [remote.RemoteSuite().execute(mode) for mode in modes]
        head = suites[0][2]
        s = two_stage()
        root = Path(s.tmp)
        complete_marker(s.r.ws, home=s.tmp, lint_since=None)
        src = Path(s.r.ws) / "src"
        src.mkdir(exist_ok=True)
        (src / "Dockerfile").write_text(DOCKERFILE)
        docker = FakeDocker()
        run = subprocess.run

        def probe(argv, *args, **kwargs):
            if argv[0] == "docker":
                return subprocess.CompletedProcess(argv, *docker(argv[1:]))
            return run(argv, *args, **kwargs)

        config = root / "c.toml"
        config.write_text(
            f'[workspace]\nws_dir={json.dumps(s.r.ws)}\n'
            '[sandbox]\nenabled=true\nbase_image="proj:devel"\n'
            '[roles]\ncoding="codex"\nreview="claude"\nfinal_review="claude"\n'
            '[forge]\nrepo="o/r"\n[forge.accounts]\nadmin="adm"\nlead="led"\nbuilder="bld"\n'
            'test_writer="tw"\nacceptance="acc"\nreviewer="rev"\nfinal_reviewer="fin-acct"\n'
            '[remote_test]\n' + "".join(f"{k}={json.dumps(v)}\n" for k, v in remote.REMOTE.items()))
        forge = s.io
        log = LeadIO([])
        forge.issue_url = log.issue_url
        forge.comment = log.comment
        forge.posted = log.comments
        forge.add_label = log.add_label
        forge.record_decision = log.record_decision
        client = lead_run.lead_io.LeadIO("o/r", "led", box=s.box)
        client.branch = "feat/7-demo"
        forge.first_dispatch_error = client.first_dispatch_error
        forge.pr_state = lambda n: dict(number=12, state="OPEN", headRefOid=head)
        forge.pr_binding = lambda pr: dict(repo="o/r", pr=pr, base="agent", head_sha=head, head_ref=forge.branch)
        forge.verify = lambda n: forge._verifier(n)
        forge.fix = lambda n, feedback: forge._fixer(n, feedback)
        attempts = []
        resumed_at = []
        now = [time.time()]

        def advance(seconds):
            now[0] += seconds

        def github(*args):
            if args[:2] in (("pr", "view"), ("api", "graphql")):
                return snapshot_reply(args, dict(forge.snap, commits=[{"oid": head}]))
            if args[:2] == ("api", f"repos/o/r/commits/{head}"):
                return json.dumps({"commit": {"message": "docs(demo): 說明（#7）",
                                              "author": {"email": "bld@users.noreply.github.com"}},
                                   "files": []})
            if args[:2] == ("pr", "diff"):
                return ""
            if any("/statuses" in arg for arg in args):
                return json.dumps([current()[1]] if attempts else [])
            raise AssertionError(args)

        forge.gh = github

        def current():
            if resumed_at:
                return suites[-1] if len(attempts) > resumed_at[0] + 1 else suites[0]
            if resume:
                return suites[0]
            return suites[min(len(attempts), len(suites)) - 1]

        def shell(argv, **kwargs):
            if argv[0] == "git" and argv[-2:] == ["rev-parse", "HEAD"]:
                return 0, head
            if any(str(arg).endswith("full_suite.py") for arg in argv):
                attempts.append(now[0])
                result = current()[0]
                return result.returncode, result.stdout + result.stderr
            return s.r.sh(argv, **kwargs)

        args = ["--config", str(config), "--issue", "7", "--slug", "demo", "--ws", s.r.ws,
                "--cwd", s.tmp, "--box", s.box, "--base", "agent", "--max-failures", "1"]
        outputs = []
        dispatched(self, args, home=s.tmp, docker=docker)
        run = subprocess.run
        with (patch.dict(os.environ, HOME=s.tmp),
              patch("resources.local_sample", return_value=sample(0, 0)),
              patch.object(subprocess, "run", probe),
              patch.object(lead_run.team_layout, "subprocess_run", s.fh),
              patch.object(lead_run.lead_io, "LeadIO", return_value=forge),
              patch.object(lead_run, "_default_drive", s.drive),
              patch.object(lead_run, "_default_sh", shell),
              patch.object(time, "time", lambda: now[0]),
              patch.object(time, "sleep", advance)):
            for _ in range(40):
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    rc = lead_run.main(args, home=s.tmp)
                outputs.append(out.getvalue())
                if resume and rc != 4 and attempts:
                    resume = False
                    self.assertIn("逾時", forge.posted[-1])
                    resumed_at.append(len(attempts))
                    continue
                if restart and rc != 4 and len(attempts) == restart:
                    restart = 0
                elif rc != 4:
                    break
                advance(600)
        self.assertTrue(attempts, (outputs, called(s), forge.posted[-1:]))
        return s, attempts, outputs, log.log

    def test_failure_returns_to_builder(self):
        s, _, outputs, _ = self.exercise("7")
        self.assertEqual(sum("builder" in n for n in called(s)), 2, outputs)
        self.assertIn("full-suite 失敗", s.drive.tasks["i7-codex-builder"][1])

    def test_environment_escalates_without_fix(self):
        for mode in ("offline", "busy", "missing", "cleanup"):
            with self.subTest(mode=mode):
                s, attempts, outputs, log = self.exercise(mode)
                self.assertEqual(sum("builder" in n for n in called(s)), 1, outputs)
                self.assertEqual(s.io.fix_rounds(), 0)
                self.assertFalse(any("review-spec-r2" in n for n in called(s)))
                if mode in ("offline", "busy"):
                    self.assertGreater(len(set(attempts)), 1)
                else:
                    self.assertEqual(len(attempts), 1)
                self.assertTrue(any(item[0] == "label" for item in log), log)
                reason = {"offline": "連線|連不上|連接", "busy": "資源|記憶體",
                          "missing": "工具|mount", "cleanup": "清除|清理|殘留"}
                self.assertRegex(s.io.posted[-1], reason[mode])

    def test_ssh_configuration_error(self):
        for mode in ("bad-target", "absent-ssh", "parser-timeout"):
            with self.subTest(mode=mode, entry="lead"):
                s, attempts, outputs, log = self.exercise(mode)
                self.assertEqual(sum("builder" in n for n in called(s)), 1, outputs)
                self.assertEqual(s.io.fix_rounds(), 0)
                self.assertEqual(len(attempts), 1)
                self.assertTrue(any(item[0] == "label" for item in log), log)
                self.assertIn("ssh", s.io.posted[-1].lower())
            with self.subTest(mode=mode, entry="full_suite"):
                result, rows, _ = remote.RemoteSuite().execute(mode)
                self.assertEqual(result.returncode, 78, result.stderr)
                self.assertTrue(rows)
                self.assertEqual(rows[0]["state"], "error")

    def test_running_environment_keeps_round(self):
        for mode in ("residue", "dropped"):
            with self.subTest(mode=mode):
                s, _, outputs, log = self.exercise(mode)
                self.assertEqual(sum("builder" in n for n in called(s)), 1, outputs)
                self.assertEqual(s.io.fix_rounds(), 0)
                self.assertFalse(any("review-spec-r2" in n for n in called(s)))
                self.assertTrue(any(item[0] == "label" for item in log), log)
                self.assertRegex(s.io.posted[-1], "清除|殘留" if mode == "residue" else "連線|中斷")

    def test_resume_after_remote_timeout(self):
        s, attempts, outputs, log = self.exercise("offline", "0", resume=True)
        self.assertTrue(any(item[0] == "label" for item in log), log)
        self.assertEqual(called(s)[-1], "i7-claude-review-final", outputs)
        self.assertGreater(attempts[-1], attempts[-2])
        self.assertEqual(s.io.fix_rounds(), 0)

    def test_wait_restarts_after_escalation(self):
        for mode in ("missing", "cleanup"):
            with self.subTest(mode=mode):
                s, attempts, outputs, log = self.exercise("offline", mode, "offline", "0", restart=2)
                self.assertEqual(len(attempts), 4, s.io.posted[-1])
                self.assertTrue(any(item[0] == "label" for item in log), log)
                self.assertEqual(called(s)[-1], "i7-claude-review-final", outputs)
                self.assertEqual(s.io.fix_rounds(), 0)

    def test_recovery_continues_same_round(self):
        for mode in ("offline", "busy"):
            with self.subTest(mode=mode):
                s, attempts, outputs, _ = self.exercise(mode, "0")
                self.assertEqual(sum("builder" in n for n in called(s)), 1, outputs)
                self.assertEqual(len(attempts), 2)
                self.assertEqual(called(s)[-1], "i7-claude-review-final")
                self.assertEqual(s.io.fix_rounds(), 0)
