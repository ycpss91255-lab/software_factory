import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

import _paths
from init_helpers import complete_marker
import test_lead_run


class ReviewOnlyTest(unittest.TestCase):
    def setUp(self):
        self.ws = Path(_paths.tmpdir()) / "demo_ws"
        self.repo = self.ws / "src"
        self.repo.mkdir(parents=True)
        complete_marker(str(self.ws))
        self.box = self.ws / ".box"
        self.box.mkdir(exist_ok=True)
        self.config = self.ws / "config.toml"
        self.config.write_text(test_lead_run.BaseResolveTest.CFG % 'code_review="claude"\n')
        self.git("init", "-q", "-b", "topic")
        self.git("config", "user.name", "fixture")
        self.git("config", "user.email", "fixture@example.test")
        self.base = self.commit("before")
        self.head = self.commit("after")
        self.git("branch", "candidate")
        self.driver = self.ws / "driver.py"
        self.driver.write_text("raise SystemExit(1)\n")
        for name in ("gh", "herdr"):
            exe = self.ws / name
            exe.write_text("#!/bin/sh\nexit 1\n")
            exe.chmod(0o755)

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.repo, text=True).strip()

    def commit(self, value):
        (self.repo / "demo").write_text(value)
        self.git("add", "demo")
        self.git("commit", "-qm", value)
        return self.git("rev-parse", "HEAD")

    def cli(self, start, target, **extra):
        env = dict(os.environ, HOME=str(self.ws), PATH=str(self.ws) + os.pathsep + os.environ["PATH"])
        env.update(extra)
        entry = Path(__file__).resolve().parents[1] / "use" / "lead_run.py"
        return subprocess.run(
            [sys.executable, "-I", entry, "--config", self.config, "--issue", "7", "--slug", "demo",
             "--ws", self.ws, "--cwd", self.repo, "--driver", self.driver,
             "--review-only", target, "--review-from", start],
            cwd=self.ws, env=env, text=True, capture_output=True, timeout=20)

    def test_reject_invalid_review_range_before_dispatch(self):
        for start, target in ((self.base[:8], self.head), (self.base, self.head[:8]),
                              ("a" * 40, self.head), (self.base, "b" * 40),
                              (self.head, self.head), (self.head, self.base)):
            with self.subTest(start=start, target=target):
                result = self.cli(start, target)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertTrue(json.loads(result.stdout)["error"])
                self.assertFalse(list(self.box.rglob("*.result.json")))
