"""init 互動模式補強（#275）：init.py 也有 --config（與 guided.py 相同），issue-lint-since 的建議預設值才查得到帳號；
trust 項目的預覽要列出實際會寫的設定檔位置與內容。"""
import contextlib
import io
import os
import unittest

from init_helpers import WsCase, init

import init_items


class ConfigFlagTest(WsCase):
    def test_config_flag_sets_the_env_used_by_the_default_value_query(self):
        cfg = os.path.join(self.tmp, "c.toml")
        with open(cfg, "w") as f:
            f.write('[forge.accounts]\nadmin = "acct-admin"\n')
        old = os.environ.pop("HERDR_TRACKS_CONFIG", None)
        self.addCleanup(lambda: os.environ.__setitem__("HERDR_TRACKS_CONFIG", old) if old is not None
                        else os.environ.pop("HERDR_TRACKS_CONFIG", None))
        with contextlib.redirect_stdout(io.StringIO()):
            init.main(["--ws", self.ws, "--home", self.home, "--only", "trust", "--config", cfg])
        self.assertEqual(os.environ.get("HERDR_TRACKS_CONFIG"), os.path.abspath(cfg))
        self.assertEqual(init_items._query_account(), "acct-admin")


class TrustPreviewTest(WsCase):
    def test_trust_row_shows_the_config_file_and_content_that_will_be_written(self):
        item = [i for i in init.items() if i.name == "trust"][0]
        st = init.evaluate(item, init.Context(self.ws, self.home))
        self.assertEqual(st.state, "missing")
        self.assertIn(os.path.join(self.home, ".claude.json"), st.diff)
        self.assertIn("hasTrustDialogAccepted", st.diff)
        self.assertIn(os.path.join(self.home, ".codex", "config.toml"), st.diff)


if __name__ == "__main__":
    unittest.main()
