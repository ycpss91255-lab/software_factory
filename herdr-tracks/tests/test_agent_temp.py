import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from test_lead_run import RESOLVED, make


APP = Path(__file__).resolve().parents[1]
NAME = "i7-codex-builder"


class AgentTempTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws = Path(tmp.name).resolve()
        self.box = self.ws / ".box"
        self.temp = self.box / "tmp" / "7" / NAME
        self.temp.mkdir(parents=True)
        self.tree = self.ws / "worktree/7/demo"
        self.tree.mkdir(parents=True)
        subprocess.run(["git", "init", "-q"], cwd=self.tree, check=True)
        self.probe = self.tree / "probe_tmp.py"
        self.probe.write_bytes(b"probe")
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("HERDR_TRACKS_")}
        self.agent = dict(self.env, HERDR_TRACKS_AGENT="1", HERDR_TRACKS_ISSUE="7",
                          HERDR_TRACKS_AGENT_NAME=NAME, HERDR_TRACKS_WS=str(self.ws))

    def check_hook(self, command, expected, user=False):
        data = dict(tool_name="Bash", cwd=str(self.tree), tool_input=dict(command=command))
        result = subprocess.run(
            [sys.executable, "-I", APP / "hooks/gh_explicit_account.py"],
            input=json.dumps(data), cwd=self.tree, env=self.env if user else self.agent,
            text=True, capture_output=True)
        if expected == "deny" and result.returncode == 2:
            return result.stderr
        self.assertEqual(result.returncode, 0, result.stderr)
        output = json.loads(result.stdout or "{}").get("hookSpecificOutput", {})
        self.assertEqual(output.get("permissionDecision"), expected)
        return output["permissionDecisionReason"]

    def test_worktree_removal_guidance(self):
        command = "rm probe_tmp.py"
        self.check_hook(command, "ask", user=True)
        reason = self.check_hook(command, "deny")
        self.assertIn(str(self.temp), reason)
        self.assertIn("move_temp.py", reason)
        self.assertIn("probe_tmp.py", reason)
        subprocess.run(["git", "add", self.probe.name], cwd=self.tree, check=True)
        self.check_hook(command, "deny")

    def test_agent_temp_boundary(self):
        repo = self.temp / "scratch"
        subprocess.run(["git", "init", "-q", repo], check=True)
        other = self.temp.with_name("i7-claude-tester")
        other.mkdir()
        (other / "data").touch()
        link = self.temp / "escape"
        link.symlink_to(other, target_is_directory=True)
        for command, decision in [
            (f"rm -rf {repo}", "allow"),
            (f"rm {link}/data", "deny"),
            (f"rm -rf {other}", "deny"),
            (f"rm -rf {repo} {self.probe}", "deny"),
        ]:
            with self.subTest(command=command):
                self.check_hook(command, decision)

    def test_agent_never_asked(self):
        peer = self.temp.with_name("i7-claude-tester")
        subprocess.run(["git", "init", "-q", peer / "scratch"], check=True)
        link = self.temp / "tree"
        link.symlink_to(self.tree, target_is_directory=True)
        for command in (f"rm -rf {peer}/scratch", f"rm -rf {peer}", f"rm {link}/probe_tmp.py"):
            with self.subTest(command=command):
                self.check_hook(command, "deny")
        del self.agent["HERDR_TRACKS_AGENT_NAME"], self.agent["HERDR_TRACKS_WS"]
        with self.subTest("沒有名稱與工作區變數"):
            self.check_hook("rm probe_tmp.py", "deny")

    def test_other_temp_directories_denied(self):
        later = self.temp.with_name(NAME + "-r2")
        foreign = self.box / "tmp/70" / NAME
        for directory in (later, foreign):
            directory.mkdir(parents=True)
            (directory / "data").touch()
        link = self.temp / "escape"
        link.symlink_to(later, target_is_directory=True)
        for command in (f"rm -rf {later}", f"rm {self.temp}/../{later.name}/data", f"rm -rf {link}/",
                        f"rm -rf {foreign}", f"rm -rf {self.temp.parent}"):
            with self.subTest(command=command):
                self.check_hook(command, "deny")

    def test_move_untracked_only(self):
        cli = APP / "use/move_temp.py"
        target = self.temp / self.probe.name

        def move(path):
            return subprocess.run([sys.executable, "-I", cli, path.name], cwd=self.tree,
                                  env=self.agent, capture_output=True, text=True)

        result = move(self.probe)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.probe.exists())
        self.assertEqual(target.read_bytes(), b"probe")
        self.probe.write_bytes(b"new")
        self.assertNotEqual(move(self.probe).returncode, 0)
        self.assertEqual(target.read_bytes(), b"probe")
        self.assertEqual(self.probe.read_bytes(), b"new")
        tracked = self.tree / "tracked"
        tracked.write_bytes(b"keep")
        subprocess.run(["git", "add", tracked.name], cwd=self.tree, check=True)
        self.assertNotEqual(move(tracked).returncode, 0)
        self.assertEqual(tracked.read_bytes(), b"keep")
        self.assertFalse((self.temp / tracked.name).exists())

    def test_move_stays_within_worktree(self):
        def move(path):
            return subprocess.run([sys.executable, "-I", APP / "use/move_temp.py", path], cwd=self.tree,
                                  env=self.agent, capture_output=True, text=True)

        self.temp.rmdir()
        result = move("probe_tmp.py")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.temp / "probe_tmp.py").read_bytes(), b"probe")
        peer = self.temp.with_name("i7-claude-tester")
        peer.mkdir()
        (peer / "data").write_bytes(b"peer")
        (self.tree / "outside").symlink_to(peer, target_is_directory=True)
        package = self.tree / "package"
        package.mkdir()
        (package / "tracked").write_bytes(b"keep")
        subprocess.run(["git", "add", "package/tracked"], cwd=self.tree, check=True)
        (package / "note").touch()
        for path in (str(peer / "data"), "outside/data", "package"):
            with self.subTest(path=path):
                self.assertNotEqual(move(path).returncode, 0)
        self.assertEqual((peer / "data").read_bytes(), b"peer")
        self.assertEqual((package / "tracked").read_bytes(), b"keep")
        self.assertEqual([p.name for p in self.temp.iterdir()], ["probe_tmp.py"])

    def runner(self):
        runner, _, _ = make(str(self.ws), ws=str(self.ws), box=str(self.box))
        return runner

    def test_task_names_private_directory(self):
        runner = self.runner()
        for name, task in [(NAME, runner.build_task()),
                           ("i7-claude-review-spec", runner.review_task("spec", 12))]:
            with self.subTest(name=name):
                self.assertTrue(str(self.temp.with_name(name)) in task, "任務缺少自己的暫存目錄")
                self.assertIn("暫存檔", task)
                self.assertIn("拋棄式", task)

    def test_every_role_task_names_private_directory(self):
        resolved = dict(RESOLVED, accounts=dict(RESOLVED["accounts"], final_reviewer="fin", acceptance="acc",
                                                test_writer="tw"),
                        chain={"final_review": "claude", "acceptance": "codex", "test_writers": ["codex", "claude"]})
        runner, _, _ = make(str(self.ws), ws=str(self.ws), box=str(self.box), resolved=resolved)
        runner.ctx.update(pr=12, round=2, head="a" * 40)
        first, second = runner.writer_steps()
        for name, task in [("i7-codex-test-writer", runner.writer_task(first, None)),
                           ("i7-claude-test-writer-r2", runner.writer_task(second, first["name"])),
                           ("i7-claude-review-standards-r2", runner.review_task("standards", 12)),
                           ("i7-codex-tester-r2", runner.review_task("tester", 12)),
                           ("i7-claude-review-final-r2", runner.final_task(2, [], {}))]:
            with self.subTest(name=name):
                self.assertTrue(str(self.temp.with_name(name)) in task, "任務缺少自己的暫存目錄")
                self.assertIn("暫存檔", task)
                self.assertIn("拋棄式", task)

    def test_team_cleanup_preserves_other_issues(self):
        runner = self.runner()
        runner.ctx["pr"] = 12
        other = self.box / "tmp/70" / NAME
        other.mkdir(parents=True)
        (other / "keep").write_bytes(b"keep")
        (self.temp / "link").symlink_to(other, target_is_directory=True)
        peer = self.temp.with_name("i7-claude-tester")
        peer.mkdir()
        (peer / "probe").touch()
        subprocess.run(["git", "init", "-q", self.temp / "scratch"], check=True)
        runner.close_agents(7)
        runner.cleanup(7)
        self.assertEqual((other / "keep").read_bytes(), b"keep")
        self.assertFalse(self.temp.exists(), "關閉後仍留下 builder 暫存目錄")
        self.assertFalse(peer.exists(), "關閉後仍留下 tester 暫存目錄")
