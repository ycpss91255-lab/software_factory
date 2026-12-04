"""[sandbox] 設定載入與驗證（#280）：預設關閉、未知鍵與型別錯誤一律拒絕。
未知鍵拒絕同時是兩條硬規則的強制點：agent 容器不得取得 docker socket（設定沒有任何掛載、socket、環境變數的鍵）、
不設資源上限（沒有 memory／cpus／pids 之類的鍵與預設值）。"""
import unittest

import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import sandbox  # noqa: E402


def load(**sec):
    return sandbox.load_config({"sandbox": sec})


class DefaultsTest(unittest.TestCase):
    def test_no_section_is_disabled_with_empty_values(self):
        for cfg in ({}, {"forge": {"repo": "o/r"}}, {"sandbox": {}}):
            c = sandbox.load_config(cfg)
            self.assertIs(c["enabled"], False)
            self.assertEqual(c["base_image"], "")
            self.assertEqual(c["extra_packages"], ())

    def test_resolved_config_has_exactly_three_keys_and_no_resource_limits(self):
        self.assertEqual(sorted(sandbox.load_config({})), ["base_image", "enabled", "extra_packages"])
        self.assertEqual(sorted(sandbox.ALLOWED_KEYS), ["base_image", "enabled", "extra_packages"])

    def test_enabled_false_does_not_need_base_image(self):
        self.assertIs(load(enabled=False)["enabled"], False)

    def test_valid_enabled_config(self):
        c = load(enabled=True, base_image="proj:devel", extra_packages=["git", "build-essential", "libssl-dev=3.0.2-1", "g++"])
        self.assertTrue(c["enabled"])
        self.assertEqual(c["base_image"], "proj:devel")
        self.assertEqual(c["extra_packages"], ("git", "build-essential", "libssl-dev=3.0.2-1", "g++"))

    def test_valid_image_references(self):
        for ref in ("proj:devel", "ghcr.io/o/r:devel-1", "localhost:5000/x:y", "proj", "a/b@sha256:" + "a" * 64):
            with self.subTest(ref):
                self.assertEqual(load(enabled=True, base_image=ref)["base_image"], ref)


class RejectedTest(unittest.TestCase):
    def test_unknown_keys_are_rejected_including_mounts_sockets_and_resource_limits(self):
        for key in ("memory", "cpus", "pids_limit", "mounts", "volumes", "docker_socket", "socket", "privileged", "token",
                    "gh_token", "network", "devices", "env", "user", "cap_add", "mem_limit", "Enabled"):
            with self.subTest(key):
                with self.assertRaises(ValueError) as cm:
                    load(enabled=False, **{key: "x"})
                self.assertIn(key, str(cm.exception))
                self.assertIn("[sandbox]", str(cm.exception))

    def test_section_must_be_a_table(self):
        for bad in ("on", True, ["a"], 1):
            with self.assertRaises(ValueError):
                sandbox.load_config({"sandbox": bad})

    def test_type_errors(self):
        for kw in ({"enabled": "true"}, {"enabled": 1}, {"enabled": None},
                   {"enabled": False, "base_image": 5}, {"enabled": False, "base_image": ["a"]},
                   {"enabled": False, "extra_packages": "git"}, {"enabled": False, "extra_packages": [1]},
                   {"enabled": False, "extra_packages": [["git"]]}, {"enabled": False, "extra_packages": {"git": 1}}):
            with self.subTest(kw):
                with self.assertRaises(ValueError):
                    load(**kw)

    def test_enabled_requires_base_image(self):
        for kw in ({"enabled": True}, {"enabled": True, "base_image": ""}, {"enabled": True, "base_image": "  "}):
            with self.assertRaises(ValueError) as cm:
                load(**kw)
            self.assertIn("base_image", str(cm.exception))

    def test_base_image_cannot_smuggle_docker_options(self):
        bad = ["img -v /var/run/docker.sock:/x", "-v/var/run/docker.sock:/x", "--privileged", "img\n--privileged", "img;rm -rf /",
               "$(id)", "UPPER:case", "img:tag --volumes-from x", "/abs/path", "a b", "img\t", "@sha256:abc"]
        for ref in bad:
            with self.subTest(ref):
                with self.assertRaises(ValueError):
                    load(enabled=True, base_image=ref)

    def test_extra_packages_cannot_smuggle_options_or_socket_paths(self):
        bad = ["git curl", "-y", "--allow-unauthenticated", "a;b", "$(x)", "/var/run/docker.sock", "-v /var/run/docker.sock:/x",
               "pkg\n", "", "Pkg With Space", "a&&b", "`id`", "../x"]
        for pkg in bad:
            with self.subTest(pkg):
                with self.assertRaises(ValueError):
                    load(enabled=True, base_image="proj:devel", extra_packages=[pkg])

    def test_docker_and_ssh_packages_are_refused(self):
        for pkg in ("docker", "docker.io", "docker-ce", "docker-ce-cli", "docker-cli", "podman", "openssh-client", "openssh", "ssh"):
            with self.subTest(pkg):
                with self.assertRaises(ValueError) as cm:
                    load(enabled=True, base_image="proj:devel", extra_packages=[pkg])
                self.assertIn(pkg, str(cm.exception))

    def test_too_many_packages(self):
        with self.assertRaises(ValueError):
            load(enabled=True, base_image="proj:devel", extra_packages=[f"p{i}" for i in range(65)])


if __name__ == "__main__":
    unittest.main()
