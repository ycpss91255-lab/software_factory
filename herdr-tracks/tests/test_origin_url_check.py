import os
import subprocess
import tempfile
import unittest

import _paths  # noqa: F401
import preflight  # noqa: E402
import push_branch  # noqa: E402

AT = "@"
CFG = {"forge": {"type": "github", "host": "github.com", "repo": "owner/repo"}}


class CheckUrlCaseTest(unittest.TestCase):
    def test_case_only_differences_are_accepted(self):
        for url in ("https://github.com/Owner/Repo", "https://github.com/OWNER/repo.git", "https://GitHub.com/owner/Repo.git"):
            with self.subTest(url=url):
                push_branch.check_url(url, CFG)

    def test_ssh_userinfo_and_other_repos_still_refused(self):
        for url in (f"git{AT}github.com:owner/repo.git", f"ssh://git{AT}github.com/owner/repo.git",
                    f"https://user{AT}github.com/Owner/Repo.git", "https://github.com/Owner/Other",
                    "http://github.com/owner/repo", "https://github.com/owner/repo.git/../x",
                    "https://github.com/owner/repo.GIT/x"):
            with self.subTest(url=url):
                with self.assertRaises(push_branch.Refused):
                    push_branch.check_url(url, CFG)


if __name__ == "__main__":
    unittest.main()
