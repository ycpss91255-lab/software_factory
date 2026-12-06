"""init item sandbox-image (#281): check (done/missing/conflict, idempotent), build only after interactive consent, version contract, docs.
Enforcement: the item is interactive-only (init.run never applies it without apply_only from interact; apply itself re-checks consent, the interactive marker and the agent environment).
Bypass tests: no TTY, agent environment, --apply --yes flags, run(consent=True), direct apply, a decline; all expect no build and a stated reason.
Not catchable here: the network and duration of a real build."""
import io
import json
import os
import unittest
from unittest import mock

import _paths  # noqa: F401
import dockerenv
import guided
import init_contract
import sandbox_image as si
from fake_docker import FakeDocker, NoRealProcess
from image_helpers import Fetcher, fake_versions, read as read_text
from init_helpers import WsCase, complete_marker, init, snapshot
from sandbox_helpers import DOCKERFILE

NAME = "sandbox-image"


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
        for k in ("HERDR_TRACKS_CONFIG", "HERDR_TRACKS_AGENT", "DOCKER_HOST"):
            os.environ.pop(k, None)
        src = os.path.join(self.ws, "src")
        os.makedirs(src)
        with open(os.path.join(src, "Dockerfile"), "w", encoding="utf-8") as f:
            f.write(DOCKERFILE)
        self.fake = FakeDocker(agent_image="absent")
        self.fetch = Fetcher()
        for p in (mock.patch.object(dockerenv, "default_run", self.fake), mock.patch.object(si, "default_fetch", self.fetch),
                  mock.patch.object(si, "load_versions", lambda path=None: fake_versions())):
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

    def ctx(self, **kw):
        return init.Context(self.ws, self.home, **kw)

    def state(self):
        return init.evaluate(self.item(), self.ctx())

    def interact(self, text, env=None):
        out = io.StringIO()
        res = init.interact(self.ws, FakeTTY(text), out, home=self.home, registry=[self.item()], env={} if env is None else env)
        return res, out.getvalue()

    def nothing_built(self):
        self.assertEqual(self.fake.builds(), [])
        self.assertEqual(self.fetch.urls, [])


class RegistryTest(Base):
    def test_registered_after_sandbox_consent_with_a_contract_version(self):
        names = [i.name for i in init.items()]
        self.assertEqual(names.index(NAME), names.index("sandbox-consent") + 1)
        self.assertEqual(init_contract.REQUIRED_ITEMS[NAME], 1)
        self.assertEqual(self.item().version, 1)
        self.assertTrue(self.item().interactive_only)

    def test_skill_version_is_bumped_for_the_new_required_item(self):
        self.assertGreaterEqual(init_contract.compare_versions(init_contract.skill_version(), "0.3.0"), 0)


class CheckTest(Base):
    def test_no_config_or_not_enabled_is_done_without_docker(self):
        self.assertEqual(self.state().state, "done")
        self.config("[sandbox]\nenabled = false\n")
        self.assertEqual(self.state().state, "done")
        self.assertEqual(self.fake.calls, [])

    def test_no_devel_dockerfile_is_done_as_not_applicable_and_calls_no_docker(self):
        self.enabled()
        os.remove(os.path.join(self.ws, "src", "Dockerfile"))
        st = self.state()
        self.assertEqual(st.state, "done")
        self.assertIn("not applicable", st.detail)
        self.assertEqual(self.fake.calls, [])

    def test_missing_and_outdated_are_missing_and_never_build_on_check(self):
        self.enabled()
        for mode in ("absent", "outdated"):
            with self.subTest(mode):
                self.fake.agent_image = mode
                self.assertEqual(self.state().state, "missing")
        self.nothing_built()

    def test_matching_image_is_done_and_check_is_idempotent(self):
        self.enabled()
        self.fake.agent_image = "ok"
        before = snapshot(self.tmp)
        self.assertEqual([self.state().state, self.state().state], ["done", "done"])
        self.assertEqual(snapshot(self.tmp), before)

    def test_wrong_labels_or_unreachable_docker_or_bad_config_is_conflict(self):
        self.enabled()
        for mode in ("issue-label", "no-shared"):
            self.fake.agent_image = mode
            self.assertEqual(self.state().state, "conflict", mode)
        self.fake.agent_image, self.fake.reachable, self.fake.missing_binary = "ok", True, True
        self.assertEqual(self.state().state, "conflict")
        self.config("[sandbox]\nbogus = 1\n")
        self.assertEqual(self.state().state, "conflict")


class InteractiveBuildTest(Base):
    def setUp(self):
        super().setUp()
        self.enabled()

    def test_consent_in_interactive_mode_builds_once_and_ends_done(self):
        res, out = self.interact("y\ny\n")
        self.assertEqual(len(self.fake.builds()), 1)
        self.assertEqual(res["plan"]["items"][0]["state"], "done")
        self.assertEqual(res["code"], 0)
        self.assertIn("herdr-tracks.shared=1", self.fake.builds()[0])

    def test_second_run_is_idempotent_and_does_not_rebuild(self):
        self.interact("y\ny\n")
        res, _ = self.interact("y\ny\n")
        self.assertEqual(len(self.fake.builds()), 1)
        self.assertEqual(res["plan"]["items"][0]["state"], "done")

    def test_decline_or_skip_does_not_build(self):
        for text in ("n\n", "s\n", "y\nn\n", ""):
            with self.subTest(text):
                self.interact(text)
        self.nothing_built()

    def test_enter_alone_is_not_consent_to_build(self):
        res, _ = self.interact("\n\n")
        self.nothing_built()
        self.assertTrue(self.item().explicit_consent)

    def test_an_outdated_image_is_not_rebuilt_automatically_only_after_consent(self):
        self.fake.agent_image = "outdated"
        self.assertEqual(self.state().state, "missing")
        init.run(self.ws, dry_run=False, consent=True, home=self.home, only=[NAME])
        self.nothing_built()
        self.interact("y\ny\n")
        self.assertEqual(len(self.fake.builds()), 1)

    def test_image_with_a_wrong_label_after_build_is_reported_failed_not_done(self):
        self.fake.inject_labels = {si.LABEL_ISSUE: "5"}
        res, _ = self.interact("y\ny\n")
        self.assertEqual(res["code"], 1)
        self.assertNotEqual(res["plan"]["items"][0]["state"], "done")


class BypassTest(Base):
    def setUp(self):
        super().setUp()
        self.enabled()

    def test_flags_apply_yes_do_not_build_and_say_why(self):
        out = io.StringIO()
        with mock.patch("sys.stdout", new=out):
            rc = init.main(["--ws", self.ws, "--home", self.home, "--only", NAME, "--apply", "--yes", "--json"])
        self.nothing_built()
        row = json.loads(out.getvalue())["items"][0]
        self.assertEqual(row["state"], "missing")
        self.assertEqual(row["action"], "refused")
        self.assertIn("interactive", row["detail"])
        self.assertEqual(rc, 0)

    def test_run_with_consent_true_but_no_apply_only_does_not_build(self):
        plan = init.run(self.ws, dry_run=False, consent=True, home=self.home, only=[NAME])
        self.nothing_built()
        self.assertEqual(plan["items"][0]["action"], "refused")

    def test_agent_environment_refuses_flags_and_interaction(self):
        with mock.patch.dict(os.environ, {"HERDR_TRACKS_AGENT": "builder"}), mock.patch("sys.stderr", new=io.StringIO()):
            self.assertEqual(init.main(["--ws", self.ws, "--home", self.home, "--only", NAME, "--apply", "--yes"]), 2)
        with self.assertRaises(guided.AgentRefused):
            self.interact("y\ny\n", env={"HERDR_TRACKS_AGENT": "builder"})
        self.nothing_built()

    def test_non_tty_is_refused(self):
        with self.assertRaises(guided.NotInteractive):
            init.interact(self.ws, io.StringIO("y\ny\n"), io.StringIO(), home=self.home, registry=[self.item()], env={})
        self.nothing_built()

    def test_apply_called_directly_refuses_without_interactive_consent_or_in_an_agent_environment(self):
        for ctx in (self.ctx(consent=True), self.ctx(consent=None, options={"interactive": True}),
                    self.ctx(consent=True, options={"interactive": "yes"})):
            with self.assertRaises(init.InitError):
                self.item().apply(ctx)
        with mock.patch.dict(os.environ, {"HERDR_TRACKS_AGENT": "builder"}), self.assertRaises(init.InitError):
            self.item().apply(self.ctx(consent=True, options={"interactive": True}))
        self.nothing_built()

    def test_not_applicable_never_builds_even_with_consent(self):
        os.remove(os.path.join(self.ws, "src", "Dockerfile"))
        with self.assertRaises(init.InitError):
            self.item().apply(self.ctx(consent=True, options={"interactive": True}))
        self.nothing_built()


class DocsTest(unittest.TestCase):
    def test_init_settings_documents_the_item(self):
        root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
        text = read_text(os.path.join(root, "..", ".agents", "skills", "tdd-workflow-init", "references", "init-settings.md"))
        sec = text.split("## 沙箱映像 sandbox-image（#281）", 1)[1].split("\n## ", 1)[0]
        for word in ("sandbox-image", "versions.toml", "herdr-tracks.shared=1", "不隨 issue 清理", "不刪映像", "互動模式", "--apply --yes",
                     "不適用", "0.3.0", "base_image", "Dockerfile.agent", "規則", "版本更新", "agent-image"):
            self.assertIn(word, sec, word)
        self.assertNotIn("herdr-tracks.issue=<n> 的映像", sec)


if __name__ == "__main__":
    unittest.main()
