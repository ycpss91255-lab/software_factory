import unittest

from test_herdr_policy import check_command


class HerdrInput(unittest.TestCase):
    def test_input(self):
        for action in ("add", "reconnect"):
            for command in (f"echo 'herdr machine {action} target' | sh",
                            f"bash <<< 'herdr machine {action} target'",
                            f"sh <<'EOF'\nherdr machine {action} target\nEOF"):
                check_command(self, command, True)
