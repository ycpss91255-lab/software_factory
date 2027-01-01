import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest

import _paths  # noqa: F401
import preflight  # noqa: E402
import roles  # noqa: E402


def rows(cfg):
    out = []
    preflight.check_chain(lambda ok, name, detail="", fix="": out.append((ok, name, detail, fix)), cfg)
    return out


class ChainVendorRuleTest(unittest.TestCase):
    def test_default_chain_passes(self):
        self.assertEqual(roles.check_chain_vendor({}), [])
        self.assertEqual(roles.check_chain_vendor({"roles": {"coding": "codex", "review": "claude"}}), [])

    def test_final_review_same_vendor_as_builder_fails(self):
        for coding, final in (("codex", "codex"), ("codex", "OpenAI"), ("claude", "Claude-Code"), ("agy", "google")):
            with self.subTest(coding=coding, final=final):
                v = roles.check_chain_vendor({"roles": {"coding": coding, "final_review": final}})
                self.assertEqual([x[:2] for x in v], [("final_review", "coding")])

    def test_test_writers_all_same_vendor_as_builder_fails(self):
        v = roles.check_chain_vendor({"roles": {"coding": "codex", "test_writers": ["codex"]}})
        self.assertEqual(v, [("test_writers", "coding", "openai")])
        v = roles.check_chain_vendor({"roles": {"coding": "codex", "test_writers": ["Codex-CLI"]}})
        self.assertEqual([x[:2] for x in v], [("test_writers", "coding")])

    def test_one_test_writer_of_another_vendor_is_enough(self):
        for writers in (["codex", "claude"], ["claude"], ["agy", "codex"]):
            with self.subTest(writers=writers):
                self.assertEqual(roles.check_chain_vendor({"roles": {"coding": "codex", "test_writers": writers}}), [])

    def test_legacy_review_mapping_is_checked_too(self):
        v = roles.check_chain_vendor({"roles": {"coding": "claude"}})
        self.assertEqual([x[:2] for x in v], [("final_review", "coding")])

    def test_both_rules_reported(self):
        v = roles.check_chain_vendor({"roles": {"coding": "codex", "final_review": "codex", "test_writers": ["codex"]}})
        self.assertEqual(sorted(x[0] for x in v), ["final_review", "test_writers"])

    def test_bad_config_raises(self):
        with self.assertRaises(ValueError):
            roles.check_chain_vendor({"roles": {"final_review": "gemini"}})


class ResolveAllChainTest(unittest.TestCase):
    def test_resolve_all_reports_chain_and_violations(self):
        out = roles.resolve_all({})
        self.assertEqual(out["chain"], roles.load_chain({}))
        self.assertEqual(out["chain_vendor_violations"], [])
        out = roles.resolve_all({"roles": {"final_review": "codex"}})
        self.assertEqual(out["chain_vendor_violations"], [["final_review", "coding", "openai"]])

    def test_main_exits_1_on_chain_violation(self):
        for body in ('[roles]\nfinal_review = "codex"\n', '[roles]\ntest_writers = ["codex"]\n'):
            with self.subTest(body=body):
                with tempfile.NamedTemporaryFile("w", suffix=".toml", delete=False) as f:
                    f.write(body)
                self.addCleanup(os.unlink, f.name)
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(roles.main([f.name]), 1)

    def test_main_exits_0_on_default_chain(self):
        with tempfile.NamedTemporaryFile("w", suffix=".toml", delete=False) as f:
            f.write('[roles]\ncoding = "codex"\ntest_writers = ["codex", "claude"]\nfinal_review = "claude"\n')
        self.addCleanup(os.unlink, f.name)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(roles.main([f.name]), 0)


class PreflightChainRowTest(unittest.TestCase):
    def test_rows_pass_for_default_chain(self):
        r = rows({})
        self.assertEqual(len(r), 3)
        self.assertIn((True, "第一關審查", "⚠ code_review 與 coding 同廠牌（codex）", ""), r)
        self.assertTrue(all(x[0] for x in r))

    def test_final_review_row_fails_with_fix(self):
        bad = [x for x in rows({"roles": {"coding": "codex", "final_review": "codex"}}) if not x[0]]
        self.assertEqual(len(bad), 1)
        self.assertIn("final_review", bad[0][1])
        self.assertIn("codex", bad[0][2])
        self.assertIn("[roles]", bad[0][3])

    def test_test_writers_row_fails_with_fix(self):
        bad = [x for x in rows({"roles": {"coding": "codex", "test_writers": ["codex"]}}) if not x[0]]
        self.assertEqual(len(bad), 1)
        self.assertIn("test_writers", bad[0][1])
        self.assertIn("[roles]", bad[0][3])

    def test_bad_config_row_fails(self):
        r = rows({"roles": {"test_writers": []}})
        self.assertTrue(r and not any(x[0] for x in r))

    def test_collect_runs_the_check(self):
        cfg = {"roles": {"coding": "codex", "final_review": "codex"}, "forge": {"type": "none"}}
        names = [x[1] for x in preflight.collect(cfg, run=lambda *a, **k: (1, "", ""), which=lambda c: None) if not x[0]]
        self.assertTrue(any("final_review" in n for n in names), names)

    def test_collect_asks_for_every_chain_agent(self):
        cfg = {"roles": {"coding": "Codex", "test_writers": ["codex", "agy"]}, "forge": {"type": "none"}}
        asked = []
        preflight.collect(cfg, run=lambda *a, **k: (1, "", ""), which=lambda c: asked.append(c))
        self.assertIn("codex", asked)
        self.assertIn("agy", asked)


class LeadRunChainTest(unittest.TestCase):
    def run_lead(self, extra):
        import lead_run
        from init_helpers import complete_marker
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        p = os.path.join(tmp, "c.toml")
        with open(p, "w", encoding="utf-8") as f:
            f.write('[roles]\ncoding = "codex"\nreview = "claude"\n' + extra +
                    '[forge]\nrepo = "o/r"\n[forge.accounts]\nadmin = "adm"\nlead = "led"\nbuilder = "bld"\ntest_writer = "tw"\nacceptance = "acc"\nfinal_reviewer = "fin"\nreviewer = "rev"\n')
        complete_marker(tmp)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = lead_run.main(["--config", p, "--issue", "7", "--slug", "demo", "--ws", tmp, "--cwd", tmp, "--base", "main",
                                "--dry-run"])
        return rc, out.getvalue()

    def test_chain_violation_refused_even_in_dry_run(self):
        for extra in ('final_review = "codex"\n', 'test_writers = ["codex"]\n'):
            with self.subTest(extra=extra):
                rc, out = self.run_lead(extra)
                self.assertEqual(rc, 1, out)
                self.assertIn("廠牌", out)

    def test_default_chain_dry_run_proceeds(self):
        rc, out = self.run_lead('test_writers = ["codex", "claude"]\nfinal_review = "claude"\n')
        self.assertEqual(rc, 0, out)
        self.assertEqual(json.loads(out)["same_vendor"]["warnings"], ["code_review 與 coding 同廠牌（codex）"])


if __name__ == "__main__":
    unittest.main()
