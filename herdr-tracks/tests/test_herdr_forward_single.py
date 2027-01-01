import unittest

from test_herdr_policy import check_command


class ForwardSingle(unittest.TestCase):
    def test_single_command(self):
        for inner in ("grep -n herdr README.md", "git log --oneline --grep herdr"):
            check_command(self, f"herdr pane run p1 '{inner}'", False)
        for inner in ("rg herdr; ls", "rg herdr && ls", "command -v herdr extra",
                      "FOO=1 herdr machine list"):
            check_command(self, f"herdr pane run p1 '{inner}'", True)
