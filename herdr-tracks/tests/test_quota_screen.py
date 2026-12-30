import unittest

import _paths  # noqa: F401
import herdr_drive as drive


AGY = """⚠ You've reached your Google AI Ultra quota limit. Resets 3:22 AM.
You are subscribed to the best Google AI plan.
Add AI credits:"""


class PromptTest(unittest.TestCase):
    def test_no_input_box_never_sends(self):
        for kind in ("agy", "codex", "claude"):
            for screen in (AGY, "Loading…"):
                with self.subTest(kind=kind, screen=screen):
                    sent = []
                    result = drive.prompt_agent(lambda argv: sent.append(argv) or {},
                                                lambda: screen, "agent", "任務", kind=kind)
                    self.assertEqual(sent, [])
                    self.assertTrue(result.get("waiting"))
                    if screen == "Loading…":
                        self.assertEqual(drive.classify_block(screen)["reason"], "unknown")

    def test_blank_screen_never_sends(self):
        for kind in ("agy", "codex", "claude"):
            for screen in ("", "\n\n"):
                with self.subTest(kind=kind, screen=screen):
                    sent = []
                    result = drive.prompt_agent(lambda argv: sent.append(argv) or {},
                                                lambda: screen, "agent", "任務", kind=kind)
                    self.assertEqual(sent, [])
                    self.assertTrue(result.get("waiting"))
