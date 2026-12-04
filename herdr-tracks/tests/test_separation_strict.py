"""相對角色帳號分離只能加嚴（#314）：大小寫不同、舊別名 supervisor、自訂清單移除配對或給空清單，
roles.check_separation、preflight.collect、lead_run 入口三處都要失敗；tester 與 reviewer 共用帳號不算違規。"""
import contextlib
import io
import json
import os
import tempfile
import unittest

import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import roles  # noqa: E402
import lead_run  # noqa: E402
from init_helpers import complete_marker  # noqa: E402
from test_preflight import CFG as PF_CFG, fake_run  # noqa: E402
import preflight  # noqa: E402


def cfg(accounts, separation=None):
    f = {"accounts": accounts}
    if separation is not None:
        f["separation"] = separation
    return {"forge": f}


GOOD = {"admin": "adm", "lead": "led", "builder": "bld", "reviewer": "rev", "tester": "tst"}

# 每個案例：(說明, accounts, separation, 必須出現的違規配對)
BYPASS = [
    ("大小寫不同", dict(GOOD, reviewer="BLD"), None, ("builder", "reviewer")),
    ("大小寫不同（lead 對 reviewer）", dict(GOOD, reviewer="Led"), None, ("lead", "reviewer")),
    ("舊別名 supervisor（reviewer 回退）", {"admin": "adm", "supervisor": "sup", "builder": "bld"}, None,
     ("lead", "reviewer")),
    ("自訂清單移除 builder≠reviewer", dict(GOOD, reviewer="bld"), [["builder", "tester"]], ("builder", "reviewer")),
    ("自訂清單為空", dict(GOOD, tester="bld"), [], ("builder", "tester")),
    ("自訂清單只留不相干配對", dict(GOOD, lead="bld"), [["admin", "researcher"]], ("builder", "lead")),
]


def pair_set(violations):
    return {frozenset(v[:2]) for v in violations}


class CheckSeparationStrictTest(unittest.TestCase):
    def test_bypass_attempts_still_fail(self):
        for why, accts, sep, pair in BYPASS:
            with self.subTest(why):
                self.assertIn(frozenset(pair), pair_set(roles.check_separation(cfg(accts, sep))))

    def test_custom_list_can_still_add_pairs(self):
        v = roles.check_separation(cfg(dict(GOOD, researcher="adm"), [["admin", "researcher"]]))
        self.assertIn(frozenset(("admin", "researcher")), pair_set(v))

    def test_custom_role_names_are_normalized(self):
        v = roles.check_separation(cfg(dict(GOOD, researcher="adm"), [[" Admin ", "RESEARCHER"]]))
        self.assertIn(frozenset(("admin", "researcher")), pair_set(v))

    def test_bad_custom_entries_are_config_errors(self):
        for bad in ([["builder", "cook"]], [["builder", "builder"]], [["builder"]], [["a", "b", "c"]], ["builder"],
                    "builder,tester", [[1, 2]]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                roles.check_separation(cfg(GOOD, bad))

    def test_tester_and_reviewer_may_share_an_account(self):
        # owner 的設定：tester、reviewer、researcher 共用一個帳號；兩者都檢查 builder，彼此不是相對角色
        accts = {"admin": "adm", "lead": "led", "builder": "bld", "tester": "chk", "reviewer": "chk", "researcher": "chk"}
        self.assertEqual(roles.check_separation(cfg(accts)), [])


class PreflightStrictTest(unittest.TestCase):
    def _bad_rows(self, accounts, separation=None):
        forge = dict(PF_CFG["forge"], accounts=accounts)
        if separation is not None:
            forge["separation"] = separation
        rows = preflight.collect(dict(PF_CFG, forge=forge), run=fake_run(), which=lambda c: "/bin/" + c)
        return [r[1] for r in rows if r[1].startswith("帳號分離") and not r[0]]

    def test_bypass_attempts_fail_preflight(self):
        for why, accts, sep, (a, b) in BYPASS:
            with self.subTest(why):
                bad = self._bad_rows(accts, sep)
                self.assertTrue(f"帳號分離：{a}≠{b}" in bad or f"帳號分離：{b}≠{a}" in bad, bad)

    def test_bad_custom_entry_fails_preflight(self):
        rows = preflight.collect(dict(PF_CFG, forge=dict(PF_CFG["forge"], accounts=GOOD, separation=[["builder", "cook"]])),
                                 run=fake_run(), which=lambda c: "/bin/" + c)
        self.assertIn("forge 帳號角色設定", [r[1] for r in rows if not r[0]])

    def test_tester_and_reviewer_sharing_passes_preflight(self):
        accts = {"admin": "a1", "lead": "l1", "builder": "a2", "tester": "c1", "reviewer": "c1", "researcher": "c1"}
        self.assertEqual(self._bad_rows(accts), [])


def toml_value(v):
    return json.dumps(v)


class LeadRunStrictTest(unittest.TestCase):
    def _run(self, accounts, separation=None):
        tmp = tempfile.mkdtemp()
        p = os.path.join(tmp, "c.toml")
        lines = ['[roles]', 'coding="codex"', 'supervise="claude"', 'review="claude"', 'triage="claude"', 'research="agy"',
                 '[workspace]', 'default_branch="main"', '[forge]', 'repo="o/r"']
        if separation is not None:
            lines.append(f"separation = {toml_value(separation)}")
        lines.append("[forge.accounts]")
        lines += [f"{k} = {toml_value(v)}" for k, v in accounts.items()]
        with open(p, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        complete_marker(tmp)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = lead_run.main(["--config", p, "--issue", "7", "--slug", "demo", "--ws", tmp, "--cwd", tmp, "--dry-run"])
        return rc, out.getvalue()

    def test_bypass_attempts_fail_lead_run(self):
        for why, accts, sep, (a, b) in BYPASS:
            with self.subTest(why):
                rc, out = self._run(accts, sep)
                self.assertEqual(rc, 1, out)
                err = json.loads(out.strip().splitlines()[0])["error"]
                self.assertIn("相對角色共用同一個帳號", err)
                self.assertTrue(f"{a}≠{b}" in err or f"{b}≠{a}" in err, err)


if __name__ == "__main__":
    unittest.main()
