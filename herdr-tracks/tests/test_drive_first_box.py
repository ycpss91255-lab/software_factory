import unittest

from test_drive_cwd import check_start


class RemoteDrive(unittest.TestCase):
    def test_first_box(self):
        for in_worktree in (False, True):
            with self.subTest(in_worktree=in_worktree):
                check_start(self, "work/.box", not in_worktree, in_worktree, first=True)
