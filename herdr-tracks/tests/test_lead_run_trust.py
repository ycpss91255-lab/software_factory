"""lead_run 啟動前確認 src 已信任，缺則回報 blocked（#180）。"""
import io as _io
import json
import os
import sys
import unittest
from contextlib import redirect_stdout

sys.path.insert(0, os.path.dirname(__file__))
import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
from init_helpers import complete_marker  # noqa: E402
import lead_run  # noqa: E402
from test_trust_preflight import home_with  # noqa: E402

CFG = ('[roles]\ncoding="codex"\nsupervise="claude"\nreview="claude"\ntriage="claude"\nresearch="agy"\n'
       '[workspace]\ndefault_branch="agent"\n[forge]\nrepo="o/r"\n[forge.accounts]\nadmin="adm"\nlead="lead-acct"\nbuilder="bld"\ntest_writer="tw"\nacceptance="acc"\nfinal_reviewer="fin"\nreviewer="rev"\n')


def go(home, extra=()):
    tmp = _paths.tmpdir()
    p = os.path.join(tmp, "c.toml")
    open(p, "w", encoding="utf-8").write(CFG)
    ws = tmp + "/p_ws"
    buf = _io.StringIO()
    with redirect_stdout(buf):
        complete_marker(ws)
        rc = lead_run.main(["--config", p, "--issue", "7", "--slug", "demo", "--ws", ws, "--cwd", tmp, *extra], home=home)
    return rc, json.loads(buf.getvalue()), ws


def setUpModule():
    from init_helpers import fake_gh_login
    fake_gh_login()


class SrcTrustGateTest(unittest.TestCase):
    def test_untrusted_src_blocks_before_anything_starts(self):
        rc, out, ws = go(home_with())
        self.assertEqual(rc, 2)
        self.assertEqual(out["status"], "blocked")
        self.assertEqual(out["reason"], "trust_folder")
        self.assertIn(ws + "/src", out["hint"])
        self.assertIn("--role init", out["hint"])

    def test_dry_run_skips_the_gate(self):
        rc, out, _ = go(home_with(), ("--dry-run",))
        self.assertEqual(rc, 0)
        self.assertTrue(out["dry_run"])

    def test_unparsable_settings_do_not_block(self):
        # 無法判定時不擋（與預檢一致）；之後的流程會因其他原因停下，這裡只驗證 gate 不誤擋
        rc, out, _ = go(home_with(claude="{bad"), ("--dry-run",))
        self.assertEqual(rc, 0)


if __name__ == "__main__":
    unittest.main()
