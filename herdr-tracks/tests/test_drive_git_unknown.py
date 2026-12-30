import unittest

from test_drive_cwd import check_start


class RemoteDrive(unittest.TestCase):
    def test_git_unknown(self):
        for code, error, allowed in [
            (128, "fatal: not a git repository (or any of the parent directories): .git", True),
            (128, "fatal: cannot change to 'work/.box': No such file or directory", False),
            (255, "ssh: connect to host win port 22: Connection timed out", False),
        ]:
            with self.subTest(error=error):
                check_start(self, "work/.box", allowed, code=code, error=error)
