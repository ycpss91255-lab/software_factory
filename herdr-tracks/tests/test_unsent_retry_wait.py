import unittest

from test_unsent_task import ClaudeDrive


class ClearedThenWorkingDrive(ClaudeDrive):
    def __init__(self):
        super().__init__()
        self.lagging = ["idle", "idle"]

    def status(self, name):
        if "enter" in self.keys:
            if self.lagging:
                return self.lagging.pop()
            self.activity = "working"
        return super().status(name)

    def herdr(self, *a, check=True):
        result = super().herdr(*a, check=check)
        if a[1:2] == ("send-keys",) and "enter" in a[3:]:
            self.draft = ""
        return result


class UnsentRetryWaitTest(unittest.TestCase):
    def test_cleared_draft_waits_for_status_to_catch_up(self):
        d = ClearedThenWorkingDrive()
        code, data = d.run("claude")
        self.assertEqual((code, data["status"], data.get("agent_status")), (5, "running", "working"))
        self.assertEqual((d.state()["hash"], d.keys.count("enter"), len(d.prompts)), (d.new, 1, 1))


if __name__ == "__main__":
    unittest.main()
