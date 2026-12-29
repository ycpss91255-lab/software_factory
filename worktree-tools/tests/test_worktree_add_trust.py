import os
import stat
import tempfile

from helpers import WsCase


class WorktreeAddTrustTest(WsCase):
    def fake_trust(self):
        d = tempfile.mkdtemp(dir=self.root)
        log = os.path.join(d, "log")
        p = os.path.join(d, "trust.py")
        with open(p, "w", encoding="utf-8") as f:
            f.write(f'import sys\nopen({log!r}, "a").write(" ".join(sys.argv[1:]) + "\\n")\nsys.exit(int(open({os.path.join(d, "rc")!r}).read()) if __import__("os").path.exists({os.path.join(d, "rc")!r}) else 0)\n')
        return p, log, os.path.join(d, "rc")

    def test_calls_trust_for_new_worktree_when_config_given(self):
        tp, log, _ = self.fake_trust()
        p = self.script("worktree-add.sh", self.ws, "fix/9-trust", env={"HERDR_TRACKS_CONFIG": "/cfg.toml", "TRUST_PY": tp})
        self.assertEqual(p.returncode, 0, p.stderr)
        target = os.path.join(self.ws, "worktree", "9", "trust")
        line = open(log, encoding="utf-8").read().strip()
        self.assertIn(f"--path {target}", line)
        self.assertIn("--auto-config /cfg.toml", line)
        self.assertEqual(p.stdout.strip(), target)

    def test_calls_trust_as_lead_role(self):
        tp, log, _ = self.fake_trust()
        p = self.script("worktree-add.sh", self.ws, "fix/12-lead", env={"HERDR_TRACKS_CONFIG": "/cfg.toml", "TRUST_PY": tp})
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("--role lead", open(log, encoding="utf-8").read())

    def test_no_call_without_config(self):
        tp, log, _ = self.fake_trust()
        p = self.script("worktree-add.sh", self.ws, "fix/10-none",
                        env={"TRUST_PY": tp, "HERDR_TRACKS_CONFIG": ""})
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertFalse(os.path.exists(log))

    def test_trust_failure_only_warns(self):
        tp, log, rc = self.fake_trust()
        open(rc, "w").write("2")
        p = self.script("worktree-add.sh", self.ws, "fix/11-warn", env={"HERDR_TRACKS_CONFIG": "/cfg.toml", "TRUST_PY": tp})
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(os.path.isdir(os.path.join(self.ws, "worktree", "11", "warn")))
        self.assertIn("trust", p.stderr)
