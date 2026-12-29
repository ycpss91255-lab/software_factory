import test_not_tests_checks as checks


class ChineseReplay(checks.unittest.TestCase):
    setUp = checks.PathChecks.setUp

    def test_replay_rejects_chinese_runner_in_premise(self):
        self.repo.git("config", "core.quotePath", "true")
        self.repo.write("script/test/執行.sh", "exit 0\n", self.repo.wt)
        self.repo.commit("test(x): premise — 調整執行程式（#1）\n\n原因：調整輸出。", self.repo.wt)
        rc, out = self.repo.replay()
        self.assertNotEqual(rc, 0, out)
        self.assertIn("只改測試檔", out)
