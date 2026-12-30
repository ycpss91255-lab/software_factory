import unittest

from test_drive_cwd import check_start


class RemoteDrive(unittest.TestCase):
    def test_box_root(self):
        for remote, allowed in [("work/.box", True), ("work", False), ("work/.box/..", False)]:
            with self.subTest(remote=remote):
                check_start(self, remote, allowed)
