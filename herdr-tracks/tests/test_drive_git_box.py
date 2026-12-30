import unittest

from test_drive_cwd import check_start


class RemoteDrive(unittest.TestCase):
    def test_git_box(self):
        for remote, inside_git, allowed in [
            ("work/project/.box", False, True),
            ("work/project/.box", True, False),
            (r"work\project\nested\.box", True, False),
        ]:
            with self.subTest(remote=remote, inside_git=inside_git):
                check_start(self, remote, allowed, inside_git)
