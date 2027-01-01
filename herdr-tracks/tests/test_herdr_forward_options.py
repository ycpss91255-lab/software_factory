import unittest

from test_herdr_policy import check_command


class ForwardOptions(unittest.TestCase):
    def test_wrapper_options(self):
        for inner in ("setsid -w herdr", "env -Sherdr", "env --split-string=herdr",
                      "2>/dev/null env -i herdr", "watch herdr"):
            check_command(self, f"herdr pane run p1 '{inner}'", True)
        check_command(self, "herdr pane run p1 '2>/dev/null rg herdr'", True)

    def test_attached_option_values(self):
        for inner in ("git grep -Oherdr x", "git grep -nOherdr x",
                      "env -iSherdr", "env -iSherdr machine {add,target}", "script -qcherdr"):
            check_command(self, f"herdr pane run p1 '{inner}'", True)
        for inner in ("env -iSherdr-tracks", "script -qcherdr_drive"):
            check_command(self, f"herdr pane run p1 '{inner}'", False)

    def test_search_options(self):
        for inner in ("git grep -O herdr", "git grep --open-files-in-pager=herdr x",
                      "rg --pre herdr x", "rg --hostname-bin herdr x", "grep --unknown herdr"):
            check_command(self, f"herdr pane run p1 '{inner}'", True)
        for inner in ("git grep -n herdr", "rg -n herdr", "grep -n herdr"):
            check_command(self, f"herdr pane run p1 '{inner}'", False)
