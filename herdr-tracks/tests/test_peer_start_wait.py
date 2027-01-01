import unittest

from test_agent_start_wait import SlowStart


class PeerStartTest(unittest.TestCase):
    def test_same_round_reuses_completed_peer_during_slow_start(self):
        slow = SlowStart(["idle", "working"])
        peer = SlowStart([])
        peer.name = "i7-codex-review-spec-r3"
        peer.box = slow.box
        peer.reply = None
        first, completed = peer.run_polling()
        self.assertEqual(first, 0, completed)
        code, data = slow.run_polling()
        again, cached = peer.run_polling()
        self.assertEqual(again, 0, cached)
        self.assertTrue(cached["cached"])
        self.assertEqual(cached["result"], completed["result"])
        self.assertEqual(len(peer.prompts), 1)
        self.assertEqual(code, 0, data)
        self.assertEqual(len(slow.prompts), 1)
