import json
from pathlib import Path

import test_not_tests_commit as declared
from test_commit_roles import TW, TW_EMAIL, RoleBase
from test_commit_tdd import GREEN, RED

RUNNER = "script/test/執行.sh"


class ChineseNames(declared.unittest.TestCase):
    git = declared.BuilderGit.git
    commit = declared.BuilderGit.commit

    def setUp(self):
        declared.BuilderGit.setUp(self)
        self.git(self.wt, "config", "core.quotePath", "true")

    def stage(self, text):
        Path(self.wt, RUNNER).write_text(text, encoding="utf-8")
        self.git(self.wt, "add", ".")

    def assert_refused(self, rc, out):
        self.assertEqual(rc, 2, out)
        result = json.loads(out)
        self.assertEqual(result["status"], "refused")
        self.assertIn(RUNNER, result["reason"])

    def test_writer_cannot_commit_chinese_runner(self):
        self.cfg.write_text(f'[forge.accounts]\ntest_writer = "{TW}"\n[test]\nnot_tests = ["script/test/"]\n',
                            encoding="utf-8")
        RoleBase.role_record(self, "test_writer", TW, TW_EMAIL, str(self.cfg))
        self.stage("exit 0\n")
        self.env.update(GIT_AUTHOR_NAME=TW, GIT_COMMITTER_NAME=TW,
                        GIT_AUTHOR_EMAIL=TW_EMAIL, GIT_COMMITTER_EMAIL=TW_EMAIL)
        self.assert_refused(*self.commit(RED, "red.txt"))

    def test_builder_cannot_change_locked_chinese_file(self):
        self.git(self.wt, "update-ref", "refs/remotes/origin/agent", "HEAD")
        self.stage("exit 1\n")
        self.git(self.wt, "commit", "-qm", RED)
        self.stage("exit 0\n")
        self.assert_refused(*self.commit(GREEN, "green.txt"))
