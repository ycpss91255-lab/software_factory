"""#204：JSON 解析不得混入 stderr（gh 會在 stderr 印 hint，混進去 json.loads 失敗）。"""
import json
import os
import subprocess
import sys
import unittest
from unittest import mock

import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import cleanup  # noqa: E402
import coordinator  # noqa: E402
import lead_io  # noqa: E402

HINT = ("hint: if you need to wait for this pull request to be reviewed, merged, or closed before "
        "continuing, use this instead of polling:\n    gh event listen --resource https://example.invalid/pull/1\n")


def fake_completed(stdout, stderr, rc=0):
    return subprocess.CompletedProcess(args=[], returncode=rc, stdout=stdout, stderr=stderr)


class DefaultRunTest(unittest.TestCase):
    def test_lead_io_success_returns_stdout_only(self):
        with mock.patch("subprocess.run", return_value=fake_completed('{"state":"OPEN"}\n', HINT)):
            rc, out = lead_io._default_run(["gh", "pr", "view"])
        self.assertEqual(rc, 0)
        self.assertEqual(out, '{"state":"OPEN"}')

    def test_lead_io_failure_keeps_stderr_for_message(self):
        with mock.patch("subprocess.run", return_value=fake_completed("", "boom: no permission", rc=1)):
            rc, out = lead_io._default_run(["gh", "pr", "view"])
        self.assertEqual(rc, 1)
        self.assertIn("boom", out)

    def test_coordinator_herdr_run_success_returns_stdout_only(self):
        with mock.patch("subprocess.run", return_value=fake_completed('{"result":{}}\n', "warn: something")):
            rc, out = coordinator._herdr_run(["agent", "list"])
        self.assertEqual((rc, out), (0, '{"result":{}}'))

    def test_cleanup_json_run_success_returns_stdout_only(self):
        class P:
            returncode = 0
            pid = 1

            def communicate(self, timeout=None):
                return '{"state":"MERGED"}\n', HINT

        with mock.patch("subprocess.Popen", return_value=P()):
            rc, out = cleanup._run(["gh", "pr", "view"], stdout_only=True)
        self.assertEqual((rc, out), (0, '{"state":"MERGED"}'))

    def test_cleanup_default_run_still_merges_streams(self):
        """worktree-prune.sh 的警告在 stderr，清理留言要看得到：預設行為不變。"""
        class P:
            returncode = 0
            pid = 1

            def communicate(self, timeout=None):
                return "已刪除：x\n", "警告：y\n"

        with mock.patch("subprocess.Popen", return_value=P()):
            rc, out = cleanup._run(["bash", "prune.sh"])
        self.assertIn("警告：y", out)


class ParseTolerantTest(unittest.TestCase):
    """即使注入的 run 把 hint 混進輸出，lead_io 也要能解析（防禦）。"""

    def _io(self, out_list, out_view):
        calls = []

        def run(cmd, env=None):
            calls.append(cmd)
            if cmd[:3] == ["gh", "auth", "token"]:
                return 0, "tok"
            if cmd[:2] == ["gh", "api"]:
                return 0, "lead-acct"
            if cmd[:3] == ["gh", "pr", "list"]:
                return 0, out_list
            if cmd[:3] == ["gh", "pr", "merge"]:
                return 0, ""
            if cmd[:3] == ["gh", "pr", "view"]:
                return 0, out_view
            return 0, ""

        return lead_io.LeadIO("org/repo", "lead-acct", run=run, sleep=lambda s: None, poll_s=0)

    def test_find_pr_and_merge_with_hint_mixed_in(self):
        sha = "abcdef1234567890" + "0" * 24   # 合併綁定完整 head SHA（#313）
        lst = '[{"number":5,"body":"Closes #9","headRefOid":"%s"}]\n' % sha + HINT
        view = '{"state":"MERGED","baseRefName":"agent","headRefOid":"%s"}\n' % sha + HINT
        r = self._io(lst, view).merge(9, {"repo": "org/repo", "pr": 5, "base": "agent", "head_sha": sha})
        self.assertEqual(r["pr"], 5)

    def test_unparsable_output_raises_clear_error(self):
        with self.assertRaises(lead_io.GhError) as cm:
            self._io("not json at all", "{}").merge(9, {"repo": "org/repo", "pr": 5, "base": "agent", "head_sha": "a" * 40})
        self.assertIn("JSON", str(cm.exception))


class JsonRunTolerantTest(unittest.TestCase):
    def test_json_run_returns_only_stdout_when_the_command_warns_on_stderr(self):
        import cleanup
        rc, out = cleanup._json_run(["sh", "-c", "echo '{\"result\": {\"agents\": []}}'; echo warn >&2"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out), {"result": {"agents": []}})


class SourceScanTest(unittest.TestCase):
    def test_json_calls_use_stdout_only_helpers(self):
        src = open(os.path.join(os.path.dirname(__file__), "..", "use", "cleanup.py"), encoding="utf-8").read()
        # gh pr view／issue view 解析 JSON 時必須用 stdout_only
        for needle in ('"pr", "view"', '"issue", "view"'):
            line = [ln for ln in src.splitlines() if needle in ln and "_run(" in ln]
            self.assertTrue(line, needle)
            self.assertTrue(all("stdout_only=True" in ln for ln in line), line)


if __name__ == "__main__":
    unittest.main()
