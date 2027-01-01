import json
import os
import re
import unittest

import _paths  # noqa: F401
import approvals  # noqa: E402
import policy  # noqa: E402
import uncovered  # noqa: E402
from test_superseded_prompt import PromptDrive  # noqa: E402

PILOT_STATE_HASH = "1a347896b369c50e"
PILOT_SENT_HASH = "6711166610d80d69"
PILOT_SENT = ("請完整閱讀並執行 /ws/.box/i391-codex-review-standards.task.md。完成後把結果以 JSON 寫到 "
              "/ws/.box/i391-codex-review-standards.6711166610d80d69.result.json（直接寫入；這是唯一合法的路徑與寫法："
              "用 CLI 內建的編輯功能，codex 為 apply_patch、claude 為 Write；不得先寫到 worktree 或其他位置再複製），"
              "必須符合 JSON Schema /ws/.box/i391-codex-review-standards.schema.json。")
PILOT_AUDIT = ('{"ts": "2026-12-07T20:23:43Z", "role": "reviewer", "type": "edit", "action": "rejected", '
               '"verdict": "deny", "class": "contract", "rule": "role", '
               '"target": "/ws/.box/i391-codex-review-standards.6711166610d80d69.result.json", '
               '"basis": "角色 reviewer 不可寫檔（#346）：檔案編輯已拒絕"}')
STALLED = json.dumps({"error": {"code": "agent_prompt_stalled", "message": "agent did not start"},
                      "id": "cli:agent:prompt"})
RESULT_RX = re.compile(r"(\S+?\.[0-9a-f]{16}\.result\.json)")


class SentDrive(PromptDrive):
    def __init__(self, reply=None):
        super().__init__("› ", blocked=False)
        self.reply = reply
        self.state_at_send = []

    def herdr(self, *a, check=True):
        if a[:2] == ("agent", "prompt") and not self.blocked:
            self.prompts.append(a[3])
            self.state_at_send.append(self.state().get("hash") if os.path.exists(self.state_path) else None)
            if self.reply is not None:
                return {"error": self.reply}
            return {"result": {"agent": {"agent_status": "working"}}}
        return super().herdr(*a, check=check)


def sent_result_path(msg):
    return RESULT_RX.search(msg).group(1)


def reviewer_edit(box, agent, path):
    ctx = {"box": box, "ws": os.path.dirname(box), "agent": agent, "result_hash": uncovered.round_hash(box, agent)}
    return approvals.classify_prompt(policy.load(), "reviewer", {"type": "edit", "paths": [path]}, ctx, box)


class PilotFixtureTest(unittest.TestCase):
    def test_pilot_audit_target_is_the_sent_result_path(self):
        self.assertEqual(json.loads(PILOT_AUDIT)["target"], sent_result_path(PILOT_SENT))
        self.assertIn(PILOT_SENT_HASH, sent_result_path(PILOT_SENT))
        self.assertNotEqual(PILOT_SENT_HASH, PILOT_STATE_HASH)


class StateBeforeSubmitTest(unittest.TestCase):
    def test_stalled_after_send_records_sent_hash(self):
        d = SentDrive(STALLED)
        d.status = lambda name: "idle"
        d.prior(PILOT_STATE_HASH)
        code, data = d.run()
        self.assertEqual(code, 4, data)
        self.assertEqual(len(d.prompts), 1)
        self.assertIn(f".{d.new}.result.json", d.prompts[0])
        self.assertEqual(d.state()["hash"], d.new)

    def test_state_holds_new_hash_while_prompt_is_in_flight(self):
        for prior in (PILOT_STATE_HASH, None):
            d = SentDrive()
            if prior:
                d.prior(prior)
            d.run()
            self.assertEqual(d.state_at_send, [d.new], prior)

    def test_reviewer_may_write_result_named_in_sent_message_after_stall(self):
        d = SentDrive(STALLED)
        d.prior(PILOT_STATE_HASH)
        d.run()
        own = sent_result_path(d.prompts[0])
        v = reviewer_edit(d.box, d.name, own)
        self.assertEqual(v[0], "approve", v)
        stale = os.path.join(d.box, f"{d.name}.{PILOT_STATE_HASH}.result.json")
        self.assertEqual(reviewer_edit(d.box, d.name, stale)[0], "reject")


if __name__ == "__main__":
    unittest.main()
