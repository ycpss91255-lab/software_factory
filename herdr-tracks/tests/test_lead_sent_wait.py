import json
import unittest

import _paths
import herdr_drive
from test_no_prompt_suggestion import box_screen
from test_state_before_submit import STALLED


class LeadSentTest(unittest.TestCase):
    def test_sent_lead_task_waits_for_working_without_keys(self):
        for states in (["working"], ["idle", "working"]):
            with self.subTest(states=states):
                pending = iter(states)
                prompts = []
                keys = []

                def call(argv):
                    if argv[1] == "prompt":
                        prompts.append(argv[3])
                        return 1, STALLED
                    if argv[1] == "send-keys":
                        keys.extend(argv[3:])
                        return 0, ""
                    status = next(pending, "working")
                    return 0, json.dumps({"result": {"agent": {"agent_status": status}}})

                sent = herdr_drive.prompt_agent(call, box_screen, "i7-claude-lead", "執行 issue #7",
                                                sleep=lambda s: None)
                self.assertEqual(prompts, ["執行 issue #7"])
                self.assertEqual(keys, [])
                self.assertNotIn("waiting", sent)
                self.assertEqual(sent["result"][0], 0, sent)
