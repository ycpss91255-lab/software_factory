import io
import json
import os
import subprocess
import sys
import unittest
from contextlib import redirect_stdout, redirect_stderr

HERE = os.path.dirname(__file__)
import _paths  # noqa: F401
from init_helpers import complete_marker, state_file, topic_record  # noqa: E402
import coordinator  # noqa: E402
import herdr_drive  # noqa: E402
import launch_env  # noqa: E402
import lead_run  # noqa: E402

CFG = ('[roles]\ncoding="codex"\nsupervise="claude"\nreview="claude"\ntriage="claude"\nresearch="agy"\n'
       '[workspace]\ndefault_branch="main"\n'
       '[coordinator]\nname="coord-main"\n[forge]\nrepo="o/r"\n[forge.accounts]\nadmin="adm"\nlead="lead-acct"\nbuilder="bld"\ntest_writer="tw"\nacceptance="acc"\nfinal_reviewer="fin"\nreviewer="rev"\n')


def git(*a, cwd):
    subprocess.run(["git", "-c", "user.email=a@users.noreply.github.com", "-c", "user.name=t", *a],
                   cwd=cwd, check=True, capture_output=True)


def setUpModule():
    from init_helpers import fake_gh_login
    fake_gh_login()


class LeadRunBoxTest(unittest.TestCase):
    def setUp(self):
        self.tmp = _paths.tmpdir()
        self.cfg = os.path.join(self.tmp, "c.toml")
        with open(self.cfg, "w", encoding="utf-8") as f:
            f.write(CFG)
        self.ws = os.path.join(self.tmp, "p_ws")
        self.src = os.path.join(self.ws, "src")
        os.makedirs(self.src)

    def build_runner(self, extra=()):
        captured = {}
        orig = lead_run.Runner

        class Spy(orig):
            def __init__(s, *a, **k):
                captured["box"] = a[10]
                super().__init__(*a, **k)
        lead_run.Runner = Spy
        try:
            with redirect_stdout(io.StringIO()):
                complete_marker(self.ws)
                rc = lead_run.main(["--config", self.cfg, "--issue", "7", "--slug", "demo", "--ws", self.ws,
                                    "--cwd", self.src, "--dry-run", *extra])
        finally:
            lead_run.Runner = orig
        return rc, captured["box"]

    def test_default_box_is_ws_dot_box_not_cwd_cache(self):
        rc, box = self.build_runner()
        self.assertEqual(rc, 0)
        self.assertEqual(box, herdr_drive.default_box(self.ws))
        self.assertEqual(box, os.path.join(self.ws, ".box"))
        self.assertNotIn(self.src, box)

    def test_explicit_box_still_wins(self):
        rc, box = self.build_runner(["--box", os.path.join(self.tmp, "mybox")])
        self.assertEqual(box, os.path.join(self.tmp, "mybox"))

    def test_src_stays_clean_after_runner_writes_state(self):
        git("init", "-q", cwd=self.src)
        rc, box = self.build_runner()
        os.makedirs(box, exist_ok=True)
        with open(os.path.join(box, "lead-7.state.json"), "w") as f:
            f.write("{}")
        st = subprocess.run(["git", "status", "--porcelain"], cwd=self.src, capture_output=True, text=True).stdout
        self.assertEqual(st.strip(), "")


class CoordinatorStateWarnTest(unittest.TestCase):
    def test_state_inside_worktree_is_rejected(self):
        tmp = _paths.tmpdir()
        cfg = os.path.join(tmp, "c.toml")
        with open(cfg, "w", encoding="utf-8") as f:
            f.write(CFG)
        src = os.path.join(tmp, "p_ws", "src")
        os.makedirs(src)
        git("init", "-q", cwd=src)
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            complete_marker(os.path.join(tmp, "p_ws"))
            topic_record(os.path.join(tmp, "p_ws"))
            rc = coordinator.main(["dispatch", "--config", cfg, "--issue", "7", "--slug", "demo", "--ws", os.path.join(tmp, "p_ws"),
                              "--cwd", src, "--state", os.path.join(src, "s.json")],
                             launcher=lambda *a, **k: "i7-claude-lead", now=1)
        self.assertNotEqual(rc, 0, out.getvalue())
        self.assertIn(".box/coord/state.json", out.getvalue())
        self.assertFalse(os.path.exists(os.path.join(src, "s.json")))

    def test_state_outside_worktree_no_warning(self):
        tmp = _paths.tmpdir()
        cfg = os.path.join(tmp, "c.toml")
        ws = os.path.join(tmp, "p_ws")
        with open(cfg, "w", encoding="utf-8") as f:
            f.write(launch_env.prepare(self, CFG, ws))
        topic_record(ws)
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = coordinator.main(["dispatch", "--config", cfg, "--issue", "7", "--slug", "demo", "--ws", ws,
                                   "--cwd", tmp, "--state", state_file(ws)],
                                  run=lambda argv: (0, '{"result": {"agents": []}}'),
                                  launcher=lambda *a, **k: "i7-claude-lead", now=1)
        self.assertEqual(rc, 0, out.getvalue() + err.getvalue())
        self.assertNotIn("git 工作樹", err.getvalue())


class NoLegacyDefaultTest(unittest.TestCase):
    def test_source_has_no_cache_agents_default(self):
        for name in ("lead_run.py", "coordinator.py"):
            with open(os.path.join(HERE, "..", "use", name), encoding="utf-8") as f:
                self.assertNotIn('".cache", "agents"', f.read(), name)
                f.seek(0)
                self.assertNotIn("<cwd>/.cache/agents", f.read(), name)


if __name__ == "__main__":
    unittest.main()
