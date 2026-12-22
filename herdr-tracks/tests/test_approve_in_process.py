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
from test_approvals import CLAUDE_READ_SCREEN
from test_approve_policy import write_custom_policy
from test_session_message import BASE_CFG
from test_tester_approvals import RUN_SCREEN


class Screens(tlr.FakeHerdr):
    def __init__(self, prompts, changed=None):
        super().__init__()
        self.prompts = prompts
        self.changed = changed
        self.keys = []
        self.comments = []
        self.polls = 0
        self.final_head = "a" * 40
        self.built = self.reviewed = False

    def drive(self, argv):
        self.polls += 1
        if self.polls > 20:
            raise AssertionError("提示未消失仍無限輪詢")
        name = argv[argv.index("--name") + 1]
        role = name.split("-", 2)[2]
        if self.prompts.get(role):
            if not any(a["name"] == name for a in self.agents):
                self.add_agent(name, self.add_tab(name)[1])
            screen = RUN_SCREEN.format(cmd=self.prompts[role].pop(0))
            agent = next(a for a in self.agents if a["name"] == name)
            agent["screen"] = self.changed if self.changed and not self.prompts[role] else screen
            return 3, json.dumps(dict(status="blocked", reason="approval_prompt", screen=screen))
        if role == "builder":
            self.built = True
            result = tlr.GOOD_BUILD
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
            return json.dumps(dict(body=tlr.GOOD_ISSUE, labels=[], comments=[], state="CLOSED" if self.reviewed else "OPEN"))
        if cmd == ["issue", "comment"]:
            return "https://github.com/o/r/issues/7#issuecomment-123"
        if cmd in (["issue", "edit"], ["pr", "diff"]):
            return ""
        if "--slurp" in args:
            return json.dumps([[dict(context="full-suite", state="success", creator=dict(login="fin"),
                                     description="test --all (exit 0) tests=8")]])
        head = "a" * 40
        pr = dict(tlr.SNAP, number=12, headRefOid=head, headRefName="feat/7-demo",
                  baseRefName="agent", state="OPEN")
        if cmd == ["pr", "list"]:
            return json.dumps([pr] if self.built else [])
        if cmd == ["pr", "view"]:
            if self.reviewed:
                block = dict(phase="review", role="reviewer", issue=7, pr=12, head_sha=self.final_head,
                             status="ok", decisions=[], blockers=[], next="合併", task_hash="abcdef0123456789")
                pr["comments"] = [dict(author=dict(login="fin"), body="```json\n" + json.dumps(block) + "\n```")]
                pr["state"] = "MERGED"
            return json.dumps(pr)
        raise AssertionError(args)

    def run(self, argv, **kw):
        rc = 0
        if argv[0] == "gh":
            if argv[1:3] == ["issue", "comment"]:
                self.comments.append(kw["input"])
            out = self.gh(argv[1:], kw.get("env"))
        elif argv[0] == "herdr":
            rc, out = self(argv[1:])
        elif argv[:2] == ["claude", "-p"]:
            out = ""
        elif "--task-file" in argv:
            rc, out = self.drive(argv)
        elif any(str(arg).endswith(("/worktree-add.sh", "/cleanup.py")) for arg in argv):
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
    def scenario(self, prompts, changed=None):
        self.screen = Screens(prompts, changed)
        tmp = _paths.tmpdir()
        self.audit = Path(tmp, "box", "approvals-7.jsonl")
        return tmp

    def cli(self, tmp):
        cfg = Path(tmp, "c.toml")
        ws = str(Path(tmp, "p_ws"))
        home = str(Path(tmp, "home"))
        review = "claude" if isinstance(self.screen, ClaudeScreens) else "codex"
        config = BASE_CFG % f'code_review="{review}"\n[workspace]\ndefault_branch="agent"\n'
        if Path(tmp, "custom.toml").exists():
            config += f'[policy]\nfile="{tmp}/custom.toml"\n'
        cfg.write_text(config)
        tlr.complete_marker(ws, home=home)
        out = io.StringIO()
        with mock.patch("subprocess.run", self.screen.run), mock.patch("time.sleep"), redirect_stdout(out):
            rc = lead_run.main(["--config", str(cfg), "--issue", "7", "--slug", "demo",
                                "--ws", ws, "--cwd", tmp, "--box", str(Path(tmp, "box")), "--no-behavior"],
                               home=home)
        return rc, json.loads(out.getvalue().splitlines()[0])

    def completed(self, tmp):
        rc, result = self.cli(tmp)
        self.assertEqual(rc, 0, result)
        self.assertEqual(result["status"], "done")
        self.assertTrue(self.screen.reviewed)

    def blocked(self, tmp):
        rc, result = self.cli(tmp)
        if rc in (2, 3):
            self.assertIn(result["status"], ("blocked", "needs-decision"))
            return json.dumps(result, ensure_ascii=False) + "\n".join(self.screen.comments)
        if rc == 0 and any(key == "esc" for _, key in self.screen.keys):
            self.assertEqual(result["status"], "done")
            self.assertTrue(self.screen.reviewed)
            return json.dumps(result, ensure_ascii=False) + "\n".join(self.screen.comments)
        self.assertEqual(rc, 4, result)
        self.assertEqual(result["status"], "waiting")
        self.assertEqual(result["reason"], "blocked")
        return result["detail"]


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

    def test_stop_after_allowed_prompt_if_next_is_denied_changed_or_stuck(self):
        for cmd, changed in (("git push origin HEAD", None),
                             ("git diff", RUN_SCREEN.format(cmd="git log")),
                             ("git status", None)):
            with self.subTest(cmd=cmd):
                prompts = [cmd] * 10 if cmd == "git status" else ["git status", cmd]
                tmp = self.scenario({"builder": prompts}, changed)
                detail = self.blocked(tmp)
                if cmd == "git status":
                    self.assertIn("$ git status", detail)
                expected = [("i7-codex-builder", "y")]
                if cmd.startswith("git push"):
                    self.assertIn(self.screen.keys, [expected, expected + [("i7-codex-builder", "esc")]])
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
        tmp = self.scenario({"review-spec": ["git push origin HEAD"] * 5, "review-standards": ["git status"]})
        detail = self.blocked(tmp)
        self.assertIn("git push origin HEAD", detail)
        self.assertEqual([k for k in self.screen.keys if k[1] != "esc"], [("i7-codex-review-standards", "y")])

    def test_prompt_needing_escalation_after_an_allowed_one_gets_no_key(self):
        tmp = self.scenario({"builder": ["git status"] + ["sudo ls"] * 5})
        detail = self.blocked(tmp)
        self.assertEqual(self.screen.keys, [("i7-codex-builder", "y")])
        self.assertIn("sudo ls", detail)

    def test_command_denied_only_by_the_custom_policy_is_not_approved(self):
        tmp = _paths.tmpdir()
        policy_file = str(Path(tmp, "custom.toml"))
        write_custom_policy(policy_file)
        self.screen = Screens({"builder": ["git diff"] + ["git status"] * 5})
        detail = self.blocked(tmp)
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
        detail = self.blocked(self.late({"review-spec": ["git status"] * 10}))
        self.assertIn("$ git status", detail)
        self.assertEqual(self.screen.keys, [("i7-codex-review-spec", "y")])

    def test_allowed_reviewer_is_approved_when_another_is_denied_while_polling(self):
        detail = self.blocked(self.late({"review-spec": ["git push origin HEAD"] * 5, "review-standards": ["git status"]}))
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
        self.screen = SwitchingScreens({"builder": ["git status"]})
        self.assertIn("$ git status", self.blocked(tmp))
        self.assertEqual(self.screen.keys, [])
        self.assertFalse(self.audit.exists())
