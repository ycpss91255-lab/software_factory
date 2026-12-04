"""init 項目 sandbox-consent（#280）：非 rootless docker 的同意只能由使用者在 init 互動模式（TTY）輸入並寫入。
強制方式：項目是引導式題目項目（init.run 與 --apply --yes 都不會替它寫入，apply 永遠拒絕）；同意詞必須親手輸入（Enter、y 都不算，沒有預設值）；
agent 環境與非 TTY 輸入先於任何讀寫就被拒絕；政策 deny agent 對 <ws>/.herdr-tracks 的寫入。
繞過測試：旗標、agent 環境、非 TTY、Enter、y、預設值、手改記錄格式（見 test_sandbox_consent、test_sandbox_preflight）。
項目的 check 不呼叫 docker 的情況：沒有設定檔、沒啟用、rootless；啟用且 root daemon 才需要記錄。"""
import io
import json
import os
import unittest
from unittest import mock

from init_helpers import WsCase, complete_marker, init, snapshot
from fake_docker import FakeDocker, NoRealProcess
from sandbox_helpers import valid_value, write_consent

import dockerenv
import guided
import init_contract
import policy
import sandbox
import use_check

NAME = "sandbox-consent"


class FakeTTY(io.StringIO):
    def isatty(self):
        return True


class Base(NoRealProcess, WsCase):
    def setUp(self):
        super().setUp()
        self.block_processes()
        self.cfg_path = os.path.join(self.tmp, "c.toml")
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("HERDR_TRACKS_CONFIG", None)
        os.environ.pop("HERDR_TRACKS_AGENT", None)
        os.environ.pop("DOCKER_HOST", None)           # 指紋綁 DOCKER_HOST，固定成沒設定才有確定的期望值
        self.fake = FakeDocker(rootless=False)
        p = mock.patch.object(dockerenv, "default_run", self.fake)
        p.start()
        self.addCleanup(p.stop)

    def config(self, text):
        with open(self.cfg_path, "w", encoding="utf-8") as f:
            f.write('[init]\nlang = "en"\n' + text)       # 斷言是英文訊息：測試自己的設定檔也指定 lang = "en"（#298）
        p = mock.patch.dict(os.environ, {"HERDR_TRACKS_CONFIG": self.cfg_path})
        p.start()
        self.addCleanup(p.stop)

    def enabled(self):
        self.config('[sandbox]\nenabled = true\nbase_image = "proj:devel"\n')

    def item(self):
        return [i for i in init.items() if i.name == NAME][0]

    def ctx(self):
        return init.Context(self.ws, self.home)

    def record(self):
        return os.path.exists(sandbox.consent_path(self.ws))

    def interact(self, text, env=None, only=True):
        out = io.StringIO()
        res = init.interact(self.ws, FakeTTY(text), out, home=self.home, registry=[self.item()] if only else None,
                            env={} if env is None else env)
        return res, out.getvalue()


class RegistryTest(Base):
    def test_item_is_registered_with_a_version_from_the_contract(self):
        it = self.item()
        self.assertEqual(it.version, init_contract.REQUIRED_ITEMS[NAME])
        self.assertEqual(it.version, 1)

    def test_item_is_a_guided_question_with_no_default_so_enter_is_not_consent(self):
        it = self.item()
        self.assertEqual(len(it.questions), 1)
        q = it.questions[0]
        self.assertEqual(q.key, sandbox.CONSENT_KEY)
        self.assertIsNone(q.default)
        self.assertIsNone(guided.default_for(q, self.ws))
        self.assertIn(sandbox.PHRASE, q.help + q.prompt)
        self.assertIn("root", q.prompt + q.help)

    def test_apply_always_refuses_so_nothing_but_the_tty_can_write_the_record(self):
        with self.assertRaises(init.InitError):
            self.item().apply(init.Context(self.ws, self.home, True))
        self.assertFalse(self.record())


class CheckTest(Base):
    def test_not_applicable_is_done_without_calling_docker(self):
        for label, setup in (("沒有設定檔", lambda: None), ("沒有 [sandbox]", lambda: self.config('[forge]\nrepo = "o/r"\n')),
                             ("enabled=false", lambda: self.config("[sandbox]\nenabled = false\n"))):
            with self.subTest(label):
                setup()
                st = init.evaluate(self.item(), self.ctx())
                self.assertEqual(st.state, "done", st.detail)
                self.assertEqual(self.fake.calls, [])

    def test_rootless_is_done(self):
        self.enabled()
        self.fake.rootless = True
        self.assertEqual(init.evaluate(self.item(), self.ctx()).state, "done")

    def test_root_daemon_without_record_is_missing_and_a_valid_record_is_done(self):
        self.enabled()
        self.assertEqual(init.evaluate(self.item(), self.ctx()).state, "missing")
        write_consent(self.ws, valid_value())
        self.assertEqual(init.evaluate(self.item(), self.ctx()).state, "done")

    def test_record_for_another_daemon_or_tampered_is_conflict_with_the_removal_hint(self):
        self.enabled()
        for label, kw in (("別的 daemon", dict(value=valid_value(ident="OTHER"))), ("格式被動過", dict(value=valid_value(), extra="x"))):
            with self.subTest(label):
                write_consent(self.ws, **kw)
                st = init.evaluate(self.item(), self.ctx())
                self.assertEqual(st.state, "conflict")
                self.assertIn(sandbox.consent_path(self.ws), st.detail)
                self.assertIn("delete", st.detail)

    def test_unreachable_docker_or_invalid_config_is_conflict_not_done(self):
        self.enabled()
        self.fake.reachable = False
        self.assertEqual(init.evaluate(self.item(), self.ctx()).state, "conflict")
        self.config('[sandbox]\nenabled = true\nbase_image = "x:y"\nmemory = "4g"\n')
        st = init.evaluate(self.item(), self.ctx())
        self.assertEqual(st.state, "conflict")
        self.assertIn("memory", st.detail)

    def test_unreadable_config_file_is_conflict(self):
        with mock.patch.dict(os.environ, {"HERDR_TRACKS_CONFIG": os.path.join(self.tmp, "missing.toml")}):
            self.assertEqual(init.evaluate(self.item(), self.ctx()).state, "conflict")


class InteractiveConsentTest(Base):
    def setUp(self):
        super().setUp()
        self.enabled()

    def test_typing_the_phrase_and_confirming_writes_the_record_and_marks_done(self):
        res, out = self.interact(sandbox.PHRASE + "\ny\n")
        self.assertTrue(res["written"])
        self.assertEqual(res["code"], 0)
        state, _, value = sandbox.read_consent(self.ws)
        self.assertEqual((state, value), ("ok", valid_value()))
        self.assertIn(sandbox.consent_path(self.ws), out)                 # 預覽顯示寫入位置
        with open(init.marker_path(self.ws), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["items"][NAME]["state"], "done")
        self.assertEqual(init.evaluate(self.item(), self.ctx()).state, "done")

    def test_only_the_phrase_counts_enter_and_yes_do_not(self):
        for typed in ("\n\n", "y\ny\n", "yes\nyes\n", "同意\n", "agree\n", "AGREE-NON-ROOTLESS\n", " \n"):
            with self.subTest(typed):
                before = snapshot(self.tmp)
                res, out = self.interact(typed)
                self.assertFalse(res["written"])
                self.assertFalse(self.record())
                self.assertEqual(snapshot(self.tmp), before)
                self.assertEqual(res["code"], 3)

    def test_declining_the_final_confirmation_writes_nothing(self):
        res, _ = self.interact(sandbox.PHRASE + "\nn\n")
        self.assertFalse(res["written"] or self.record())

    def test_skipping_leaves_it_missing(self):
        res, _ = self.interact("/skip\n")
        self.assertEqual(res["skipped"], [NAME])
        self.assertFalse(self.record())

    def test_rootless_cannot_be_consented(self):
        self.fake.rootless = True
        res, _ = self.interact(sandbox.PHRASE + "\ny\n")
        self.assertFalse(self.record())

    def test_agent_environment_is_refused_before_anything_is_read_or_written(self):
        before = snapshot(self.tmp)
        self.fake.calls.clear()
        with self.assertRaises(guided.AgentRefused):
            self.interact(sandbox.PHRASE + "\ny\n", env={"HERDR_TRACKS_AGENT": "builder"})
        with self.assertRaises(guided.AgentRefused):
            guided.session(self.ws, FakeTTY(sandbox.PHRASE + "\ny\n"), io.StringIO(), home=self.home, items=[self.item()],
                           env={"HERDR_TRACKS_AGENT": "1"})
        self.assertFalse(self.record())
        self.assertEqual(snapshot(self.tmp), before)
        self.assertEqual(self.fake.calls, [])

    def test_non_tty_input_is_refused(self):
        for runner in (lambda: init.interact(self.ws, io.StringIO(sandbox.PHRASE + "\ny\n"), io.StringIO(), home=self.home,
                                             registry=[self.item()], env={}),
                       lambda: guided.session(self.ws, io.StringIO(sandbox.PHRASE + "\ny\n"), io.StringIO(), home=self.home,
                                              items=[self.item()], env={})):
            with self.assertRaises(guided.NotInteractive):
                runner()
        self.assertFalse(self.record())


class FlagBypassTest(Base):
    def setUp(self):
        super().setUp()
        self.enabled()

    def test_run_with_consent_true_never_writes_the_record(self):
        plan = init.run(self.ws, dry_run=False, consent=True, home=self.home, only=[NAME])
        self.assertFalse(self.record())
        self.assertEqual([r["action"] for r in plan["items"]], ["ask"])
        self.assertEqual(plan["items"][0]["state"], "missing")

    def test_apply_yes_flags_do_not_write_it_either(self):
        with mock.patch.dict(os.environ, {"HERDR_TRACKS_AGENT": ""}), mock.patch("sys.stdout", new=io.StringIO()):
            rc = init.main(["--ws", self.ws, "--home", self.home, "--only", NAME, "--apply", "--yes"])
        self.assertFalse(self.record())
        self.assertEqual(rc, 0)          # 沒有寫入失敗；項目仍是 missing，要由使用者互動回答

    def test_agent_environment_refuses_the_flags(self):
        with mock.patch.dict(os.environ, {"HERDR_TRACKS_AGENT": "builder"}), mock.patch("sys.stderr", new=io.StringIO()):
            rc = init.main(["--ws", self.ws, "--home", self.home, "--only", NAME, "--apply", "--yes"])
        self.assertEqual(rc, 2)
        self.assertFalse(self.record())

    def test_without_tty_only_lists_the_pending_question(self):
        out = io.StringIO()
        with mock.patch("sys.stdout", new=out):
            rc = init.main(["--ws", self.ws, "--home", self.home, "--only", NAME, "--json"])
        self.assertEqual(rc, 3)
        pending = json.loads(out.getvalue())["pending"]
        self.assertEqual([p["id"] for p in pending], ["sandbox-rootless-consent"])
        self.assertIsNone(pending[0]["default"])
        self.assertFalse(self.record())


class PolicyTest(unittest.TestCase):
    """agent 環境不得寫入記錄：政策 deny 對 <ws>/.herdr-tracks 的寫入（路徑與寫入類指令），每個角色都一樣。"""
    CTX = {"worktree": "/w/demo_ws/worktree/7/x", "box": "/w/demo_ws/.box", "ws": "/w/demo_ws", "skill": "/w/skill", "config_dir": "/w/cfg"}
    REC = "/w/demo_ws/.herdr-tracks/settings/sandbox_rootless_consent.json"
    ROLES = ("coordinator", "admin", "lead", "supervisor", "builder", "tester", "reviewer", "researcher")

    def test_path_and_commands_are_denied(self):
        pol = policy.load()
        self.assertEqual(policy.decide_path(pol, self.REC, "write", self.CTX)[0], "deny")
        cmds = [f"echo '{{}}' > {self.REC}", f"cp /tmp/x.json {self.REC}", f"tee {self.REC}", f"rm {self.REC}", f"touch {self.REC}",
                f"mv /tmp/x {self.REC}", "mkdir -p /w/demo_ws/.herdr-tracks/settings"]
        for role in self.ROLES:
            for cmd in cmds:
                with self.subTest(role=role, cmd=cmd):
                    self.assertEqual(policy.decide_command(pol, role, cmd, self.CTX, self.CTX["worktree"])[0], "deny")


class ContractTest(Base):
    def test_required_items_and_version_bump(self):
        self.assertEqual(init_contract.REQUIRED_ITEMS[NAME], 1)
        self.assertGreaterEqual(init_contract.compare_versions(init_contract.skill_version(), "0.3.0"), 0)

    def test_use_precheck_blocks_a_marker_without_the_item_and_passes_a_complete_one(self):
        complete_marker(self.ws, drop=[NAME])
        res = use_check.check(self.ws)
        self.assertTrue(res["blocked"])
        self.assertEqual(res["missing"], [NAME])
        complete_marker(self.ws)
        self.assertFalse(use_check.check(self.ws)["blocked"])

    def test_use_precheck_blocks_when_the_item_is_not_done_or_too_old(self):
        for kw in (dict(states={NAME: "missing"}), dict(states={NAME: "conflict"})):
            complete_marker(self.ws, **kw)
            self.assertTrue(use_check.check(self.ws)["blocked"], kw)

    def test_old_marker_from_the_previous_skill_version_warns_by_default_and_blocks_when_configured(self):
        complete_marker(self.ws, skill_version="0.1.0")
        self.assertFalse(use_check.check(self.ws, "warn")["blocked"])
        self.assertTrue(use_check.check(self.ws, "warn")["outdated"])
        self.assertTrue(use_check.check(self.ws, "block")["blocked"])


if __name__ == "__main__":
    unittest.main()
