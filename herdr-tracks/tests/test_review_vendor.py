"""#308：reviewer 與 builder 須使用不同廠牌的 CLI。

兩位 reviewer（spec、standards）與 tester 都沿用 [roles] review 的 agent，所以「至少一位不同」與「兩位都不同」
在目前的設定形狀下是同一個判斷：review 的廠牌 ≠ coding 的廠牌。
"""
import os
import tempfile
import unittest

import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import preflight  # noqa: E402
import roles  # noqa: E402

HERE = os.path.dirname(__file__)


def rows(cfg):
    out = []
    preflight.check_roles(lambda ok, name, detail="", fix="": out.append((ok, name, detail, fix)), cfg)
    return out


def cfg_of(coding, review):
    return {"roles": {"coding": coding, "review": review}}


class VendorCheckTest(unittest.TestCase):
    def test_same_vendor_is_violation(self):
        for kind in roles.AGENTS:
            with self.subTest(kind=kind):
                v = roles.check_vendor(cfg_of(kind, kind))
                self.assertEqual(len(v), 1)
                self.assertEqual(v[0][:2], ("coding", "review"))

    def test_different_vendor_passes(self):
        self.assertEqual(roles.check_vendor({}), [])                      # 預設 codex／claude
        self.assertEqual(roles.check_vendor(cfg_of("codex", "claude")), [])
        self.assertEqual(roles.check_vendor(cfg_of("codex", "agy")), [])
        self.assertEqual(roles.check_vendor(cfg_of("agy", "codex")), [])

    def test_pilot_shape_passes(self):
        cfg = {"roles": {"coding": "codex", "supervise": "claude", "review": "claude",
                         "triage": "claude", "research": "agy"}}
        self.assertEqual(roles.check_vendor(cfg), [])
        self.assertTrue(all(r[0] for r in rows(cfg)))

    def test_default_review_against_claude_coding_is_caught(self):
        # 只改 coding、review 沿用預設 claude：回退造成的同廠牌也要抓到
        self.assertEqual(len(roles.check_vendor({"roles": {"coding": "claude"}})), 1)

    def test_bypass_case_whitespace_and_alias_still_same_vendor(self):
        for coding, review in (("codex", "Codex"), ("CODEX", " codex "), ("codex", "openai"),
                               ("claude", "Claude-Code"), ("anthropic", "claude"),
                               ("agy", "Antigravity"), ("google", "AGY")):
            with self.subTest(coding=coding, review=review):
                self.assertEqual(len(roles.check_vendor(cfg_of(coding, review))), 1)

    def test_load_roles_canonicalizes(self):
        r = roles.load_roles({"roles": {"coding": " Codex ", "review": "claude-code"}})
        self.assertEqual((r["coding"], r["review"]), ("codex", "claude"))

    def test_bypass_empty_nonstring_unknown_fail(self):
        for bad in ("", "  ", None, 1, ["codex"], {"k": "codex"}, "gemini"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    roles.check_vendor(cfg_of("codex", bad))
                with self.assertRaises(ValueError):
                    roles.check_vendor(cfg_of(bad, "claude"))
                r = rows(cfg_of("codex", bad))
                self.assertTrue(r and not any(x[0] for x in r))


class PreflightRowTest(unittest.TestCase):
    def test_same_vendor_row_fails_with_clear_message(self):
        r = rows(cfg_of("claude", "Claude"))
        bad = [x for x in r if not x[0]]
        self.assertEqual(len(bad), 1)
        self.assertIn("coding", bad[0][2])
        self.assertIn("review", bad[0][2])
        self.assertIn("claude", bad[0][2])
        self.assertIn("[roles]", bad[0][3])

    def test_different_vendor_row_passes(self):
        r = rows(cfg_of("codex", "claude"))
        self.assertTrue(r and all(x[0] for x in r))

    def test_collect_runs_the_check(self):
        cfg = {"roles": {"coding": "codex", "review": "codex"},
               "forge": {"type": "none"}}
        names = [x[1] for x in preflight.collect(cfg, run=lambda *a, **k: (1, "", ""), which=lambda c: None)
                 if not x[0]]
        self.assertTrue(any("廠牌" in n for n in names), names)

    def test_collect_need_uses_canonical_kinds(self):
        cfg = {"roles": {"coding": "Codex", "review": "claude"}, "forge": {"type": "none"}}
        asked = []
        preflight.collect(cfg, run=lambda *a, **k: (1, "", ""), which=lambda c: asked.append(c))
        self.assertIn("codex", asked)
        self.assertNotIn("Codex", asked)


class ResolveAllTest(unittest.TestCase):
    def test_resolve_all_reports_vendor_violations(self):
        out = roles.resolve_all(cfg_of("codex", "codex"))
        self.assertEqual(out["vendor_violations"], [["coding", "review", "openai"]])
        self.assertEqual(roles.resolve_all({})["vendor_violations"], [])

    def test_main_exits_1_on_same_vendor(self):
        with tempfile.NamedTemporaryFile("w", suffix=".toml", delete=False) as f:
            f.write('[roles]\ncoding = "codex"\nreview = "Codex"\n')
        try:
            self.assertEqual(roles.main([f.name]), 1)
        finally:
            os.unlink(f.name)


class LeadRunVendorTest(unittest.TestCase):
    """#316：JS 流程腳本移除後，廠牌分離改由唯一入口 lead_run.py 拒絕（連 --dry-run 也一樣）。"""

    def run_lead(self, review):
        import contextlib
        import io
        import shutil
        import lead_run
        from init_helpers import complete_marker
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        p = os.path.join(tmp, "c.toml")
        with open(p, "w", encoding="utf-8") as f:
            f.write(f'[roles]\ncoding = "codex"\nreview = "{review}"\n'
                    '[forge]\nrepo = "o/r"\n[forge.accounts]\nadmin = "adm"\nlead = "led"\nbuilder = "bld"\ntest_writer = "tw"\nreviewer = "rev"\n')
        complete_marker(tmp)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = lead_run.main(["--config", p, "--issue", "7", "--slug", "demo", "--ws", tmp, "--cwd", tmp, "--base", "main",
                                   "--dry-run"])
        return rc, out.getvalue()

    def test_same_vendor_refused_even_in_dry_run(self):
        for review in ("codex", "Codex", " codex "):
            with self.subTest(review=review):
                rc, out = self.run_lead(review)
                self.assertEqual(rc, 1, out)
                self.assertIn("廠牌", out)

    def test_different_vendor_dry_run_proceeds(self):
        rc, out = self.run_lead("claude")
        self.assertEqual(rc, 0, out)
        self.assertNotIn("廠牌", out)


class DocsTest(unittest.TestCase):
    def test_docs_describe_rule(self):
        base = os.path.join(HERE, "..", "..", ".agents", "skills", "tdd-workflow", "references")
        for name in ("config.md", "agents.md"):
            with open(os.path.join(base, name), encoding="utf-8") as fh:
                text = fh.read()
            with self.subTest(doc=name):
                self.assertIn("#308", text)
                self.assertIn("廠牌", text)


if __name__ == "__main__":
    unittest.main()
