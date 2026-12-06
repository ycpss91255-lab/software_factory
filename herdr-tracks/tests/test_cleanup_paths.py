import ast
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import _paths  # noqa: F401
import cleanup  # noqa: E402
import lead_run  # noqa: E402
from test_lead_run import FakeIO, make  # noqa: E402

USE = os.path.dirname(os.path.abspath(lead_run.__file__))


def script_refs(source):
    refs = []
    for node in ast.walk(ast.parse(source)):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "join"):
            continue
        args = node.args
        if not args or not (isinstance(args[0], ast.Name) and args[0].id == "HERE"):
            continue
        parts = [a.value for a in args[1:] if isinstance(a, ast.Constant) and isinstance(a.value, str)]
        if len(parts) == len(args) - 1 and parts and parts[-1].endswith((".py", ".sh")):
            refs.append(os.path.join(*parts))
    return refs


def missing_scripts(source, here):
    return [r for r in script_refs(source) if not os.path.isfile(os.path.join(here, r))]


class ScriptPathTest(unittest.TestCase):
    def test_every_script_lead_run_references_exists(self):
        with open(os.path.join(USE, "lead_run.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertTrue(script_refs(src))
        self.assertEqual(missing_scripts(src, USE), [])

    def test_missing_script_path_is_detected(self):
        src = 'import os\nHERE = "."\nx = os.path.join(HERE, "trust.py")\ny = os.path.join(HERE, "..", "shared", "trust.py")\n'
        self.assertEqual(missing_scripts(src, USE), ["trust.py"])

    def _cleanup_cmd(self, tmp):
        r, d, cmds = make(tmp, io=FakeIO(), config="/c/c.toml")
        r.ctx["pr"] = 12

        def sh(argv, timeout=None):
            cmds.append(list(argv))
            return 0, ""
        r.sh = sh
        r.cleanup(7)
        return [c for c in cmds if "cleanup.py" in " ".join(c)][0]

    def test_cleanup_command_scripts_exist(self):
        with tempfile.TemporaryDirectory() as tmp:
            c = self._cleanup_cmd(tmp)
        self.assertTrue(os.path.isfile(c[2]), c[2])
        trust = c[c.index("--trust-script") + 1]
        self.assertTrue(os.path.isfile(trust), trust)
        self.assertEqual(os.path.basename(os.path.dirname(trust)), "shared")

    def test_src_trust_hint_points_at_existing_script(self):
        import trust
        orig = trust.state
        trust.state = lambda *a, **k: "untrusted"
        try:
            out = lead_run.src_trust_block({"roles": {"supervise": "claude"}}, "/w", "/h")
        finally:
            trust.state = orig
        path = out["hint"].split("python3 ", 1)[1].split(" ", 1)[0]
        self.assertTrue(os.path.isfile(path), path)


class BoxDirTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.box = os.path.join(self._tmp.name, ".box")
        self.outside = os.path.join(self._tmp.name, "outside")
        os.makedirs(os.path.join(self.box, "i7-review-spec-r4", "sub"))
        os.makedirs(self.outside)
        for p in ("i7-review-spec-r4/a.log", "i7-review-spec-r4/sub/b.log", "i7-a.state.json", "i7-a.x.result.json",
                  "i70-a.state.json"):
            with open(os.path.join(self.box, p), "w", encoding="utf-8") as f:
                f.write("x")
        os.makedirs(os.path.join(self.box, "i70-review-r1"))
        with open(os.path.join(self.outside, "keep.txt"), "w", encoding="utf-8") as f:
            f.write("keep")
        os.symlink(self.outside, os.path.join(self.box, "i7-link"))
        os.symlink(self.outside, os.path.join(self.box, "i7-review-spec-r4", "out-link"))

    def run_cleanup(self):
        p = cleanup.plan(issue=7, pr_state="MERGED", agents=[], tabs=[], ws="<ws>", branch="feat/7-demo",
                         prune="<prune>", box=self.box, box_files=sorted(os.listdir(self.box)), issue_closed=True)
        return cleanup.execute(p, lambda cmd: (0, ""), dry_run=False)

    def test_issue_dir_and_files_removed(self):
        r = self.run_cleanup()
        item = [x for x in r["results"] if x["kind"] == "local_files"][0]
        self.assertEqual(item["status"], "done", item["output"])
        self.assertEqual(sorted(os.listdir(self.box)), ["i70-a.state.json", "i70-review-r1"])

    def test_symlinks_not_followed_and_other_issue_untouched(self):
        self.run_cleanup()
        self.assertTrue(os.path.isfile(os.path.join(self.outside, "keep.txt")))
        self.assertTrue(os.path.isdir(os.path.join(self.box, "i70-review-r1")))
        self.assertTrue(os.path.isfile(os.path.join(self.box, "i70-a.state.json")))


class TrustIsolatedTest(unittest.TestCase):
    def run_trust(self, args_for):
        with tempfile.TemporaryDirectory() as tmp:
            env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
            env["HOME"] = tmp
            return subprocess.run([sys.executable, "-I", lead_run.TRUST_PY, *args_for(tmp)], cwd=tmp, env=env,
                                  capture_output=True, text=True, timeout=60)

    def test_help_runs_isolated_outside_repo(self):
        p = self.run_trust(lambda tmp: ["--help"])
        self.assertEqual(p.returncode, 0, p.stderr)

    def test_lead_remove_dry_run_runs_isolated(self):
        p = self.run_trust(lambda tmp: ["--path", os.path.join(tmp, "d_ws", "worktree", "7", "demo"), "--role", "lead",
                                        "--ws", os.path.join(tmp, "d_ws"), "--remove"])
        self.assertEqual(p.returncode, 0, p.stderr)


if __name__ == "__main__":
    unittest.main()
