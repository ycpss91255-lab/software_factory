import textwrap
import unittest

from test_no_prompt_suggestion import box_screen
from test_state_before_submit import PILOT_STATE_HASH
from test_unsent_task import ClaudeDrive


class WrappedDrive(ClaudeDrive):
    def __init__(self):
        super().__init__()
        self.old_round = False

    def screen(self, name, lines=80):
        return f"{self.banner}\n{box_screen(*textwrap.wrap(self.draft, 28))}"

    def herdr(self, *a, check=True):
        result = super().herdr(*a, check=check)
        if a[:2] == ("agent", "prompt") and self.old_round:
            self.draft = a[3].replace(self.new, PILOT_STATE_HASH)
        return result


class UnsentWrappedTest(unittest.TestCase):
    def test_wrapped_current_draft_is_sent_once_but_old_round_is_not(self):
        for old_round in (True, False):
            with self.subTest(old_round=old_round):
                d = WrappedDrive()
                d.retry_starts = True
                d.old_round = old_round
                code, data = d.run("claude")
                if old_round:
                    self.assertEqual((code, data["status"], d.keys), (4, "failed", []))
                else:
                    self.assertEqual((code, data["status"], data.get("agent_status"), len(d.keys)),
                                     (5, "running", "working", 1))


if __name__ == "__main__":
    unittest.main()
