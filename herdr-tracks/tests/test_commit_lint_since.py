import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "gates"))
import commit_lint
import pr_gates

VERSION = commit_lint.COMMIT_LINT_SINCE_VERSION


RED = """test(runtime): red — 啟動失敗（#7）

指令：
  just test bats-path test/bats/unit/template_spec.bats
  unknown-runner test/bats/system/runtime_test_smoke_spec.bats --tap --print-output-on-failure

失敗輸出摘要：
  not ok runtime smoke

為何因預期原因失敗：
  尚未建立啟動檔。

對應 seam：runtime
"""

REPLAY_ERRORS = (
    "accept.py --replay 無法重跑這個紅燈：只支援 python3 [-I] -m unittest|pytest、go test 或 just test bats-path …",
    "失敗輸出摘要缺少含測試名稱的結果行，Python 請貼上 FAIL: test_add、ERROR: test_add 或 pytest 的 FAILED／ERROR 行",
)


class CommitLintSince(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        ws = Path(tmp.name) / "demo_ws"
        self.repo = ws / "product"
        self.repo.mkdir(parents=True)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(ws)
        self.git("init", "-q")
        self.setting = ws / ".herdr-tracks/settings/commit_lint_since.json"
        self.setting.parent.mkdir(parents=True)
        self.setting.with_name("target_dir.json").write_text(
            json.dumps({"key": "target_dir", "value": "product"}))

    def git(self, *args):
        env = dict(os.environ, GIT_AUTHOR_DATE="2020-01-01T00:00:00Z",
                   GIT_COMMITTER_DATE="2020-01-01T00:00:00Z")
        return subprocess.check_output(
            ["git", "-c", "user.name=Tester", "-c", "user.email=test@example.invalid", *args],
            cwd=self.repo, env=env, text=True).strip()

    def commit(self, message=RED):
        self.git("commit", "-q", "--allow-empty", "-m", message)
        subject, _, body = message.partition("\n\n")
        return dict(sha=self.git("rev-parse", "HEAD"), subject=subject, body=body, files=[])

    def snapshot(self, *tips):
        self.setting.write_text(json.dumps({"version": VERSION, "shas": tips, "since": "2020-01-02T00:00:00Z"}))

    def gate(self, *commits):
        results = pr_gates.evaluate({"commits": list(commits)})
        return next(r for r in results if r["name"] == "commit_messages")

    def test_only_snapshot_tips_and_ancestors_skip_replay_checks(self):
        base = self.commit("docs(base): 起點（#7）")
        ancestor = self.commit()
        malformed = self.commit(RED.replace("對應 seam：runtime", ""))
        tip = self.commit()
        self.snapshot(base["sha"], tip["sha"])
        local = self.commit()
        result = self.gate(ancestor, tip)
        self.assertEqual(result["status"], "pass", result["detail"])
        mixed = self.gate(ancestor, tip, local)
        self.assertEqual(mixed["status"], "fail")
        self.assertIn(local["sha"][:7], mixed["detail"])
        for old in (ancestor, tip):
            self.assertNotIn(old["sha"][:7], mixed["detail"])
        self.assertCountEqual(commit_lint.check(RED), REPLAY_ERRORS)
        for error in REPLAY_ERRORS:
            self.assertIn(error, mixed["detail"])
        invalid = self.gate(malformed)
        self.assertEqual(invalid["status"], "fail")
        self.assertIn("對應 seam", invalid["detail"])
        for error in REPLAY_ERRORS:
            self.assertNotIn(error, invalid["detail"])

    def test_unusable_snapshot_reports_reason_and_keeps_replay_checks(self):
        red = self.commit()
        self.assertCountEqual(commit_lint.check(RED), REPLAY_ERRORS)
        for case, reason in [
            ("missing", "未設定|找不到|不存在|缺少|沒有起算點"),
            ("broken", "損毀|損壞|格式|解析|無法讀取"),
            ("unknown", "SHA|物件|找不到提交|提交不存在"),
        ]:
            with self.subTest(case=case):
                if case == "broken":
                    self.setting.write_text("{")
                elif case == "unknown":
                    self.snapshot("f" * 40)
                result = self.gate(red)
                self.assertEqual(result["status"], "fail")
                detail = result["detail"]
                for error in REPLAY_ERRORS:
                    self.assertIn(error, detail)
                    detail = detail.replace(error, "")
                self.assertRegex(detail, reason)

    def test_missing_tip_does_not_invalidate_known_history(self):
        ancestor = self.commit()
        tip = self.commit()
        local = self.commit()
        self.snapshot("f" * 40, tip["sha"])
        new = self.gate(local)
        self.assertEqual(new["status"], "fail")
        for error in REPLAY_ERRORS:
            self.assertIn(error, new["detail"])
        old = self.gate(ancestor, tip)
        self.assertEqual(old["status"], "pass", old["detail"])

    def test_only_matching_integer_version_and_full_sha_list_allow_exemption(self):
        red = self.commit()
        sha = red["sha"]
        for version, shas in [(VERSION + 1, [sha]), (True, [sha]), (str(VERSION), [sha]),
                              (VERSION, sha), (VERSION, [sha[:12]]), (VERSION, [sha, "bad"])]:
            with self.subTest(version=version, shas=shas):
                self.setting.write_text(json.dumps({"version": version, "shas": shas, "since": "2020-01-02T00:00:00Z"}))
                result = self.gate(red)
                self.assertEqual(result["status"], "fail")
                detail = result["detail"]
                for error in REPLAY_ERRORS:
                    self.assertIn(error, detail)
                    detail = detail.replace(error, "")
                if version != VERSION + 1:
                    self.assertRegex(detail, "格式|版本|version|SHA|shas|起算點|無效|整數")
        self.snapshot(sha)
        valid = self.gate(red)
        self.assertEqual(valid["status"], "pass", valid["detail"])
