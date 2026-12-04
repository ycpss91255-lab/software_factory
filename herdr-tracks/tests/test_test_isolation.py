"""Test-suite stability (#329): fixtures must not depend on the clock; tests must not leak env/cwd or write fixed shared paths.
Seams: fake CLI archives built under an advancing clock; the isolation guard installed on unittest.TestCase.run (env/cwd snapshot,
audit hook on writes under the shared temp dir and HOME). Bypass tests: a sample test that writes /tmp/<fixed name> and one that
sets a global env var without restoring it; both must be reported as failures and leave nothing behind.
Not catchable here: writes done by child processes; races that only appear under specific machine load."""
import _paths  # noqa: F401
import hashlib
import itertools
import os
import shutil
import tempfile
import time
import unittest
from unittest import mock

import image_helpers as ih
import sandbox_image as si


def advancing_clock():
    """time.time that moves 2 s forward on every call, so any timestamp baked into a fixture changes between calls."""
    ticks = itertools.count(1_700_000_000, 2)
    return mock.patch.object(time, "time", side_effect=lambda: float(next(ticks)))


class ArchiveClockTest(unittest.TestCase):
    def test_archive_bytes_do_not_depend_on_the_clock(self):
        with advancing_clock():
            for n in si.CLIS:
                with self.subTest(n):
                    self.assertEqual(ih.archive_bytes(n), ih.archive_bytes(n))

    def test_pinned_sha_matches_a_later_download(self):
        with advancing_clock():
            pinned = ih.fake_versions()
            fetch = ih.Fetcher()
            for n in si.CLIS:
                with self.subTest(n):
                    d = tempfile.mkdtemp()
                    self.addCleanup(shutil.rmtree, d, True)
                    dest = os.path.join(d, n + ".tgz")
                    fetch(pinned[n]["url"], dest)
                    with open(dest, "rb") as f:
                        self.assertEqual(hashlib.sha512(f.read()).hexdigest(), pinned[n]["sha512"])


if __name__ == "__main__":
    unittest.main()
