import unittest

from test_herdr_policy import check_command


class ForwardMachine(unittest.TestCase):
    def test_wrapped_machine(self):
        for action in ("add", "reconnect"):
            inner = f'setsid herdr machine $"{action}" target'
            check_command(self, f"herdr pane run p1 '{inner}'", True)
