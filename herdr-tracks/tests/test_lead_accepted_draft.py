import json
import unittest

import _paths
import herdr_drive
from test_no_prompt_suggestion import box_screen

TASK = "你是 issue #7 的 lead，依設定檔執行該 issue 的 workflow。"


class AcceptedDraft:
    def __init__(self, before, after):
        self.before = iter(before)
        self.after = iter(after)
        self.status = None
        self.draft = ""
        self.keys = []
        self.prompts = []

    def read(self):
        return box_screen(self.draft)

    def call(self, argv):
        if argv[1] == "prompt":
            self.draft = argv[3]
            self.prompts.append(argv[3])
            return 0, ""
        if argv[1] == "send-keys":
            self.keys.extend(argv[3:])
            return 0, ""
        self.status = next(self.after if self.keys else self.before, self.status)
        if self.status == "working":
            self.draft = ""
        return 0, json.dumps({"result": {"agent": {"agent_status": self.status}}})

    def send(self):
        return herdr_drive.prompt_agent(self.call, self.read, "i7-claude-lead", TASK, sleep=lambda s: None)


class AcceptedDraftTest(unittest.TestCase):
    def test_accepted_prompt_with_draft_is_entered_once_until_working(self):
        for idle in ("idle", "done"):
            with self.subTest(idle=idle):
                lead = AcceptedDraft([idle], [idle, idle, "working"])
                sent = lead.send()
                self.assertEqual(lead.keys, ["enter"])
                self.assertEqual(lead.prompts, [TASK])
                self.assertEqual(lead.status, "working")
                self.assertNotIn("waiting", sent)

    def test_accepted_prompt_with_persistent_draft_is_not_reported_as_sent(self):
        lead = AcceptedDraft(["idle"], ["idle"])
        sent = lead.send()
        self.assertEqual(lead.keys, ["enter"])
        self.assertEqual(lead.prompts, [TASK])
        self.assertTrue(sent.get("waiting"), sent)

    def test_accepted_prompt_already_working_gets_no_enter(self):
        lead = AcceptedDraft(["working"], [])
        sent = lead.send()
        self.assertEqual(lead.status, "working")
        self.assertEqual(lead.keys, [])
        self.assertEqual(lead.prompts, [TASK])
        self.assertNotIn("waiting", sent)
