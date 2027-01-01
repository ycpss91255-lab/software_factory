import contextlib
import io
import json
import os
import re
import unittest
from unittest import mock

from init_helpers import WsCase, init, snapshot

import guided
import init_contract
import roles

CHAIN = "role-chain"
OVERRIDE = "same-vendor-override"
REASON = "tokens ran out this week"


class FakeTTY(io.StringIO):
    def isatty(self):
        return True


class Base(WsCase):
    def setUp(self):
        super().setUp()
        self.cfg_path = os.path.join(self.tmp, "c.toml")
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("HERDR_TRACKS_CONFIG", None)
        os.environ.pop("HERDR_TRACKS_AGENT", None)

    def config(self, text=""):
        with open(self.cfg_path, "w", encoding="utf-8") as f:
            f.write('[init]\nlang = "en"\n' + text)
        os.environ["HERDR_TRACKS_CONFIG"] = self.cfg_path
        import tomllib
        with open(self.cfg_path, "rb") as f:
            return tomllib.load(f)

    def item(self, name):
        return [i for i in init.items() if i.name == name][0]

    def state(self, name):
        return init.evaluate(self.item(name), init.Context(self.ws, self.home)).state

    def setting(self, key, value):
        d = os.path.join(self.ws, ".herdr-tracks", "settings")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, key + ".json"), "w", encoding="utf-8") as f:
            json.dump({"key": key, "value": value}, f)

    def interact(self, text, only, env=None):
        out = io.StringIO()
        res = init.interact_all(self.ws, FakeTTY(text), out, home=self.home, only=only, env=env or {})
        return res, out.getvalue()


class RegistryTest(Base):
    def test_both_items_are_required_by_the_contract(self):
        names = [i.name for i in init.items()]
        self.assertIn(CHAIN, names)
        self.assertIn(OVERRIDE, names)
        self.assertIn(CHAIN, init_contract.REQUIRED_ITEMS)
        self.assertIn(OVERRIDE, init_contract.REQUIRED_ITEMS)

    def test_role_chain_asks_one_question_per_chain_key(self):
        keys = [q.key for q in self.item(CHAIN).questions]
        self.assertEqual(keys, ["role_test_writers", "role_acceptance", "role_code_review", "role_final_review"])


class RoleChainItemTest(Base):
    def test_without_config_it_is_done(self):
        self.assertEqual(self.state(CHAIN), "done")

    def test_config_without_roles_table_keeps_the_defaults(self):
        self.config()
        self.assertEqual(self.state(CHAIN), "done")

    def test_with_config_it_waits_for_answers(self):
        self.config("[roles]\n")
        self.assertEqual(self.state(CHAIN), "missing")

    def test_defaults_follow_the_config(self):
        self.config("[roles]\n")
        got = {q.key: guided.default_for(q, self.ws) for q in self.item(CHAIN).questions}
        self.assertEqual(got, {"role_test_writers": "codex,claude", "role_acceptance": "claude",
                               "role_code_review": "codex", "role_final_review": "claude"})
        self.config('[roles]\ncoding = "claude"\nreview = "Codex"\ntest_writers = ["claude", "agy"]\n')
        got = {q.key: guided.default_for(q, self.ws) for q in self.item(CHAIN).questions}
        self.assertEqual(got, {"role_test_writers": "claude,agy", "role_acceptance": "codex",
                               "role_code_review": "codex", "role_final_review": "codex"})

    def test_answers_are_validated(self):
        qs = {q.key: q for q in self.item(CHAIN).questions}
        self.assertEqual(qs["role_test_writers"].validate("Claude, codex"), "claude,codex")
        self.assertEqual(qs["role_test_writers"].validate("agy"), "agy")
        for bad in ("", "gemini", "codex,codex", "codex,,claude"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    qs["role_test_writers"].validate(bad)
        self.assertEqual(qs["role_final_review"].validate(" OpenAI "), "codex")
        for bad in ("", "x", "codex,claude"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    qs["role_final_review"].validate(bad)

    def test_each_role_choice_explains_its_consequences_in_three_lines(self):
        for lang in ("zh_TW", "en"):
            with self.subTest(lang=lang):
                with open(self.cfg_path, "w", encoding="utf-8") as f:
                    f.write(f'[init]\nlang = "{lang}"\n[roles]\n')
                os.environ["HERDR_TRACKS_CONFIG"] = self.cfg_path
                init.reset_registry()
                self.addCleanup(init.reset_registry)
                _, screen = self.interact("\n\n\n\nn\n", [CHAIN])
                explanations = re.findall(
                    r"(?im)^.*(?:現在的情況|目前|now:|currently).*\n"
                    r".*(?:同意後|若同意|if you agree|if accepted).*\n"
                    r".*(?:不同意|拒絕|if you (?:do not|don't) agree|if declined).*", screen)
                self.assertEqual(len(explanations), 4, screen)
                for explanation, job in zip(explanations, (
                    r"測試|test", r"驗收|acceptance", r"規格|品質|code review", r"最後|最終|final review",
                )):
                    self.assertRegex(explanation, "(?i)" + job)
                self.assertNotRegex(screen, r"role_(?:test_writers|acceptance|code_review|final_review)|\[roles\]")

    def test_automatic_role_change_explains_its_consequences_in_three_lines(self):
        for lang in ("zh_TW", "en"):
            with self.subTest(lang=lang):
                with open(self.cfg_path, "w", encoding="utf-8") as f:
                    f.write(f'[init]\nlang = "{lang}"\n[roles]\n')
                os.environ["HERDR_TRACKS_CONFIG"] = self.cfg_path
                init.reset_registry()
                self.addCleanup(init.reset_registry)
                _, screen = self.interact("", ["role-switch"])
                self.assertRegex(
                    screen,
                    r"(?im)^.*(?:現在的情況|目前|now:|currently).*\n"
                    r"(?=.*(?:自動|automatic))(?=.*(?:切換|更換|改由|switch|change)).*(?:同意後|若同意|if you agree|if accepted).*\n"
                    r".*(?:不同意|拒絕|if you (?:do not|don't) agree|if declined).*")

    def test_single_confirmation_shows_and_accepts_the_suggested_roles(self):
        cfg = self.config("[roles]\n")
        res, out = self.interact("\n\n\n\ny\n", [CHAIN])
        self.assertTrue(res["written"])
        self.assertIn("codex,claude", out)
        self.assertEqual(out.count("Apply all?"), 1)
        self.assertEqual(self.state(CHAIN), "done")
        self.assertEqual(roles.load_chain(cfg, self.ws), roles.load_chain(cfg))

    def test_user_can_change_a_role_in_the_same_round(self):
        cfg = self.config("[roles]\n")
        res, _ = self.interact("claude\n\n\nagy\ny\n", [CHAIN])
        self.assertTrue(res["written"])
        chain = roles.load_chain(cfg, self.ws)
        self.assertEqual(chain["test_writers"], ["claude"])
        self.assertEqual(chain["final_review"], "agy")

    def test_declining_writes_nothing(self):
        self.config("[roles]\n")
        for answer in ("\n\n\n\nn\n", "\n\n\n\n\n", "\n\n\n\n"):
            with self.subTest(answer=answer):
                before = snapshot(self.tmp)
                res, _ = self.interact(answer, [CHAIN])
                self.assertFalse(res["written"])
                self.assertEqual(snapshot(self.tmp), before)

    def test_non_tty_and_agent_are_refused_before_writing(self):
        self.config("[roles]\n")
        before = snapshot(self.tmp)
        with self.assertRaises(guided.NotInteractive):
            init.interact_all(self.ws, io.StringIO("\n\n\n\ny\n"), io.StringIO(), home=self.home, only=[CHAIN], env={})
        with self.assertRaises(guided.AgentRefused):
            init.interact_all(self.ws, FakeTTY("\n\n\n\ny\n"), io.StringIO(), home=self.home, only=[CHAIN],
                              env={"HERDR_TRACKS_AGENT": "1"})
        init.run(self.ws, dry_run=False, consent=True, home=self.home, only=[CHAIN])
        self.assertEqual(self.state(CHAIN), "missing")
        self.assertFalse(os.path.exists(os.path.join(self.ws, ".herdr-tracks", "settings")))
        self.assertFalse([k for k in snapshot(self.tmp) if k not in before and "init.json" not in k
                          and not k.endswith(".herdr-tracks")])


class RoleChainRecordTest(Base):
    def test_record_wins_over_defaults(self):
        cfg = self.config('[roles]\ncoding = "codex"\n')
        self.setting("role_test_writers", "claude")
        self.setting("role_final_review", "agy")
        chain = roles.load_chain(cfg, self.ws)
        self.assertEqual((chain["test_writers"], chain["final_review"]), (["claude"], "agy"))
        self.assertEqual(roles.load_chain(cfg)["test_writers"], ["codex", "claude"])

    def test_record_disagreeing_with_an_explicit_config_key_is_a_conflict(self):
        cfg = self.config('[roles]\ntest_writers = ["codex", "claude"]\n')
        for q in self.item(CHAIN).questions:
            self.setting(q.key, guided.default_for(q, self.ws))
        self.assertEqual(self.state(CHAIN), "done")
        self.setting("role_test_writers", "claude")
        self.assertEqual(self.state(CHAIN), "conflict")
        with self.assertRaises(ValueError) as cm:
            roles.load_chain(cfg, self.ws)
        self.assertIn("test_writers", str(cm.exception))

    def test_bad_record_is_refused(self):
        cfg = self.config("[roles]\n")
        self.setting("role_final_review", "gemini")
        self.assertEqual(self.state(CHAIN), "conflict")
        with self.assertRaises(ValueError):
            roles.load_chain(cfg, self.ws)

    def test_vendor_rule_uses_the_record(self):
        cfg = self.config('[roles]\ncoding = "codex"\n')
        self.setting("role_final_review", "codex")
        self.assertEqual([v[0] for v in roles.check_chain_vendor(cfg, self.ws)], ["final_review"])
        self.assertEqual(roles.resolve_all(cfg, self.ws)["chain_vendor_violations"], [["final_review", "coding", "openai"]])


SAME = '[roles]\ncoding = "codex"\nfinal_review = "codex"\n'


class OverrideScreenTest(Base):
    def setUp(self):
        super().setUp()
        with open(self.cfg_path, "w", encoding="utf-8") as f:
            f.write(SAME.replace("codex", "claude"))
        os.environ["HERDR_TRACKS_CONFIG"] = self.cfg_path
        init.reset_registry()
        self.addCleanup(init.reset_registry)
        for q in self.item(CHAIN).questions:
            self.setting(q.key, guided.default_for(q, self.ws))

    draft ={"HERDR_TRACKS_SAME_VENDOR_REASON_DRAFT": "其他工具本週額度已用完"}

    def test_combined_grant_marks_high_risk_before_the_only_confirmation(self):
        from init_helpers import FakeItem

        image = FakeItem("sandbox-image")
        risky = init.Item(image.name, 1, image.check, "建置映像？", image.apply,
                          explicit_consent=True, interactive_only=True)
        registry = [FakeItem("alpha").item(), risky]
        prompt = "確認安裝並委託升級？"

        def screen_for(reply):
            out = io.StringIO()
            try:
                init.interact_all(self.ws, FakeTTY(reply), out, home=self.home,
                                  registry=registry, env={}, grant_prompt=prompt)
            except init.InitError:
                if reply == "yes\n":
                    raise
            return out.getvalue()

        for reply in ("no\n", "\n", "y\n", "yes\n"):
            with self.subTest(reply=reply):
                screen = screen_for(reply)
                self.assertEqual(screen.count(prompt), 1, screen)
                self.assertNotRegex(screen, r"單獨確認|建置映像？|全部套用？|\[y/N\]")
                before, after = screen.split(prompt)
                pending = screen_for("").split(prompt)[0]
                for name in ("alpha", "sandbox-image"):
                    self.assertIn(name, before)
                    self.assertEqual(name in pending, reply != "yes\n", pending)
                    self.assertEqual(bool(re.search(rf"{name} .*已寫入", after)), reply == "yes\n", after)
                self.assertRegex(before, r"sandbox-image.*高風險|高風險.*sandbox-image")

    def test_situation_limits_the_gap_to_the_affected_job(self):
        for lang in ("zh_TW", "en"):
            for tests_only in (False, True):
                with self.subTest(lang=lang, tests_only=tests_only):
                    final = "codex" if tests_only else "claude"
                    writers = '["claude"]' if tests_only else '["codex", "claude"]'
                    with open(self.cfg_path, "w", encoding="utf-8") as f:
                        f.write(f'[init]\nlang = "{lang}"\n[roles]\ncoding = "claude"\n'
                                f'code_review = "codex"\nfinal_review = "{final}"\ntest_writers = {writers}\n')
                    init.reset_registry()
                    for q in self.item(CHAIN).questions:
                        self.setting(q.key, guided.default_for(q, self.ws))
                    _, screen = self.interact("", [OVERRIDE])
                    situation = next((line for line in screen.splitlines()
                                      if "claude" in line.lower() and self.tmp not in line), "")
                    self.assertRegex(situation, r"(?i)寫程式|開發|撰寫程式|code")
                    self.assertRegex(situation, r"(?i)測試|tests" if tests_only else r"(?i)最後審查|最後把關|final review")
                    self.assertNotRegex(situation, r"(?i)沒有另一家的工具把關|no tool from another company checking the work")

    def test_agent_draft_is_visible_before_terminal_consent(self):
        _, screen = self.interact("", [OVERRIDE], self.draft)
        self.assertIn("其他工具本週額度已用完", screen)
        self.assertRegex(screen, r"(?i)agent.{0,20}草稿|草稿.{0,20}agent")
        self.assertRegex(screen, r"改寫|修改|編輯|另輸入")
        self.assertRegex(
            screen,
            r"(?i)(?=[^\n]*claude)(?=[^\n]*(?:寫程式|開發|撰寫程式))[^\n]*(?:審查|把關|審核)[^\n]*\n"
            r"[^\n]*(?:同意|允許)[^\n]*(?:記錄|儲存|寫入|允許|放行|繼續)[^\n]*\n"
            r"[^\n]*(?:不同意|拒絕)[^\n]*(?:不會|無法|不能|停止|需|改|取消)",
        )
        self.assertNotRegex(screen, r"final_review|≠|指紋|sha256|同廠牌|廠牌分離|角色組|\[roles\]|allow_same_vendor")
        self.assertIn("沒有寫入", screen)

    def test_one_y_accepts_the_displayed_draft(self):
        _, screen = self.interact("y\n", [OVERRIDE], self.draft)
        self.assertIn("其他工具本週額度已用完", screen)
        self.assertNotIn("沒有寫入", screen)
        self.assertRegex(screen, r"(?:已確認|已寫入|已記錄|已儲存|已允許|完成).*其他工具本週額度已用完")


    def test_install_and_delegation_share_one_confirmation_with_the_draft(self):
        out = io.StringIO()
        prompt = "確認安裝並委託升級？"
        try:
            init.interact_all(self.ws, FakeTTY("n\n"), out, home=self.home,
                              only=["trust", OVERRIDE], env=self.draft, grant_prompt=prompt)
        except init.InitError:
            pass
        screen = out.getvalue()
        self.assertEqual(screen.count(prompt), 1, screen)
        self.assertIn("其他工具本週額度已用完", screen.split(prompt)[0])
        self.assertNotRegex(screen, r"全部套用？|\[y/N\]|必須親手輸入")


    def test_explains_the_choice_in_three_plain_lines(self):
        _, screen = self.interact(f"{REASON}\nn\n", [OVERRIDE])
        self.assertRegex(
            screen,
            r"(?i)(?=[^\n]*claude)(?=[^\n]*(?:寫程式|開發|撰寫程式))[^\n]*(?:審查|把關|審核)[^\n]*\n"
            r"[^\n]*(?:同意|允許)[^\n]*(?:記錄|儲存|寫入|允許|放行|繼續)[^\n]*\n"
            r"[^\n]*(?:不同意|拒絕)[^\n]*(?:不會|無法|不能|停止|需|改|取消)",
        )
        self.assertNotRegex(screen, r"final_review|≠|指紋|同廠牌|廠牌分離|角色組|\[roles\]|allow_same_vendor")

    def configure(self, extra="", lang="zh_TW"):
        with open(self.cfg_path, "w", encoding="utf-8") as f:
            f.write(f'[init]\nlang = "{lang}"\n' + SAME.replace("codex", "claude") + extra)
        init.reset_registry()
        for q in self.item(CHAIN).questions:
            self.setting(q.key, guided.default_for(q, self.ws))

    def test_situation_names_exactly_the_shared_jobs(self):
        for extra, writes_tests in (("", False), ('test_writers = ["claude"]\n', True)):
            with self.subTest(extra=extra):
                self.configure(extra)
                _, screen = self.interact("", [OVERRIDE])
                lines = [ln for ln in screen.splitlines()
                         if re.search(r"(?i)claude", ln) and re.search(r"寫程式|開發|撰寫程式", ln)]
                self.assertTrue(lines, screen)
                self.assertRegex(lines[0], r"審查|把關|審核")
                self.assertEqual("測試" in lines[0], writes_tests, lines[0])

    def test_no_reply_path_shows_internal_terms(self):
        for lang in ("zh_TW", "en"):
            for reply in ("y\n", f"{REASON}\nn\n"):
                with self.subTest(lang=lang, reply=reply):
                    self.configure(lang=lang)
                    _, screen = self.interact(reply, [OVERRIDE])
                    self.assertNotRegex(screen, r"(?i)final_review|≠|指紋|fingerprint|sha256|\[roles\]")

    def test_typed_reason_replaces_the_draft(self):
        _, screen = self.interact("改用自己寫的說明\ny\n", [OVERRIDE], self.draft)
        shown, _, result = screen.rpartition("其他工具本週額度已用完")
        self.assertTrue(shown, screen)
        self.assertRegex(result, r"(?:已確認|已寫入|已記錄|已儲存|已允許|完成).*改用自己寫的說明")

    def draft_is_pending(self):
        _, screen = self.interact("", [OVERRIDE], self.draft)
        return "其他工具本週額度已用完" in screen and "草稿" in screen

    def test_draft_stays_pending_until_confirmed_in_a_terminal(self):
        self.assertTrue(self.draft_is_pending())
        with self.assertRaises(guided.NotInteractive):
            init.interact_all(self.ws, io.StringIO("y\n"), io.StringIO(), home=self.home, only=[OVERRIDE],
                              env=self.draft)
        self.assertTrue(self.draft_is_pending())
        with self.assertRaises(guided.AgentRefused):
            self.interact("y\n", [OVERRIDE], {**self.draft, "HERDR_TRACKS_AGENT": "1"})
        self.assertTrue(self.draft_is_pending())
        with mock.patch.dict(os.environ, self.draft):
            init.run(self.ws, dry_run=False, consent=True, home=self.home, only=[OVERRIDE])
        self.assertTrue(self.draft_is_pending())
        for reply in ("\n", "n\n"):
            self.interact(reply, [OVERRIDE], self.draft)
            self.assertTrue(self.draft_is_pending(), reply)
        self.interact("y\n", [OVERRIDE], self.draft)
        self.assertFalse(self.draft_is_pending())


class OverrideItemTest(Base):
    def answer_chain(self):
        for q in self.item(CHAIN).questions:
            self.setting(q.key, guided.default_for(q, self.ws))

    def record(self):
        with open(os.path.join(self.ws, ".herdr-tracks", "settings", "allow_same_vendor.json"), encoding="utf-8") as f:
            return json.loads(json.load(f)["value"])

    def test_done_when_nothing_is_violated(self):
        self.assertEqual(self.state(OVERRIDE), "done")
        self.config('[roles]\ncoding = "codex"\n')
        self.answer_chain()
        self.assertEqual(self.state(OVERRIDE), "done")

    def test_violation_without_record_asks_for_typed_consent(self):
        self.config(SAME)
        self.answer_chain()
        self.assertEqual(self.state(OVERRIDE), "missing")
        self.assertTrue(self.item(OVERRIDE).explicit_consent)
        self.assertIn("final_review≠coding", init.evaluate(self.item(OVERRIDE), init.Context(self.ws, self.home)).detail)

    def test_waits_until_the_role_chain_is_answered(self):
        self.config(SAME)
        self.assertEqual(self.state(OVERRIDE), "done")
        res, _ = self.interact(f"{REASON}\ny\n", [OVERRIDE])
        self.assertFalse(os.path.exists(os.path.join(self.ws, ".herdr-tracks", "settings", "allow_same_vendor.json")))

    def test_config_flag_is_a_conflict(self):
        for flag in ("true", "false", '"yes"'):
            with self.subTest(flag=flag):
                self.config(SAME + f"allow_same_vendor = {flag}\n")
                self.assertEqual(self.state(OVERRIDE), "conflict")

    def test_reason_is_typed_only_and_the_record_names_what_is_waived(self):
        cfg = self.config(SAME)
        self.answer_chain()
        res, out = self.interact(f"\ny\n{REASON}\ny\n", [OVERRIDE])
        self.assertTrue(res["written"], out)
        self.assertEqual(self.state(OVERRIDE), "done")
        rec = self.record()
        self.assertEqual(rec["waive"], ["final_review≠coding"])
        self.assertEqual(rec["reason"], REASON)
        self.assertEqual(roles.same_vendor_override(cfg, self.ws), REASON)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(roles.main([self.cfg_path, "--ws", self.ws]), 0)

    def listed(self, extra):
        self.config(SAME + extra)
        self.answer_chain()
        res, out = self.interact(f"{REASON}\ny\n", [OVERRIDE])
        self.assertTrue(res["written"], out)
        before, prompt, _ = out.partition("Apply all?")
        self.assertTrue(prompt, out)
        _, header, summary = before.rpartition("Will write:")
        self.assertTrue(header, before)
        self.assertIn(REASON, summary)
        return self.record()["waive"]

    def test_single_confirmation_records_the_one_rule_as_waived(self):
        self.assertEqual(self.listed(""), ["final_review≠coding"])

    def test_single_confirmation_records_every_rule_as_waived(self):
        self.assertEqual(self.listed('test_writers = ["codex"]\n'), ["final_review≠coding", "test_writers≠coding"])

    def test_record_stops_covering_after_the_config_changes(self):
        self.config(SAME)
        self.answer_chain()
        self.interact(f"{REASON}\ny\n", [OVERRIDE])
        cfg = self.config(SAME + 'review = "codex"\n')
        self.assertEqual(self.state(OVERRIDE), "conflict")
        with self.assertRaises(ValueError):
            roles.same_vendor_override(cfg, self.ws)

    def test_agent_re_adding_the_flag_after_the_user_removed_it_is_refused(self):
        self.config(SAME)
        self.answer_chain()
        self.interact(f"{REASON}\ny\n", [OVERRIDE])
        cfg = self.config(SAME + "allow_same_vendor = true\n")
        with self.assertRaises(ValueError):
            roles.same_vendor_override(cfg, self.ws)
        self.assertEqual(self.state(OVERRIDE), "conflict")

    def test_damaged_record_is_a_conflict(self):
        self.config(SAME)
        self.answer_chain()
        self.setting("allow_same_vendor", "  ")
        self.assertEqual(self.state(OVERRIDE), "conflict")

    def test_enter_or_y_alone_never_consents(self):
        self.config(SAME)
        self.answer_chain()
        before = snapshot(self.tmp)
        res, _ = self.interact("\ny\nyes\n", [OVERRIDE])
        self.assertFalse(res["written"])
        self.assertEqual(snapshot(self.tmp), before)

    def test_non_tty_agent_and_flags_never_write(self):
        self.config(SAME)
        self.answer_chain()
        with self.assertRaises(guided.NotInteractive):
            init.interact_all(self.ws, io.StringIO(f"{REASON}\ny\n"), io.StringIO(), home=self.home, only=[OVERRIDE], env={})
        with self.assertRaises(guided.AgentRefused):
            init.interact_all(self.ws, FakeTTY(f"{REASON}\ny\n"), io.StringIO(), home=self.home, only=[OVERRIDE],
                              env={"HERDR_TRACKS_AGENT": "1"})
        init.run(self.ws, dry_run=False, consent=True, home=self.home, only=[OVERRIDE])
        self.assertEqual(self.state(OVERRIDE), "missing")
        self.assertFalse(os.path.exists(os.path.join(self.ws, ".herdr-tracks", "settings", "allow_same_vendor.json")))


if __name__ == "__main__":
    unittest.main()
