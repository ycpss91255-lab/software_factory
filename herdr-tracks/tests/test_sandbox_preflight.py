import inspect
import os
import unittest
from unittest import mock

from sandbox_helpers import CFG, DOCKERFILE, FakeDocker, SandboxCase, sandbox, valid_value, write_consent

from fake_docker import info_json  # noqa: F401


class Exploding:
    def __call__(self, argv):
        raise AssertionError(f"沙箱關閉卻呼叫了 docker：{argv}")


class DisabledTest(SandboxCase):
    def test_disabled_is_skipped_without_calling_docker_or_writing_anything(self):
        for cfg in ({}, {"sandbox": {}}, {"sandbox": {"enabled": False}}, {"sandbox": {"enabled": False, "base_image": "x:y"}}):
            with self.subTest(cfg):
                before = sorted(os.walk(self.tmp))
                res = sandbox.preflight(cfg, self.ws, run=Exploding(), env={})
                self.assertTrue(res["ok"])
                self.assertTrue(res["skipped"])
                self.assertFalse(res["enabled"])
                self.assertEqual(res["problems"], [])
                self.assertEqual(sorted(os.walk(self.tmp)), before)
                self.assertFalse(os.path.exists(os.path.join(self.ws, ".box")))

    def test_disabled_does_not_even_need_the_workspace_to_exist(self):
        res = sandbox.preflight({}, os.path.join(self.tmp, "nope_ws"), run=Exploding(), env={})
        self.assertTrue(res["ok"] and res["skipped"])

    def test_invalid_config_is_a_value_error_not_a_pass(self):
        with self.assertRaises(ValueError):
            sandbox.preflight({"sandbox": {"enabled": True}}, self.ws, run=Exploding(), env={})


class HappyPathTest(SandboxCase):
    def test_each_probe_has_a_cc_purpose_and_identifier(self):
        fake = FakeDocker()
        self.pf(fake)
        runs = fake.runs()
        self.assertEqual(len(runs), 2)
        for argv in runs:
            options = argv[:argv.index("proj:devel")]
            names = [options[i + 1] if arg == "--name" else arg.split("=", 1)[1]
                     for i, arg in enumerate(options) if arg == "--name" or arg.startswith("--name=")]
            self.assertEqual(len(names), 1)
            self.assertRegex(names[0], r"^cc-[A-Za-z0-9][\w.-]*-[A-Za-z0-9][\w.-]*$")

    def test_repeated_preflights_never_reuse_a_container_name(self):
        fake = FakeDocker()
        self.pf(fake)
        self.pf(fake)
        runs = fake.runs()
        self.assertEqual(len(runs), 4)
        names = []
        for argv in runs:
            options = argv[:argv.index("proj:devel")]
            names += [options[i + 1] if arg == "--name" else arg.split("=", 1)[1]
                      for i, arg in enumerate(options) if arg == "--name" or arg.startswith("--name=")]
        self.assertEqual(len(names), 4, names)
        self.assertEqual(len(set(names)), 4, names)

    def test_rootless_passes_with_every_check_listed(self):
        fake = FakeDocker(rootless=True)
        res = self.pf(fake)
        self.assertTrue(res["ok"], res["problems"])
        self.assertFalse(res["skipped"])
        self.assertEqual([c["name"] for c in res["checks"]], ["devel-dockerfile", "docker", "rootless", "image-libc", "path-consistency", "agent-image"])
        self.assertTrue(all(c["ok"] for c in res["checks"]))
        self.assertEqual(res["warnings"], [])

    def test_every_container_run_is_throwaway_offline_and_never_pulls(self):
        fake = FakeDocker()
        self.pf(fake)
        runs = fake.runs()
        self.assertEqual(len(runs), 2)
        for argv in runs:
            for need in ("--rm", "--pull=never", "--cap-drop", "no-new-privileges", "--read-only"):
                self.assertTrue(any(need in a for a in argv), f"{need} 不在 {argv}")
            self.assertEqual(argv[argv.index("--network") + 1], "none")
            self.assertIn("proj:devel", argv)
        self.assertEqual({c[0] for c in fake.calls}, {"info", "run", "image"})
        self.assertTrue(all(c[1] == "inspect" for c in fake.calls if c[0] == "image"))

    def test_probe_dir_is_under_box_and_removed_afterwards(self):
        self.pf(FakeDocker())
        box = os.path.join(self.ws, ".box")
        self.assertTrue(os.path.isdir(box))
        self.assertEqual(os.listdir(box), [])

    def test_the_probe_mounts_the_real_path_read_only(self):
        fake = FakeDocker()
        self.pf(fake)
        probe = [r for r in fake.runs() if "cat" in r][0]
        mount = probe[probe.index("-v") + 1]
        src, dst, mode = mount.split(":")
        self.assertEqual((dst, mode), ("/probe", "ro"))
        self.assertTrue(src.startswith(os.path.realpath(os.path.join(self.ws, ".box"))))


class DevelStageTest(SandboxCase):
    def test_missing_dockerfile_or_stage_fails_before_any_docker_call(self):
        cases = {"沒有 Dockerfile": None, "沒有 devel stage": "FROM ubuntu AS build\n", "devel 只在註解": "# FROM ubuntu AS devel\nFROM ubuntu\n",
                 "名字只是前綴": "FROM ubuntu AS develop\n", "AS devel-base 不算": "FROM ubuntu AS devel-base\n"}
        for label, text in cases.items():
            with self.subTest(label):
                if os.path.exists(os.path.join(self.src, "Dockerfile")):
                    os.remove(os.path.join(self.src, "Dockerfile"))
                if text:
                    self.dockerfile(text)
                fake = FakeDocker()
                res = self.pf(fake)
                self.assertFalse(res["ok"])
                bad = [c for c in res["checks"] if not c["ok"]]
                self.assertEqual(bad[0]["name"], "devel-dockerfile")
                self.assertIn("devel", bad[0]["detail"])
                self.assertTrue(bad[0]["fix"])
                self.assertEqual(fake.runs(), [])

    def test_found_in_subdirectories_and_other_naming_styles(self):
        for rel in ("docker/Dockerfile", "Dockerfile.dev", "build/app.Dockerfile", "a/b/Dockerfile"):
            with self.subTest(rel):
                os.remove(os.path.join(self.src, "Dockerfile"))
                self.dockerfile("FROM --platform=linux/amd64 ubuntu:24.04   AS   DEVEL # comment\n", rel)
                self.assertTrue(sandbox.find_devel_dockerfile(self.src))
                self.assertTrue(self.pf(FakeDocker())["ok"])
                os.remove(os.path.join(self.src, rel))
                self.dockerfile(DOCKERFILE)

    def test_dockerfile_inside_git_dir_or_too_deep_is_ignored(self):
        os.remove(os.path.join(self.src, "Dockerfile"))
        self.dockerfile(DOCKERFILE, ".git/Dockerfile")
        self.dockerfile(DOCKERFILE, "a/b/c/d/e/Dockerfile")
        self.assertIsNone(sandbox.find_devel_dockerfile(self.src))


class DockerReachableTest(SandboxCase):
    def test_unreachable_docker_fails_and_starts_no_container(self):
        for label, fake in (("daemon 沒開", FakeDocker(reachable=False)), ("沒有 docker", FakeDocker(missing_binary=True)),
                            ("輸出不是 JSON", FakeDocker(info_text="oops"))):
            with self.subTest(label):
                res = self.pf(fake)
                self.assertFalse(res["ok"])
                bad = [c for c in res["checks"] if not c["ok"]][0]
                self.assertEqual(bad["name"], "docker")
                self.assertTrue(bad["fix"])
                self.assertEqual(fake.runs(), [])

    def test_unexpected_exception_is_a_failure_not_a_pass(self):
        res = self.pf(FakeDocker(boom=RuntimeError("意外")))
        self.assertFalse(res["ok"])
        self.assertTrue(res["problems"])


class RootlessConsentTest(SandboxCase):
    def test_non_rootless_without_consent_warns_fails_and_starts_no_container(self):
        fake = FakeDocker(rootless=False)
        res = self.pf(fake)
        self.assertFalse(res["ok"])
        self.assertTrue(any("rootless" in w for w in res["warnings"]))
        bad = [c for c in res["checks"] if not c["ok"]][0]
        self.assertEqual(bad["name"], "rootless")
        self.assertIn("init.py", bad["fix"])
        self.assertIn("interactive", bad["fix"])
        self.assertEqual(fake.runs(), [])

    def test_non_rootless_with_matching_consent_passes_but_still_warns(self):
        write_consent(self.ws, valid_value())
        res = self.pf(FakeDocker(rootless=False))
        self.assertTrue(res["ok"], res["problems"])
        self.assertTrue(any("rootless" in w for w in res["warnings"]))

    def test_consent_for_another_daemon_is_refused(self):
        write_consent(self.ws, valid_value(ident="OTHER:DAEMON"))
        res = self.pf(FakeDocker(rootless=False))
        self.assertFalse(res["ok"])
        self.assertTrue(any("does not match" in p for p in res["problems"]))

    def test_consent_is_bound_to_docker_host_endpoint(self):
        write_consent(self.ws, valid_value())
        res = sandbox.preflight(CFG, self.ws, run=FakeDocker(rootless=False), env={"DOCKER_HOST": "tcp://elsewhere:2375"})
        self.assertFalse(res["ok"])

    def test_rootless_needs_no_record_and_a_record_does_not_change_that(self):
        self.assertTrue(self.pf(FakeDocker(rootless=True))["ok"])
        write_consent(self.ws, "garbage")
        self.assertTrue(self.pf(FakeDocker(rootless=True))["ok"])

    def test_tampered_records_are_refused_with_a_reason(self):
        good = valid_value()
        cases = {
            "多出欄位": dict(value=good, extra="x"),
            "key 不對": dict(value=good, key="issue_lint_since"),
            "value 不是字串": dict(value=1),
            "value 缺前綴": dict(value=good.replace("non-rootless:", "")),
            "value 長度不對": dict(value=good + "00"),
            "value 大寫": dict(value=good.upper()),
            "壞 JSON": dict(raw="{不是 json"),
            "不是物件": dict(raw="[1]"),
            "空檔": dict(raw=""),
            "過大": dict(raw="x" * 100000),
        }
        for label, kw in cases.items():
            with self.subTest(label):
                kw = dict(kw)
                raw = kw.pop("raw", None)
                value = kw.pop("value", None)
                write_consent(self.ws, value, raw=raw, **kw)
                res = self.pf(FakeDocker(rootless=False))
                self.assertFalse(res["ok"], label)
                self.assertTrue(any("consent record" in p for p in res["problems"]), res["problems"])

    def test_symlinked_or_non_regular_records_are_refused(self):
        path = write_consent(self.ws, valid_value())
        real = path + ".real"
        os.rename(path, real)
        os.symlink(real, path)
        res = self.pf(FakeDocker(rootless=False))
        self.assertFalse(res["ok"])
        os.remove(path)
        os.mkdir(path)
        self.assertFalse(self.pf(FakeDocker(rootless=False))["ok"])

    def test_symlinked_settings_directory_is_refused(self):
        path = write_consent(self.ws, valid_value())
        settings = os.path.dirname(path)
        elsewhere = os.path.join(self.tmp, "elsewhere")
        os.rename(settings, elsewhere)
        os.symlink(elsewhere, settings)
        self.assertFalse(self.pf(FakeDocker(rootless=False))["ok"])


class ImageLibcTest(SandboxCase):
    def test_musl_base_stops_with_an_explanation_and_without_asking_base_to_change(self):
        res = self.pf(FakeDocker(libc="musl"))
        self.assertFalse(res["ok"])
        bad = [c for c in res["checks"] if not c["ok"]][0]
        self.assertEqual(bad["name"], "image-libc")
        self.assertIn("musl", bad["detail"])
        self.assertIn("glibc", bad["detail"])
        self.assertIn("proj:devel", bad["detail"])

    def test_unknown_libc_or_no_shell_fails_closed(self):
        for fake in (FakeDocker(libc="unknown"), FakeDocker(libc="nosh")):
            with self.subTest(fake.libc):
                res = self.pf(fake)
                self.assertFalse(res["ok"])
                self.assertEqual([c for c in res["checks"] if not c["ok"]][0]["name"], "image-libc")

    def test_image_not_local_stops_instead_of_pulling(self):
        fake = FakeDocker(image_local=False)
        res = self.pf(fake)
        self.assertFalse(res["ok"])
        bad = [c for c in res["checks"] if not c["ok"]][0]
        self.assertEqual(bad["name"], "image-libc")
        self.assertIn("locally", bad["detail"])
        self.assertTrue(all("--pull=never" in r for r in fake.runs()))
        self.assertFalse([c for c in fake.calls if c[0] == "pull"])

    def test_path_probe_is_not_run_after_a_failed_image_check(self):
        fake = FakeDocker(libc="musl")
        self.pf(fake)
        self.assertEqual(len(fake.runs()), 1)


class PathConsistencyTest(SandboxCase):
    def test_empty_directory_mount_is_detected(self):
        res = self.pf(FakeDocker(path_mode="empty"))
        self.assertFalse(res["ok"])
        bad = [c for c in res["checks"] if not c["ok"]][0]
        self.assertEqual(bad["name"], "path-consistency")
        self.assertIn("empty directory", bad["detail"])
        self.assertTrue(bad["fix"])

    def test_wrong_content_is_detected(self):
        self.assertFalse(self.pf(FakeDocker(path_mode="other"))["ok"])

    def test_probe_dir_is_removed_even_when_the_probe_fails(self):
        self.pf(FakeDocker(path_mode="empty"))
        self.assertEqual(os.listdir(os.path.join(self.ws, ".box")), [])

    def test_each_probe_uses_a_fresh_nonce(self):
        seen = []

        class Spy(FakeDocker):
            def _run(self, argv):
                if argv[argv.index("--entrypoint") + 1] == "cat":
                    src = argv[argv.index("-v") + 1].split(":")[0]
                    with open(os.path.join(src, "probe"), encoding="utf-8") as f:
                        seen.append(f.read())
                return super()._run(argv)
        self.pf(Spy())
        self.pf(Spy())
        self.assertEqual(len(set(seen)), 2)


class NoDegradeTest(SandboxCase):
    def test_preflight_has_no_skip_or_degrade_parameter(self):
        self.assertEqual(sorted(inspect.signature(sandbox.preflight).parameters), ["cfg", "env", "run", "ws"])
        self.assertEqual(sorted(inspect.signature(sandbox.gate).parameters), ["cfg", "err", "run", "ws"])

    def test_environment_variables_cannot_skip_the_checks(self):
        env = {k: "1" for k in ("HERDR_TRACKS_SANDBOX", "HERDR_TRACKS_SANDBOX_SKIP", "SKIP_SANDBOX", "HERDR_TRACKS_NO_SANDBOX",
                                "HERDR_TRACKS_SANDBOX_OFF", "HERDR_TRACKS_SANDBOX_DEGRADE")}
        env["HERDR_TRACKS_SANDBOX"] = "off"
        with mock.patch.dict(os.environ, env):
            self.assertFalse(sandbox.preflight(CFG, self.ws, run=FakeDocker(reachable=False)).get("ok"))

    def test_every_failure_scenario_is_not_ok(self):
        scenarios = [FakeDocker(reachable=False), FakeDocker(missing_binary=True), FakeDocker(rootless=False), FakeDocker(libc="musl"),
                     FakeDocker(image_local=False), FakeDocker(path_mode="empty"), FakeDocker(boom=RuntimeError("x"))]
        for fake in scenarios:
            with self.subTest(fake.__dict__):
                res = self.pf(fake)
                self.assertFalse(res["ok"])
                self.assertTrue(res["problems"])
                self.assertTrue(res["hint"])


if __name__ == "__main__":
    unittest.main()
