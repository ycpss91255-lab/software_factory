import io
import json
import subprocess
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import _paths
import lead_run
import test_lead_run as tlr
from init_helpers import dispatched
from _snapshot_gh import snapshot_reply
from test_approvals import CLAUDE_READ_SCREEN
from test_approve_policy import write_custom_policy
from test_resources import probe_out
from test_session_message import BASE_CFG
from test_tester_approvals import RUN_SCREEN

REAL_RUN = subprocess.run


class Screens(tlr.FakeHerdr):
    def __init__(self, prompts, changed=None):
        super().__init__()
        self.prompts = prompts
        self.changed = changed
        self.keys = []
        self.comments = []
        self.issue_labels = set()
        self.polls = 0
        self.final_head = "a" * 40
        self.built = self.reviewed = False

    def drive(self, argv):
        self.polls += 1
        if self.polls > 500:
            raise AssertionError("提示未消失仍無限輪詢")
        name = argv[argv.index("--name") + 1]
        role = name.split("-", 2)[2]
        if self.prompts.get(role):
            if not any(a["name"] == name for a in self.agents):
                self.add_agent(name, self.add_tab(name)[1])
            screen = RUN_SCREEN.format(cmd=self.prompts[role].pop(0))
            agent = next(a for a in self.agents if a["name"] == name)
            agent["screen"] = self.changed if self.changed and self.polls > 1 else screen
            return 3, json.dumps(dict(status="blocked", reason="approval_prompt", screen=screen))
        if role == "builder":
            self.built = True
            result = dict(tlr.GOOD_BUILD, pr=f"https://github.com/{self.repo}/pull/12")
        elif role == "review-final":
            self.reviewed = True
            result = dict(verdict="pass", summary="通過", fixes=[])
        else:
            result = tlr.finding(role.removeprefix("review-"))
        return 0, json.dumps(tlr.ok(result)[1])

    def gh(self, args, env):
        cmd = args[:2]
        if cmd == ["auth", "token"]:
            return args[-1]
        if cmd == ["api", "user"]:
            return env["GH_TOKEN"]
        if cmd == ["issue", "view"]:
            labels = [dict(name=name) for name in sorted(self.issue_labels)]
            return json.dumps(dict(body=tlr.GOOD_ISSUE, labels=labels, comments=[], state="CLOSED" if self.reviewed else "OPEN"))
        if cmd == ["issue", "edit"]:
            if "--add-label" in args:
                self.issue_labels.add(args[args.index("--add-label") + 1])
            if "--remove-label" in args:
                self.issue_labels.discard(args[args.index("--remove-label") + 1])
            return ""
        if cmd == ["issue", "comment"]:
            return f"https://github.com/{self.repo}/issues/7#issuecomment-123"
        if cmd == ["pr", "diff"]:
            return ""
        if args[0] == "api" and any("/compare/" in arg for arg in args):
            return json.dumps(dict(behind_by=0))
        if "--slurp" in args:
            return json.dumps([[dict(context="full-suite", state="success", creator=dict(login="fin"),
                                     description="test --all (exit 0) tests=8")]])
        head = "a" * 40
        pr = dict(tlr.SNAP, number=12, headRefOid=head, headRefName="feat/7-demo",
                  baseRefName="agent", state="OPEN")
        if cmd == ["pr", "list"]:
            return json.dumps([pr] if self.built else [])
        if cmd == ["api", f"repos/{self.repo}/commits/" + head]:
            return json.dumps(dict(commit=dict(message="docs(x): 文件（#7）"), files=[]))
        if cmd in (["pr", "view"], ["api", "graphql"]):
            if self.reviewed:
                block = dict(phase="review", role="reviewer", issue=7, pr=12, head_sha=self.final_head,
                             status="ok", decisions=[], blockers=[], next="合併", task_hash="abcdef0123456789")
                pr["comments"] = [dict(author=dict(login="fin"), body="```json\n" + json.dumps(block) + "\n```")]
                pr["state"] = "MERGED"
            if cmd == ["api", "graphql"]:
                return snapshot_reply(args, dict(pr, commits=[dict(oid=head)]))
            return json.dumps(pr)
        raise AssertionError(args)

    def run(self, argv, **kw):
        import launch_env
        return launch_env.commands(self.external, "agent", self.repo)(argv, **kw)

    def external(self, argv, **kw):
        rc = 0
        if argv[0] == "gh":
            if argv[1:3] == ["issue", "comment"]:
                self.comments.append(kw["input"])
            out = self.gh(argv[1:], kw.get("env"))
        elif argv[0] == "herdr":
            rc, out = self(argv[1:])
        elif argv == ["sh", "-s"]:
            out = probe_out()
        elif argv[:2] == ["claude", "-p"]:
            out = ""
        elif "--task-file" in argv:
            rc, out = self.drive(argv)
        elif argv[0] == "git" and argv[-2:] == ["rev-parse", "HEAD"]:
            out = "a" * 40
        elif argv[0] == "git" or any(str(arg).endswith(("/worktree-add.sh", "/cleanup.py", "/accept.py",
                                                        "/full_suite.py")) for arg in argv):
            out = ""
        else:
            raise AssertionError(argv[:3])
        return subprocess.CompletedProcess(argv, rc, out, "")

    def __call__(self, argv):
        if argv[:2] in (["pane", "read"], ["pane", "send-keys"]):
            agent = next(a for a in self.agents if a["pane_id"] == argv[2])
            if argv[1] == "read":
                return 0, json.dumps({"result": {"text": agent["screen"]}})
            self.keys.append((agent["name"], argv[3]))
            return 0, '{"result": {}}'
        return super().__call__(argv)


class ApprovalCase(unittest.TestCase):
    repo = None
    provide_weekly = True

    def scenario(self, prompts, changed=None):
        self.screen = Screens(prompts, changed)
        tmp = _paths.tmpdir()
        self.audit = Path(tmp, "box", "approvals-7.jsonl")
        return tmp

    def cli(self, tmp, flags=("--no-behavior",), *, wait_for_quota=False):
        cfg = Path(tmp, "c.toml")
        ws = str(Path(tmp, "p_ws"))
        home = str(Path(tmp, "home"))
        review = "claude" if isinstance(self.screen, ClaudeScreens) else "codex"
        config = BASE_CFG % f'code_review="{review}"\n[workspace]\ndefault_branch="agent"\n'
        if Path(tmp, "custom.toml").exists():
            config += f'[policy]\nfile="{tmp}/custom.toml"\n'
        self.screen.repo = self.repo or f"o/r-{Path(tmp).name}"
        cfg.write_text(config.replace('repo="o/r"', f'repo="{self.screen.repo}"'))
        tlr.complete_marker(ws, home=home)
        snapshot = Path(ws, ".herdr-tracks", "weekly-quota.json")
        if self.provide_weekly and not snapshot.exists():
            stats = {kind: dict(remaining=None, logged_in=True, approval=True)
                     for kind in ("codex", "claude", "agy")}
            snapshot.write_text(json.dumps(stats))
        out = io.StringIO()
        args = ["--config", str(cfg), "--issue", "7", "--slug", "demo",
                "--ws", ws, "--cwd", tmp, "--box", str(Path(tmp, "box")), *flags]
        dispatched(self, args, home=home)
        self.before_lead()
        import launch_env
        run = launch_env.commands(self.screen.run, "agent", self.screen.repo)
        with mock.patch("subprocess.run", run), mock.patch("time.sleep", side_effect=self.wait), redirect_stdout(out):
            rc = lead_run.main(args, home=home, wait_for_quota=wait_for_quota)
        return rc, json.loads(out.getvalue().splitlines()[0])

    def before_lead(self):
        pass

    def wait(self, seconds):
        self.screen.waited = getattr(self.screen, "waited", 0) + seconds

    def completed(self, tmp):
        rc, result = self.cli(tmp)
        self.assertEqual(rc, 0, result)
        self.assertEqual(result["status"], "done")
        self.assertTrue(self.screen.reviewed)

    def blocked(self, tmp, expected_rc, expected_status):
        rc, result = self.cli(tmp)
        self.assertEqual(rc, expected_rc, result)
        self.assertEqual(result["status"], expected_status)
        return json.dumps(result, ensure_ascii=False) + "\n".join(self.screen.comments)


class OtherTeamCase(ApprovalCase):
    def cli(self, tmp):
        with mock.patch("subprocess.run", REAL_RUN):
            return super().cli(tmp)


class ApprovalTest(ApprovalCase):
    def test_final_handoff_for_another_head_prevents_completion(self):
        tmp = self.scenario({"builder": ["git status", "git diff"]})
        self.screen.final_head = "b" * 40
        rc, result = self.cli(tmp)
        self.assertEqual(rc, 2, result)
        self.assertEqual(result["status"], "blocked")
        self.assertTrue(self.screen.reviewed)
        self.assertEqual(self.screen.keys, [("i7-codex-builder", "y")] * 2)

    def test_two_prompts_finish_and_log_in_one_run(self):
        commands = ["git status", "git diff"]
        self.completed(self.scenario({"builder": commands.copy()}))
        self.assertEqual(self.screen.keys, [("i7-codex-builder", "y")] * 2)
        entries = [json.loads(line) for line in self.audit.read_text().splitlines()]
        self.assertEqual([(e["action"], e["target"]) for e in entries],
                         [("approved", cmd) for cmd in commands])

    def test_after_allowed_prompt_only_persistent_stall_escalates(self):
        for cmd, changed in (("git push origin HEAD", None),
                             ("git diff", RUN_SCREEN.format(cmd="git log")),
                             ("git status", None)):
            with self.subTest(cmd=cmd):
                prompts = [cmd] * 400 if cmd == "git status" else ["git status"] + [cmd] * 400 if changed else ["git status", cmd]
                tmp = self.scenario({"builder": prompts}, changed)
                if changed:
                    self.blocked(tmp, 2, "blocked")
                elif cmd == "git status":
                    detail = self.blocked(tmp, 2, "blocked")
                    self.assertIn("$ git status", detail)
                else:
                    self.completed(tmp)
                expected = [("i7-codex-builder", "y")]
                if cmd.startswith("git push"):
                    self.assertEqual(self.screen.keys, expected + [("i7-codex-builder", "esc")])
                else:
                    self.assertEqual(self.screen.keys, expected)

    def test_both_reviewers_approved_in_one_round(self):
        self.completed(self.scenario({"review-spec": ["git status"], "review-standards": ["git diff"]}))
        self.assertCountEqual(self.screen.keys, [("i7-codex-review-spec", "y"),
                                                 ("i7-codex-review-standards", "y")])


class ClaudeScreens(Screens):
    def drive(self, argv):
        name = argv[argv.index("--name") + 1]
        pending = self.prompts.get(name.split("-", 2)[2])
        path = pending[0] if pending else None
        rc, out = super().drive(argv)
        if rc != 3:
            return rc, out
        screen = CLAUDE_READ_SCREEN.format(path=path)
        next(a for a in self.agents if a["name"] == name)["screen"] = screen
        return rc, json.dumps(dict(json.loads(out), screen=screen))


class BoundaryTest(ApprovalCase):
    def test_allowed_reviewer_is_approved_while_the_denied_one_stops_the_run(self):
        tmp = self.scenario({"review-spec": ["git push origin HEAD"] * 400, "review-standards": ["git status"]})
        detail = self.blocked(tmp, 2, "blocked")
        self.assertIn("git push origin HEAD", detail)
        self.assertEqual([k for k in self.screen.keys if k[1] != "esc"], [("i7-codex-review-standards", "y")])

    def test_prompt_needing_escalation_after_an_allowed_one_gets_no_key(self):
        tmp = self.scenario({"builder": ["git status"] + ["sudo ls"] * 5})
        detail = self.blocked(tmp, 2, "blocked")
        self.assertEqual(self.screen.keys, [("i7-codex-builder", "y")])
        self.assertIn("sudo ls", detail)

    def test_command_denied_only_by_the_custom_policy_is_not_approved(self):
        tmp = _paths.tmpdir()
        policy_file = str(Path(tmp, "custom.toml"))
        write_custom_policy(policy_file)
        self.screen = Screens({"builder": ["git diff"] + ["git status"] * 400})
        detail = self.blocked(tmp, 2, "blocked")
        self.assertIn("$ git status", detail)
        self.assertEqual([k for k in self.screen.keys if k[1] != "esc"], [("i7-codex-builder", "y")])

    def test_claude_reviewer_is_approved_once_with_its_own_key_and_logged_as_reviewer(self):
        tmp = _paths.tmpdir()
        path = str(Path(tmp, "p_ws", "src", "README.md"))
        self.screen = ClaudeScreens({"review-spec": [path]})
        self.completed(tmp)
        self.assertEqual(self.screen.keys, [("i7-claude-review-spec", "4")])
        entries = [json.loads(line) for line in Path(tmp, "box", "approvals-7.jsonl").read_text().splitlines()]
        self.assertEqual([(e["action"], e["role"], e["type"]) for e in entries],
                         [("approved", "reviewer", "read_outside")])


class LateScreens(Screens):
    def drive(self, argv):
        name = argv[argv.index("--name") + 1]
        waiting = self.prompts.get(name.split("-", 2)[2])
        if waiting and argv[argv.index("--poll-s") + 1] == "0" and not any(a["name"] == name for a in self.agents):
            self.add_agent(name, self.add_tab(name)[1])
            return 5, json.dumps(dict(status="running", agent_status="working"))
        return super().drive(argv)


class LatePromptTest(ApprovalCase):
    def late(self, prompts):
        self.screen = LateScreens(prompts)
        tmp = _paths.tmpdir()
        return tmp

    def test_reviewer_prompt_stuck_after_approval_while_polling_gets_one_key(self):
        detail = self.blocked(self.late({"review-spec": ["git status"] * 400}), 2, "blocked")
        self.assertIn("$ git status", detail)
        self.assertEqual(self.screen.keys, [("i7-codex-review-spec", "y")])

    def test_allowed_reviewer_is_approved_when_another_is_denied_while_polling(self):
        detail = self.blocked(self.late({"review-spec": ["git push origin HEAD"] * 400, "review-standards": ["git status"]}), 2, "blocked")
        self.assertIn("git push origin HEAD", detail)
        self.assertEqual([k for k in self.screen.keys if k[1] != "esc"], [("i7-codex-review-standards", "y")])


class SwitchingScreens(Screens):
    def __call__(self, argv):
        result = super().__call__(argv)
        if argv[:2] == ["pane", "read"]:
            next(a for a in self.agents if a["pane_id"] == argv[2])["screen"] = RUN_SCREEN.format(cmd="git log")
        return result


class SwitchingPromptTest(ApprovalCase):
    def test_prompt_replaced_after_the_first_read_gets_no_key_and_no_record(self):
        tmp = self.scenario({"builder": ["git status"]})
        self.screen = SwitchingScreens({"builder": ["git status"] * 400})
        self.assertIn("$ git status", self.blocked(tmp, 2, "blocked"))
        self.assertEqual(self.screen.keys, [])
        self.assertFalse(self.audit.exists())
