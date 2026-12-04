"""docker 環境共用函式（#280）：rootless 判定與 daemon 指紋（#248 的 rootless 檢查重用這份）、唯讀 `docker info`、
所有 docker 呼叫的唯一入口 call()。全部用假 docker，不呼叫真實 docker。"""
import json
import subprocess
import unittest
from unittest import mock

import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import dockerenv  # noqa: E402
from fake_docker import FakeDocker, NoRealProcess, info_json  # noqa: E402


class RootlessTest(unittest.TestCase):
    def test_rootless_only_when_security_options_say_so(self):
        self.assertTrue(dockerenv.is_rootless(json.loads(info_json(True))))
        self.assertFalse(dockerenv.is_rootless(json.loads(info_json(False))))

    def test_missing_or_malformed_fields_are_not_rootless(self):
        for info in ({}, {"SecurityOptions": None}, {"SecurityOptions": "name=rootless"}, {"SecurityOptions": [1, None]},
                     {"SecurityOptions": ["name=rootlessx"]}, {"SecurityOptions": ["rootless"]}, [], None, "rootless"):
            with self.subTest(info):
                self.assertFalse(dockerenv.is_rootless(info))


class FingerprintTest(unittest.TestCase):
    def fp(self, env=None, **kw):
        return dockerenv.fingerprint(json.loads(info_json(**kw)), env or {})

    def test_stable_and_hex16(self):
        self.assertEqual(self.fp(), self.fp())
        self.assertRegex(self.fp(), r"^[0-9a-f]{16}$")

    def test_changes_with_daemon_identity_and_endpoint(self):
        base = self.fp(rootless=False)
        self.assertNotEqual(base, self.fp(rootless=False, ident="ZZZZ"))
        self.assertNotEqual(base, self.fp(rootless=False, name="other"))
        self.assertNotEqual(base, self.fp(rootless=False, root="/data/docker"))
        self.assertNotEqual(base, self.fp(env={"DOCKER_HOST": "tcp://h:2375"}, rootless=False))

    def test_no_identity_cannot_be_bound(self):
        with self.assertRaises(dockerenv.DockerError):
            dockerenv.fingerprint({"SecurityOptions": []}, {})


class InfoAndCallTest(NoRealProcess, unittest.TestCase):
    def setUp(self):
        self.block_processes()

    def test_info_returns_parsed_dict_and_is_read_only(self):
        fake = FakeDocker()
        info = dockerenv.info(fake)
        self.assertEqual(info["ID"], "AAAA:BBBB:CCCC")
        self.assertEqual(fake.calls, [["info", "--format", "{{json .}}"]])

    def test_unreachable_and_garbage_are_docker_errors(self):
        for fake in (FakeDocker(reachable=False), FakeDocker(missing_binary=True), FakeDocker(info_text="not json"),
                     FakeDocker(info_text="[1]"), FakeDocker(info_text="")):
            with self.subTest(fake.__dict__):
                with self.assertRaises(dockerenv.DockerError):
                    dockerenv.info(fake)

    def test_call_uses_default_runner_when_none_given_and_never_a_shell(self):
        with mock.patch.object(dockerenv, "default_run", return_value=(0, "x", "")) as m:
            self.assertEqual(dockerenv.call(None, ["info"]), (0, "x", ""))
        m.assert_called_once_with(["info"])

    def test_default_run_invokes_docker_binary_with_argv_list(self):
        done = subprocess.CompletedProcess(["docker"], 0, "out", "err")
        with mock.patch.object(subprocess, "run", return_value=done) as m:
            self.assertEqual(dockerenv.default_run(["info", "--format", "{{json .}}"]), (0, "out", "err"))
        args, kw = m.call_args
        self.assertEqual(args[0], ["docker", "info", "--format", "{{json .}}"])
        self.assertNotIn("shell", kw)
        self.assertTrue(kw.get("timeout"))

    def test_default_run_missing_binary_and_timeout_are_docker_errors(self):
        for exc in (FileNotFoundError("docker"), subprocess.TimeoutExpired("docker", 1)):
            with mock.patch.object(subprocess, "run", side_effect=exc):
                with self.assertRaises(dockerenv.DockerError):
                    dockerenv.default_run(["info"])


if __name__ == "__main__":
    unittest.main()
