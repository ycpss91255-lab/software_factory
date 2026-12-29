import unittest

from test_go_lint import FAIL
from test_go_replay import replay


class GoWrapper(unittest.TestCase):
    def test_forward_arguments(self):
        args = ["./calc", "-run", "^TestSum$", "-count=1", "-timeout", "5s", "-v", "-tags", "unit", "-race"]
        status, output, calls = replay(self, FAIL, FAIL, "just", "go test " + " ".join(args))
        self.assertEqual(calls, [[green, "test", "go-path", *args] for green in (False, True)], output)
        self.assertEqual(status, 0, output)
