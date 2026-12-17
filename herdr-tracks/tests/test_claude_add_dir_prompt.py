import json
import os
import unittest
from unittest import mock

import _paths  # noqa: F401
import herdr_drive as hd  # noqa: E402


def add_dirs(argv):
    return [argv[i + 1] for i, x in enumerate(argv) if x == "--add-dir"]


class ClaudeAddDirInsideWsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(_paths.tmpdir())
        self.ws = os.path.join(self.tmp, "x_ws")
        self.git, self.box = os.path.join(self.ws, "src", ".git"), os.path.join(self.ws, ".box")
        self.replay = os.path.join(self.box, "replay")
        self.outside = os.path.join(self.tmp, "outside")
        self.sibling = self.ws + "2"
        for d in (self.git, self.replay, self.outside, self.sibling, os.path.join(self.ws, ".claude")):
            os.makedirs(d)
        with open(os.path.join(self.ws, ".claude", "settings.json"), "w", encoding="utf-8") as f:
            json.dump({"hooks": {}}, f)

    def dirs(self, *extra, kind="claude", ws=None):
        return add_dirs(hd.start_args(kind, "n", add_dirs=list(extra), worker=True, ws=ws or self.ws))

    def test_writer_dirs_inside_ws_are_not_repeated(self):
        self.assertEqual(self.dirs(self.git, self.box), [self.ws])

    def test_replay_dir_inside_ws_is_not_repeated(self):
        self.assertEqual(self.dirs(self.replay), [self.ws])

    def test_ws_itself_is_not_repeated(self):
        self.assertEqual(self.dirs(self.ws, self.ws + os.sep), [self.ws])

    def test_trailing_slash_does_not_hide_a_subdirectory(self):
        self.assertEqual(self.dirs(self.box + os.sep), [self.ws])
        self.assertEqual(self.dirs(self.box, ws=self.ws + os.sep), [self.ws + os.sep])

    def test_symlink_pointing_into_ws_is_not_repeated(self):
        alias = os.path.join(self.tmp, "alias")
        os.symlink(self.box, alias)
        self.assertEqual(self.dirs(alias), [self.ws])

    def test_ws_given_as_a_symlink_still_covers_its_subdirectories(self):
        alias = os.path.join(self.tmp, "alias_ws")
        os.symlink(self.ws, alias)
        self.assertEqual(self.dirs(self.box, ws=alias), [alias])

    def test_symlink_inside_ws_pointing_outside_is_kept(self):
        link = os.path.join(self.ws, "link")
        os.symlink(self.outside, link)
        self.assertEqual(self.dirs(link, self.box), [self.ws, link])

    def test_sibling_with_the_same_name_prefix_is_kept(self):
        self.assertEqual(self.dirs(self.sibling, self.box), [self.ws, self.sibling])

    def test_directories_outside_ws_are_kept_verbatim(self):
        self.assertEqual(self.dirs(self.outside + os.sep, self.git), [self.ws, self.outside + os.sep])

    def test_codex_and_agy_keep_every_directory(self):
        self.assertEqual(self.dirs(self.git, self.box, kind="codex"), [self.git, self.box])
        self.assertEqual(self.dirs(self.git, self.box, kind="agy"), [self.ws, self.git, self.box])

    def test_claude_without_ws_keeps_every_directory(self):
        self.assertEqual(add_dirs(hd.start_args("claude", "n", add_dirs=[self.git, self.box])), [self.git, self.box])

    def test_remote_claude_keeps_every_directory(self):
        with mock.patch.object(hd, "MACHINE", "Win"):
            self.assertEqual(self.dirs(self.git, self.box), [self.git, self.box])


if __name__ == "__main__":
    unittest.main()
