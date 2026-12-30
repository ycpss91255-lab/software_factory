import json
from pathlib import Path
import unittest
from unittest import mock

import _paths
import test_approve_in_process as prompts
from test_agy_prompt import PROMPT, REASON
import lead
import lead_run
from test_lead_resilience import FakeIO, URL
from test_approve_in_process import ApprovalCase
from test_major_ack import Delivery, record


class EvidenceTest(unittest.TestCase):
    def report(self, reason, targets):
        io = FakeIO()
        io.box = Path(_paths.tmpdir()) / ".box"
        question = lead_run.format_major_launch_failure(reason, [record(t) for t in targets])
        lead._escalate(7, io, {"kind": "coordinator_decision", "question": question}, url=URL)
        self.assertEqual(len(io.comments), 1)
        return io.comments[0], io.box

    def test_command_words_preserve_both_records(self):
        targets = ["ls build", "grep 可能 notes.md"]
        body, _ = self.report("claude 啟動失敗", targets)
        for target in targets:
            self.assertIn(target, body)

    def test_compact_report_locates_omitted_records(self):
        reason = "可能是設定錯誤"
        targets = ["ls build", "ls dist"]
        body, box = self.report(reason, targets)
        self.assertNotIn(reason, body)
        self.assertNotIn(str(box), body)
        self.assertIn(".box/escalation-7.jsonl", body)
        self.assertRegex(body, r"(?:2|兩|二)\s*筆")
        saved = (box / "escalation-7.jsonl").read_text(encoding="utf-8")
        for target in targets:
            self.assertIn(target, saved)

    def test_courtesy_words_in_commands_preserve_both_records(self):
        targets = ["ls build", "grep 謝謝 notes.md"]
        body, _ = self.report("結束碼 127", targets)
        for target in targets:
            self.assertIn(target, body)

    def test_private_command_is_hidden_and_located(self):
        address, token = "10" + ".0.0.7", "gh" + "p_" + "B" * 36
        targets = ["ls build", f"curl {address} {token}"]
        body, box = self.report("結束碼 127", targets)
        for secret in (address, token, str(box)):
            self.assertNotIn(secret, body)
        self.assertIn(".box/escalation-7.jsonl", body)
        omitted = sum(target not in body for target in targets)
        self.assertRegex(body, {1: r"(?:1|一)\s*筆", 2: r"(?:2|兩|二)\s*筆"}[omitted])
        saved = (box / "escalation-7.jsonl").read_text(encoding="utf-8")
        self.assertIn(address, saved)
        self.assertNotIn(token, saved)


class RepeatedScreens(prompts.Screens):
    def drive(self, argv):
        rc, out = super().drive(argv)
        if rc != 3:
            return rc, out
        data = json.loads(out)
        screen = data["screen"].replace("Environment: local", f"Environment: local-{self.polls}")
        name = argv[argv.index("--name") + 1]
        next(a for a in self.agents if a["name"] == name)["screen"] = screen
        return rc, json.dumps(dict(data, screen=screen))


class DeliveryEvidenceTest(ApprovalCase):
    def test_repeated_private_command_at_limit_is_located(self):
        address = "10" + ".0.0.7"
        command = f"git log --grep={address}"
        tmp = self.scenario({})
        self.screen = RepeatedScreens({"builder": [command] * 10})
        rc, result = self.cli(tmp)
        self.assertEqual((rc, result["status"]), (2, "blocked"), result)
        self.assertEqual(self.screen.keys, [("i7-codex-builder", "y")] * 3)
        saved = Path(tmp, "box", "escalation-7.jsonl").read_text(encoding="utf-8")
        self.assertIn(command, saved)
        body = "".join(self.screen.comments)
        self.assertNotIn(address, body)
        self.assertIn("box/escalation-7.jsonl", body)
        self.assertRegex(body, r"(?:1|一)\s*筆")

    def test_agy_reason_words_keep_the_major_command(self):
        command = "sudo ls"
        tmp = self.scenario({"builder": [command]})
        config = prompts.BASE_CFG.replace('coding="codex"', 'coding="agy"')
        screen = PROMPT.replace(REASON, "可能需要權限").replace("{command}", "{cmd}")
        with mock.patch.multiple(prompts, BASE_CFG=config, RUN_SCREEN=screen):
            rc, result = self.cli(tmp)
        self.assertEqual((rc, result["status"]), (2, "blocked"), result)
        self.assertIn(command, "".join(self.screen.comments))

    def test_worker_screen_words_keep_the_stuck_command(self):
        command = "git log --grep=可能"
        tmp = self.scenario({"builder": [command] * 400})
        rc, result = self.cli(tmp)
        self.assertEqual((rc, result["status"]), (2, "blocked"), result)
        self.assertIn(command, "".join(self.screen.comments))

    def test_stuck_private_prompt_locates_one_omitted_command(self):
        address = "10" + ".0.0.7"
        command = f"git log --grep={address}"
        tmp = self.scenario({"builder": [command] * 400})
        rc, result = self.cli(tmp)
        self.assertEqual((rc, result["status"]), (2, "blocked"), result)
        saved = Path(tmp, "box", "escalation-7.jsonl").read_text(encoding="utf-8")
        self.assertIn(command, saved)
        body = "".join(self.screen.comments)
        self.assertNotIn(address, body)
        self.assertNotIn(tmp, body)
        self.assertIn("box/escalation-7.jsonl", body)
        self.assertRegex(body, r"(?:1|一)\s*筆")

    def test_two_stuck_private_reviewers_count_both_omitted_commands(self):
        address = "10" + ".0.0.7"
        commands = [f"git log --grep={address}", f"git diff {address}"]
        tmp = self.scenario({"review-spec": [commands[0]] * 400, "review-standards": [commands[1]] * 400})
        rc, result = self.cli(tmp)
        self.assertEqual((rc, result["status"]), (2, "blocked"), result)
        saved = Path(tmp, "box", "escalation-7.jsonl").read_text(encoding="utf-8")
        for command in commands:
            self.assertIn(command, saved)
        body = "".join(self.screen.comments)
        self.assertNotIn(address, body)
        self.assertIn("box/escalation-7.jsonl", body)
        self.assertRegex(body, r"(?:2|兩|二)\s*筆")

    def test_located_batch_is_delivered_once(self):
        tmp = self.scenario({})
        self.screen = Delivery(self.audit, 127)
        self.screen.entries.append(record("curl " + "10" + ".0.0.7"))
        _, result = self.cli(tmp)
        body = "".join(self.screen.comments)
        self.assertIn("escalation-7.jsonl", body)
        self.assertNotIn(tmp, body)
        self.assertTrue(Path(tmp, "box", "escalation-7.jsonl").is_file())
        self.assertEqual(result.get("escalations", []), [])
        self.completed(tmp)
        self.assertEqual(len(self.screen.launches), 1)

    def test_notification_alone_keeps_batch_pending(self):
        tmp = self.scenario({})
        self.screen = Delivery(self.audit, 127)
        private = "curl " + "10" + ".0.0.7"
        self.screen.entries.append(record(private))
        Path(tmp, "box", "escalation-7.jsonl").mkdir(parents=True)
        _, result = self.cli(tmp)
        self.assertNotIn(private, "".join(self.screen.comments))
        self.assertCountEqual([r["target"] for r in result.get("escalations", [])],
                              ["sudo ls", "sudo id", private])
