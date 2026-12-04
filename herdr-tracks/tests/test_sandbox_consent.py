"""rootless 同意記錄（#280）：格式、與 docker 設定綁定、答案驗證。
硬規則：非 rootless 的同意由程式讀記錄檢查，記錄只能由 init 互動模式寫入。
這裡驗證「讀」的那一半（無記錄、格式被動過、daemon 不符、符號連結都被擋，並說明原因）；
「寫」只能經 TTY 的那一半見 test_init_sandbox。限制：同一個使用者身分、完全照格式偽造的檔案，程式分辨不出來，
靠 agent 環境的政策（deny_write .herdr-tracks）與日後的容器隔離（#154）擋；與既有的偽 TTY 限制同級。"""
import json
import os
import unittest

from sandbox_helpers import SandboxCase, info_json, sandbox, valid_value, write_consent


def info(**kw):
    return json.loads(info_json(rootless=False, **kw))


class ReadConsentTest(SandboxCase):
    def test_path_is_the_guided_settings_file(self):
        self.assertEqual(sandbox.consent_path(self.ws), os.path.join(self.ws, ".herdr-tracks", "settings", "sandbox_rootless_consent.json"))

    def test_absent_ok_and_problem_reasons(self):
        why = sandbox.consent_problem(self.ws, info(), {})
        self.assertIn("No consent record", why)
        write_consent(self.ws, valid_value())
        self.assertIsNone(sandbox.consent_problem(self.ws, info(), {}))
        self.assertIn("does not match", sandbox.consent_problem(self.ws, info(ident="OTHER"), {}))

    def test_state_names(self):
        self.assertEqual(sandbox.read_consent(self.ws)[0], "absent")
        write_consent(self.ws, valid_value())
        st, _, value = sandbox.read_consent(self.ws)
        self.assertEqual((st, value), ("ok", valid_value()))
        write_consent(self.ws, "x")
        self.assertEqual(sandbox.read_consent(self.ws)[0], "bad")

    def test_value_format(self):
        self.assertRegex(valid_value(), r"^non-rootless:[0-9a-f]{16}$")
        self.assertNotEqual(valid_value(), valid_value(ident="OTHER"))

    def test_reading_never_writes(self):
        before = sorted(os.walk(self.tmp))
        sandbox.read_consent(self.ws)
        sandbox.consent_problem(self.ws, info(), {})
        self.assertEqual(sorted(os.walk(self.tmp)), before)


class ValidateAnswerTest(SandboxCase):
    def test_typing_the_phrase_yields_the_daemon_bound_value(self):
        from fake_docker import FakeDocker
        got = sandbox.validate_consent_answer(sandbox.PHRASE, run=FakeDocker(rootless=False), env={})
        self.assertEqual(got, valid_value())

    def test_anything_else_is_not_consent(self):
        from fake_docker import FakeDocker
        for raw in ("", " ", "y", "yes", "Y", "ok", "同意", "agree", "AGREE-NON-ROOTLESS", "agree-non-rootless please", "true", "1"):
            with self.subTest(raw):
                with self.assertRaises(ValueError):
                    sandbox.validate_consent_answer(raw, run=FakeDocker(rootless=False), env={})

    def test_stored_form_passes_through_without_calling_docker(self):
        from fake_docker import FakeDocker
        fake = FakeDocker(rootless=False)
        self.assertEqual(sandbox.validate_consent_answer(valid_value(), run=fake, env={}), valid_value())
        self.assertEqual(fake.calls, [])

    def test_rootless_or_unreachable_docker_cannot_be_consented(self):
        from fake_docker import FakeDocker
        for fake in (FakeDocker(rootless=True), FakeDocker(reachable=False)):
            with self.assertRaises(ValueError):
                sandbox.validate_consent_answer(sandbox.PHRASE, run=fake, env={})


if __name__ == "__main__":
    unittest.main()
