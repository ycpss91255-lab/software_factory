"""硬規則：agent 容器永遠不取得 docker socket（#280）。
強制方式：dockerenv.guard_args 檢查每一個 docker run／create 的參數，所有 docker 呼叫都經 dockerenv.call（先 guard 再執行），
default_run 自己也再檢查一次；設定的 [sandbox] 沒有任何掛載或環境變數鍵（見 test_sandbox_config）。
繞過測試：-v／--volume／--mount 的各種寫法、符號連結、掛 socket 的上層目錄、DOCKER_HOST、--privileged、--device、--volumes-from、
換掉 daemon（-H／--context），預期都被擋；正常掛 worktree 不受影響。"""
import os
import shutil
import socket
import subprocess
import tempfile
import unittest
from unittest import mock

import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import dockerenv  # noqa: E402
from fake_docker import FakeDocker, NoRealProcess  # noqa: E402


def make_socket(directory, name):
    """在 directory 建一個真的 unix socket 檔（用相對名稱，避開 sun_path 長度限制）。"""
    cwd = os.getcwd()
    s = socket.socket(socket.AF_UNIX)
    try:
        os.chdir(directory)
        s.bind(name)
    finally:
        os.chdir(cwd)
    return s


class GuardBase(NoRealProcess, unittest.TestCase):
    def setUp(self):
        self.block_processes()
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.run_dir = os.path.join(self.tmp, "xdg")
        self.home = os.path.join(self.tmp, "home")
        os.makedirs(os.path.join(self.home, ".docker", "run"))
        os.makedirs(self.run_dir)
        self.sock = make_socket(self.run_dir, "docker.sock")
        self.addCleanup(self.sock.close)
        self.custom_dir = os.path.join(self.tmp, "custom")
        os.makedirs(self.custom_dir)
        self.custom = make_socket(self.custom_dir, "weird.sock")
        self.addCleanup(self.custom.close)
        self.env = {"XDG_RUNTIME_DIR": self.run_dir, "HOME": self.home,
                    "DOCKER_HOST": "unix://" + os.path.join(self.custom_dir, "weird.sock")}
        self.wt = os.path.join(self.tmp, "p_ws", "worktree", "7", "x")
        os.makedirs(self.wt)

    def blocked(self, argv, env=None):
        with self.assertRaises(dockerenv.DockerError) as cm:
            dockerenv.guard_args(argv, self.env if env is None else env)
        return str(cm.exception)

    def allowed(self, argv):
        dockerenv.guard_args(argv, self.env)


class MountBypassTest(GuardBase):
    def test_every_spelling_of_a_socket_bind_is_refused(self):
        s1 = "/var/run/docker.sock"
        s2 = os.path.join(self.run_dir, "docker.sock")
        cases = [
            ["run", "-v", f"{s1}:/var/run/docker.sock", "img"],
            ["run", "-v", f"{s2}:/x:ro", "img"],
            ["run", "--volume", f"{s1}:/x", "img"],
            ["run", f"--volume={s1}:/x", "img"],
            ["run", f"-v{s1}:/x", "img"],
            ["run", "--mount", f"type=bind,source={s1},target=/x", "img"],
            ["run", f"--mount=type=bind,src={s2},dst=/x", "img"],
            ["run", "--mount", f"src={s1},dst=/x", "img"],                      # 省略 type
            ["run", "--mount", f"target=/x,source={s2},type=bind,readonly", "img"],
            ["run", "-v", f"{s1}", "img"],                                      # 只有來源
            ["create", "-v", f"{s1}:/x", "img"],
            ["container", "run", "-v", f"{s1}:/x", "img"],
            ["container", "create", "-v", f"{s1}:/x", "img"],
            ["run", "-v", f"{self.custom_dir}/weird.sock:/x", "img"],           # DOCKER_HOST 指的 socket
            ["run", "-v", f"/nonexistent/anything.sock:/x", "img"],             # 檔名是 .sock 也擋
            ["run", "--mount", "type=bind,source=relative/path,target=/x", "img"],  # bind 的來源必須是絕對路徑
        ]
        for argv in cases:
            with self.subTest(argv):
                self.assertIn("docker", self.blocked(argv).lower())

    def test_symlink_to_the_socket_is_followed(self):
        link = os.path.join(self.tmp, "innocent")
        os.symlink(os.path.join(self.run_dir, "docker.sock"), link)
        link2 = os.path.join(self.tmp, "innocent2")
        os.symlink(link, link2)
        for src in (link, link2):
            self.blocked(["run", "-v", f"{src}:/x", "img"])
        dirlink = os.path.join(self.tmp, "dirlink")
        os.symlink(self.run_dir, dirlink)
        self.blocked(["run", "-v", f"{dirlink}:/x", "img"])

    def test_parent_directories_of_a_socket_are_refused(self):
        ups = ["/var/run", "/run", "/var", "/", self.run_dir, self.custom_dir, os.path.join(self.home, ".docker"), self.home,
               os.path.dirname(self.run_dir)]
        for src in ups:
            with self.subTest(src):
                self.blocked(["run", "-v", f"{src}:/host", "img"])
                self.blocked(["run", "--mount", f"type=bind,source={src},target=/host", "img"])

    def test_directory_that_directly_contains_any_socket_is_refused(self):
        d = os.path.join(self.tmp, "somedir")
        os.makedirs(d)
        s = make_socket(d, "agent.sock")
        self.addCleanup(s.close)
        os.rename(os.path.join(d, "agent.sock"), os.path.join(d, "plain"))      # 改名後不靠副檔名，仍是 socket
        self.blocked(["run", "-v", f"{d}:/x", "img"])

    def test_volumes_from_and_host_override_are_refused(self):
        for argv in (["run", "--volumes-from", "other", "img"], ["run", "--volumes-from=other", "img"],
                     ["-H", "tcp://h:2375", "run", "img"], ["--host=tcp://h:2375", "run", "img"],
                     ["--context", "remote", "run", "img"], ["-H", "unix:///x.sock", "info"]):
            with self.subTest(argv):
                self.blocked(argv)

    def test_ordinary_worktree_and_named_volume_mounts_are_allowed(self):
        self.allowed(["run", "--rm", "-v", f"{self.wt}:/ws", "--network", "none", "img", "true"])
        self.allowed(["run", "--rm", f"--volume={self.wt}:/ws:ro", "img"])
        self.allowed(["run", "--mount", f"type=bind,source={self.wt},target=/ws,readonly", "img"])
        self.allowed(["run", "-v", "namedvol:/data", "img"])
        self.allowed(["run", "--mount", "type=tmpfs,target=/tmp", "img"])
        self.allowed(["run", "--rm", "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--read-only", "img"])

    def test_non_run_commands_are_not_inspected(self):
        for argv in (["info", "--format", "{{json .}}"], ["image", "inspect", "img"], ["ps", "--filter", "label=herdr-tracks.issue=7"]):
            self.allowed(argv)


class EnvAndPrivilegeBypassTest(GuardBase):
    def test_docker_host_environment_is_refused_in_every_form(self):
        envfile = os.path.join(self.tmp, "e.env")
        with open(envfile, "w", encoding="utf-8") as f:
            f.write("# c\nFOO=1\nDOCKER_HOST=unix:///var/run/docker.sock\n")
        plain = os.path.join(self.tmp, "ok.env")
        with open(plain, "w", encoding="utf-8") as f:
            f.write("FOO=1\n")
        cases = [["run", "-e", "DOCKER_HOST=unix:///x.sock", "img"], ["run", "--env=DOCKER_HOST=tcp://h:2375", "img"],
                 ["run", "-e", "DOCKER_HOST", "img"], ["run", "--env", "DOCKER_HOST", "img"], ["run", "-eDOCKER_HOST=x", "img"],
                 ["run", "-e", "CONTAINER_HOST=unix:///x", "img"], ["run", "--env-file", envfile, "img"],
                 ["run", f"--env-file={envfile}", "img"], ["run", "--env-file", os.path.join(self.tmp, "missing.env"), "img"]]
        for argv in cases:
            with self.subTest(argv):
                self.blocked(argv)
        self.allowed(["run", "-e", "GH_TOKEN", "-e", "FOO=1", "--env-file", plain, "img"])

    def test_privileged_device_and_host_pid_are_refused(self):
        for argv in (["run", "--privileged", "img"], ["run", "--privileged=true", "img"], ["run", "--device=/dev/sda", "img"],
                     ["run", "--device", "/dev/sda:/dev/sda", "img"], ["run", "--pid=host", "img"], ["run", "--pid", "host", "img"]):
            with self.subTest(argv):
                self.blocked(argv)


class PflagBypassTest(GuardBase):
    """docker CLI 用 pflag 解析旗標：-f=value、短旗標串在一起（-itv…）、--mount 的 CSV 引號與大小寫、相對的 -v 來源都是合法寫法；
    守門採 fail-closed，看不懂或可疑的寫法一律拒絕。"""

    def test_short_flag_spellings_pflag_accepts_are_all_refused(self):
        s = "/var/run/docker.sock"
        cases = [["run", f"-v={s}:/x", "img"], ["run", "-v", f"={s}:/x", "img"], ["run", "-e=DOCKER_HOST=x", "img"],
                 ["run", "-tv", f"{s}:/x", "img"], ["run", f"-itv{s}:/x", "img"], ["run", "-itv", f"={s}:/x", "img"],
                 ["run", "-ite", "DOCKER_HOST=x", "img"], ["run", "-ite=DOCKER_HOST=x", "img"], ["run", "-dtvX", "img"],
                 ["run", "-it", "-v", f"{s}:/x", "img"], ["run", "--rm", "-it", f"-v{s}:/x", "img"],
                 ["run", "--network", "none", "-v", f"{s}:/x", "img"],           # 不認得的長旗標的值不能讓守門提早收工
                 ["run", "--user", "0:0", "--label", "a=b", f"--volume={s}:/x", "img"]]
        for argv in cases:
            with self.subTest(argv):
                self.blocked(argv)

    def test_unknown_short_flags_are_refused_fail_closed(self):
        for argv in (["run", "-Z", "img"], ["run", "-itZ", "img"], ["run", "-1", "img"]):
            with self.subTest(argv):
                self.blocked(argv)

    def test_mount_csv_quoting_case_and_duplicate_keys(self):
        s = "/var/run/docker.sock"
        cases = [["run", "--mount", f"type=bind,SOURCE={s},target=/x", "img"], ["run", "--mount", f"Type=Bind,Src={s},DST=/x", "img"],
                 ["run", "--mount", f'"src={s}",dst=/x', "img"], ["run", "--mount", f'type=bind,"source={s}",target=/x', "img"],
                 ["run", "--mount", f"type=bind,source=/ok,source={s},target=/x", "img"],
                 ["run", "--mount", "type=bind,target=/x", "img"],                      # bind 沒有來源
                 ["run", "--mount", 'type=bind,"source=/unterminated', "img"],           # CSV 無法解析
                 ["run", "--mount", "type=volume,source=v,volume-opt=device=/var/run,volume-opt=o=bind,target=/x", "img"],
                 ["run", "--mount", "type=volume,source=v,volume-driver=local,target=/x", "img"],
                 ["run", "--volume-driver", "local", "img"], ["run", "--volume-driver=local", "img"]]
        for argv in cases:
            with self.subTest(argv):
                self.blocked(argv)

    def test_relative_or_odd_volume_sources_are_refused(self):
        for src in ("./x.sock", "../../var/run/docker.sock", "./run", "~/.docker/run", "~", ".", "..", "a/b", "-x", "", "=/x"):
            with self.subTest(src):
                self.blocked(["run", "-v", f"{src}:/y", "img"])
                self.blocked(["run", "--mount", f"type=bind,source={src},target=/y", "img"])

    def test_global_flags_before_the_subcommand_are_refused(self):
        for argv in (["-c", "remote", "run", "img"], ["--context=remote", "run", "img"], ["-D", "run", "img"], ["--tlsverify", "run", "img"],
                     ["-Htcp://h:2375", "run", "img"], ["--", "run", "img"]):
            with self.subTest(argv):
                self.blocked(argv)

    def test_legitimate_spellings_still_pass(self):
        self.allowed(["run", "--rm", "-it", "-v", f"{self.wt}:/ws", "-e", "GH_TOKEN", "-w", "/ws", "-u", "0:0", "img", "sh", "-c", "echo hi"])
        self.allowed(["run", "-itv", f"{self.wt}:/ws", "img"])
        self.allowed(["run", "--mount", f'"type=bind","source={self.wt}",target=/ws,readonly', "img"])
        self.allowed(["run", "-v", "my_vol-1.x:/data", "img"])
        self.allowed(["run", "--pull=never", "--entrypoint", "cat", "img", "/probe/probe"])
        self.allowed(["run", "--", "img", "cmd"])


class EnforcementPointTest(GuardBase):
    """guard 是所有 docker 呼叫的必經之路：換成假 runner 也繞不過。"""

    def test_call_runs_the_guard_before_any_runner(self):
        fake = FakeDocker()
        with self.assertRaises(dockerenv.DockerError):
            dockerenv.call(fake, ["run", "-v", "/var/run/docker.sock:/x", "img"], env=self.env)
        self.assertEqual(fake.calls, [])

    def test_default_run_checks_again_and_never_spawns_a_process_for_a_refused_command(self):
        with mock.patch.object(subprocess, "run") as m:
            with self.assertRaises(dockerenv.DockerError):
                dockerenv.default_run(["run", "--privileged", "img"])
            with self.assertRaises(dockerenv.DockerError):
                dockerenv.default_run(["run", "-v", "/var/run/docker.sock:/x", "img"])
        m.assert_not_called()

    def test_only_dockerenv_spawns_processes_in_the_sandbox_code(self):
        here = os.path.join(os.path.dirname(__file__), "..", "shared")
        for name in ("sandbox.py",):
            with open(os.path.join(here, name), encoding="utf-8") as f:
                self.assertNotIn("subprocess", f.read(), f"{name} 不得自己啟動行程；docker 呼叫一律經 dockerenv.call")


if __name__ == "__main__":
    unittest.main()
