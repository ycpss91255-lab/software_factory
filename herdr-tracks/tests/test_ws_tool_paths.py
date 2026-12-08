import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
import _paths  # noqa: F401
sys.path.insert(0, HERE)
import guided  # noqa: E402
import init  # noqa: E402
import lead  # noqa: E402
import policy  # noqa: E402
import preflight  # noqa: E402
import test_lead_run as tlr  # noqa: E402
import use_check  # noqa: E402
import ws_harness  # noqa: E402

PY = re.compile(r"python3?(?:\s+-I)?\s+([^\s'\"`（）]+\.py)\b")
WS = "/w/demo_ws"
WT = "/w/demo_ws/.worktree/feat-1-x"
SHA = "a" * 40
CTX = {"worktree": WT, "box": "/w/demo_ws/.box", "ws": WS, "skill": "/s/skill", "config_dir": "/c"}
ROLES = ("admin", "coordinator", "lead", "builder", "tester", "test_writer", "reviewer", "researcher")
TAILS = (
    "use/session_message.py verify --config /c/config.toml --to main --message 'needs-info #7 https://github.com/o/r/issues/7#issuecomment-1'",
    "use/session_message.py send --config /c/config.toml --issue 7 --type needs-info --to main --text hi",
    f"use/commit_tdd.py --worktree {WT} --message-file /w/demo_ws/.box/m.txt",
    f"use/push_branch.py --config /c/config.toml --worktree {WT}",
    f"use/open_pr.py --config /c/config.toml --worktree {WT} --title-file /w/demo_ws/.box/t --body-file /w/demo_ws/.box/b",
    f"use/post_review.py --pr 5 --head {SHA} --body-file /w/demo_ws/.box/b",
    f"use/merge_base.py --worktree {WT}",
    f"tools/accept.py --replay --worktree {WT} --branch feat/1-x --base origin/agent --box /w/demo_ws/.box",
    f"tools/accept.py --replay --worktree {WT} --branch feat/1-x --base origin/agent --box /w/demo_ws/.box --head {SHA}",
    "tools/accept.py --pr 12",
    "gates/body_lint.py pr /w/demo_ws/.box/b",
    "gates/commit_lint.py --repo . --range origin/agent..HEAD",
    "gates/no_comment_lint.py --range origin/agent..HEAD --repo .",
    "gates/evil.py",
    "use/refactor_check.py --repo . origin/agent..HEAD",
    "use/lead_run.py --config /c/config.toml --issue 5 --slug x --ws /w/demo_ws --cwd /w/demo_ws",
    "use/approvals.py handle --issue 254",
    "use/team_layout.py ensure --tab i7 --role tester --box /w/demo_ws/.box",
    "shared/trust.py --path /w/demo_ws --kinds claude",
    "use/use_check.py --ws /w/demo_ws",
)


def install(ws):
    for rel, kind, want in ws_harness.entries(ws):
        path = os.path.join(ws, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if kind == "link":
            os.symlink(want, path)
        else:
            with open(path, "w", encoding="utf-8") as f:
                f.write(want)


def scripts(text):
    return PY.findall(text)


class PolicyParityTest(unittest.TestCase):
    def test_installed_app_paths_get_the_same_verdict_as_the_old_relative_paths(self):
        pol = policy.load()
        for tail in TAILS:
            for role in ROLES:
                old = policy.decide_command(pol, role, f"python3 -I herdr-tracks/{tail}", CTX)[0]
                for new in (f"python3 -I .herdr-tracks/app/{tail}", f"python3 -I {WS}/.herdr-tracks/app/{tail}"):
                    with self.subTest(role=role, cmd=new):
                        self.assertEqual(policy.decide_command(pol, role, new, CTX)[0], old)


class ScriptsExistFromWsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.ws = os.path.join(self.tmp, "demo_ws")
        os.makedirs(self.ws)
        install(self.ws)

    def assert_exist(self, text, cwd):
        found = scripts(text)
        self.assertTrue(found, text)
        for s in found:
            with self.subTest(script=s):
                self.assertTrue(os.path.isfile(os.path.join(cwd, s)), f"{s} 從 {cwd} 找不到")

    def test_lead_notify_text_points_to_the_installed_app_relative_to_ws(self):
        text = lead.notify_text(None)
        self.assert_exist(text, self.ws)
        self.assertNotIn("/home/", text)

    def test_init_and_guided_commands_exist(self):
        self.assert_exist(init.interactive_command(self.ws), self.ws)
        self.assert_exist(guided.answer_command(self.ws), self.ws)

    def test_use_check_hint_from_the_source(self):
        self.assert_exist(use_check.check(self.ws)["hint"], self.ws)

    def test_use_check_hint_from_the_installed_app(self):
        app = os.path.join(self.ws, ".herdr-tracks", "app", "use", "use_check.py")
        env = {k: v for k, v in os.environ.items() if not k.startswith(("HERDR_", "GH_", "GITHUB_"))}
        env["HOME"] = self.tmp
        p = subprocess.run([sys.executable, "-I", app, "--ws", self.ws], cwd=self.ws, env=env,
                           capture_output=True, text=True, timeout=60)
        hint = json.loads(p.stdout)["hint"]
        self.assert_exist(hint, self.ws)
        self.assertIn(os.path.join("init", "init.py"), hint)

    def test_installed_app_has_the_replay_tool(self):
        self.assertTrue(os.path.isfile(os.path.join(self.ws, ".herdr-tracks", "app", "tools", "accept.py")))

    def test_installed_replay_tool_starts_from_the_app(self):
        app = os.path.join(self.ws, ".herdr-tracks", "app", "tools", "accept.py")
        p = subprocess.run([sys.executable, "-I", app, "--help"], cwd=self.ws, capture_output=True, text=True, timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr[-300:])
        self.assertIn("--replay", p.stdout)

    def test_preflight_trust_hints_exist(self):
        rows = []

        def add(ok, name, detail, fix=""):
            rows.append(fix)
        preflight.check_trust_scope(add, self.ws, {"claude"}, self.tmp)
        self.assert_exist(" ".join(rows), self.ws)


class WorkerTaskScriptsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.r, _, _ = tlr.make(self.tmp)

    def test_every_script_in_worker_tasks_is_absolute_and_exists(self):
        texts = {"builder": self.r.build_task(), "spec": self.r.review_task("spec", 5),
                 "standards": self.r.review_task("standards", 5)}
        for name, text in texts.items():
            found = scripts(text)
            self.assertTrue(found, name)
            for s in found:
                with self.subTest(task=name, script=s):
                    self.assertTrue(os.path.isabs(s), s)
                    self.assertTrue(os.path.isfile(s), s)


if __name__ == "__main__":
    unittest.main()
