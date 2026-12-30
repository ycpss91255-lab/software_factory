import io
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent))
import _paths  # noqa: F401
import lead_io
import test_lead_run


class PublicWords(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        self.sent = []
        self.online = True

    def gh(self, cmd, env, stdin=None):
        if not self.online:
            return 1, ""
        if cmd[1:3] == ["issue", "view"]:
            return 0, '{"body":"","comments":[],"labels":[]}'
        if cmd[1:3] == ["pr", "view"]:
            return 0, '{"headRefOid":"abc1234"}'
        if cmd[2].endswith("/reviews"):
            return 0, ""
        if cmd[2] in ("comment", "review"):
            self.sent.append(stdin)
            return 0, "https://github.com/o/r/issues/7#issuecomment-2"
        return 0, "lead"

    def delivery(self, words='"unused", "LabHost7"'):
        config = Path(self.tmp) / "settings.toml"
        config.write_text(f"[privacy]\nblocked_words = [{words}]\n", encoding="utf-8")
        runner, _, _ = test_lead_run.make(self.tmp, config=str(config))
        return runner.bind(lead_io.LeadIO("o/r", "lead", box=runner.box, run=self.gh))

    def assert_blocked(self, send):
        with redirect_stderr(io.StringIO()) as log:
            send()
        self.assertEqual(self.sent, [])
        self.assertIn("blocked_words[1]", log.getvalue())

    def test_default_gh_without_config_blocks_comment(self):
        def run(cmd, **kwargs):
            code, output = self.gh(cmd, kwargs["env"], kwargs.get("input"))
            return subprocess.CompletedProcess(cmd, code, output, "")

        delivery = lead_io.LeadIO("o/r", "lead", box=self.tmp)
        with patch.object(lead_io.bounded_run, "run", run), redirect_stderr(io.StringIO()) as log:
            delivery.comment(7, "結論：公開內容")
        self.assertEqual(self.sent, [])
        self.assertIn("缺少工作區設定來源", log.getvalue())

    def test_issue_word(self):
        delivery = self.delivery()
        delivery.comment(7, "結論：公開內容")
        self.assertEqual(len(self.sent), 1)
        self.assertIn("公開內容", self.sent.pop())
        self.assert_blocked(lambda: delivery.comment(7, "結論：包含 LabHost7"))

    def test_pr_mixed_case(self):
        self.assert_blocked(lambda: self.delivery().pr_comment(12, "結論：run_LABhost7.sh"))

    def test_review_json(self):
        body = '結論：完成\n\n```json\n{"next":"LabHost7"}\n```'
        self.assert_blocked(lambda: self.delivery().worker_record(7, 12, body, "abc1234"))

    def test_recheck_old_queue(self):
        self.online = False
        with redirect_stderr(io.StringIO()) as log:
            self.delivery("").comment(7, "結論：舊留言 LabHost7")
        self.assertIn("保留待送", log.getvalue())
        self.online = True
        self.assert_blocked(self.delivery().flush)
