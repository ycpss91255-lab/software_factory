import io
import json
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


def setUpModule():
    from init_helpers import fake_gh_login
    fake_gh_login()


class Screens(tlr.FakeHerdr):
    def __init__(self, prompts, changed=None):
        super().__init__()
        self.prompts = prompts
        self.changed = changed
        self.keys = []
        self.polls = 0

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
        result = tlr.GOOD_BUILD if role == "builder" else tlr.finding(role.removeprefix("review-"))
        return 0, json.dumps(tlr.ok(result)[1])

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
        resolved = dict(tlr.RESOLVED, roles=dict(tlr.RESOLVED["roles"], review="codex"))
        return tlr.make(tmp, drive=self.screen.drive, herdr_run=self.screen, resolved=resolved)[0]

    def cli(self, runner):
        cfg = Path(runner.cwd, "c.toml")
        cfg.write_text(BASE_CFG % '[workspace]\ndefault_branch="agent"\n')
        tlr.complete_marker(runner.ws)

        def run_review(issue, lead_io, *args, **kwargs):
            return dict(lead_io.verify(issue), status="done")

        out = io.StringIO()
        with mock.patch.object(lead_run, "src_trust_block", return_value=None), \
                mock.patch.object(lead_run, "Runner", return_value=runner), \
                mock.patch.object(lead_run.lead, "run_issue_safe", run_review), redirect_stdout(out):
            rc = lead_run.main(["--config", str(cfg), "--issue", "7", "--slug", "demo",
                                "--ws", runner.ws, "--cwd", runner.cwd],
                               run=lambda *a, **k: (0, "agent", ""))
        return rc, json.loads(out.getvalue())

    def completed(self, runner):
        rc, result = self.cli(runner)
        self.assertEqual(rc, 0, result)
        self.assertEqual(result["status"], "done")
        self.assertEqual(result["review"], "pass")

    def blocked(self, runner):
        rc, result = self.cli(runner)
        self.assertEqual(rc, 4, result)
        self.assertEqual(result["status"], "waiting")
        self.assertEqual(result["reason"], "blocked")
        return result["detail"]


class ApprovalTest(ApprovalCase):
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
                runner = self.scenario({"builder": ["git status", cmd]}, changed)
                self.blocked(runner)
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
        runner = self.scenario({"review-spec": ["git push origin HEAD"] * 5, "review-standards": ["git status"]})
        detail = self.blocked(runner)
        self.assertIn("git push origin HEAD", detail)
        self.assertEqual([k for k in self.screen.keys if k[1] != "esc"], [("i7-codex-review-standards", "y")])

    def test_prompt_needing_escalation_after_an_allowed_one_gets_no_key(self):
        runner = self.scenario({"builder": ["git status"] + ["sudo ls"] * 5})
        detail = self.blocked(runner)
        self.assertEqual(self.screen.keys, [("i7-codex-builder", "y")])
        self.assertIn("sudo ls", detail)

    def test_command_denied_only_by_the_custom_policy_is_not_approved(self):
        tmp = _paths.tmpdir()
        policy_file = str(Path(tmp, "custom.toml"))
        write_custom_policy(policy_file)
        self.screen = Screens({"builder": ["git diff"] + ["git status"] * 5})
        runner = tlr.make(tmp, drive=self.screen.drive, herdr_run=self.screen, policy_file=policy_file)[0]
        detail = self.blocked(runner)
        self.assertIn("$ git status", detail)
        self.assertEqual([k for k in self.screen.keys if k[1] != "esc"], [("i7-codex-builder", "y")])

    def test_claude_reviewer_is_approved_once_with_its_own_key_and_logged_as_reviewer(self):
        tmp = _paths.tmpdir()
        path = str(Path(tmp, "p_ws", "src", "README.md"))
        self.screen = ClaudeScreens({"review-spec": [path]})
        runner = tlr.make(tmp, drive=self.screen.drive, herdr_run=self.screen)[0]
        self.completed(runner)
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
        resolved = dict(tlr.RESOLVED, roles=dict(tlr.RESOLVED["roles"], review="codex"))
        return tlr.make(tmp, drive=self.screen.drive, herdr_run=self.screen, resolved=resolved)[0]

    def test_reviewer_prompt_stuck_after_approval_while_polling_gets_one_key(self):
        detail = self.blocked(self.late({"review-spec": ["git status"] * 10}))
        self.assertIn("$ git status", detail)
        self.assertEqual(self.screen.keys, [("i7-codex-review-spec", "y")])
