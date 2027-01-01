import json
import unittest

import _paths
import herdr_drive
from test_state_before_submit import STALLED


class LeadDraftTest(unittest.TestCase):
    def test_lead_retries_once_and_checks_start(self):
        for starts in (True, False):
            with self.subTest(starts=starts):
                draft = ""
                keys = []
                prompts = []
                observed = []
                name = "i7-claude-lead"
                task = "你是 issue #7 的 lead，依設定檔執行該 issue 的 workflow。"

                def read():
                    rule = "─" * 72
                    return f"{rule}\n❯ {draft}\n{rule}\nCtx 0%"

                def call(argv):
                    nonlocal draft
                    if argv[1] == "prompt":
                        prompts.append(argv[3])
                        draft = argv[3]
                        return 1, STALLED
                    if argv[1] == "send-keys":
                        keys.extend(argv[3:])
                        if starts and "enter" in keys:
                            draft = ""
                        return 0, ""
                    status = "working" if starts and keys else "idle"
                    observed.append(status)
                    return 0, json.dumps({"result": {"agent": {"agent_status": status}}})

                sent = herdr_drive.prompt_agent(call, read, name, task, sleep=lambda s: None)
                self.assertEqual(keys, ["enter"])
                self.assertEqual(prompts, [task])
                if starts:
                    self.assertIn("working", observed)
                    self.assertEqual(sent["result"][0], 0)
                else:
                    self.assertEqual(observed[-1:], ["idle"])
                    self.assertTrue(sent.get("waiting"), sent)
