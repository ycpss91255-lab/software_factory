"""測試用假 docker（#280）：不呼叫真實 docker，也不碰 daemon；runner 介面是 run(argv) -> (結束碼, stdout, stderr)。
假的 `docker run` 會依參數模擬 glibc 偵測與「掛載後讀回探針檔」，探針檔是預檢真的寫在 <ws>/.box 的檔案，所以路徑不一致可用 path_mode 模擬。"""
import json
import os
import subprocess
from unittest import mock

ROOTLESS_OPTS = ["name=seccomp,profile=builtin", "name=rootless", "name=cgroupns"]
ROOTFUL_OPTS = ["name=seccomp,profile=builtin", "name=cgroupns"]


def info_json(rootless=True, ident="AAAA:BBBB:CCCC", name="host-a", root="/var/lib/docker"):
    return json.dumps({"ID": ident, "Name": name, "DockerRootDir": root,
                       "SecurityOptions": ROOTLESS_OPTS if rootless else ROOTFUL_OPTS, "ServerVersion": "29.0.0"})


class FakeDocker:
    """libc：glibc／musl／nosh（映像沒有 sh）／unknown；image_local 為 False 模擬映像不在本機；
    path_mode：ok（讀回探針）／empty（daemon 靜默建出空目錄）／other（讀到別的內容）；
    reachable 為 False 模擬 daemon 連不上；missing_binary 模擬沒有安裝 docker。"""

    def __init__(self, rootless=True, ident="AAAA:BBBB:CCCC", libc="glibc", image_local=True, path_mode="ok",
                 reachable=True, missing_binary=False, boom=None, info_text=None, no_dockerfile=False):
        self.rootless, self.ident, self.libc, self.image_local = rootless, ident, libc, image_local
        self.path_mode, self.reachable, self.missing_binary, self.boom, self.info_text = path_mode, reachable, missing_binary, boom, info_text
        self.no_dockerfile = no_dockerfile      # 給閘門測試：repo 的 src 缺 devel stage 的 Dockerfile
        self.calls = []

    def runs(self):
        return [c for c in self.calls if c and c[0] == "run"]

    def __call__(self, argv):
        argv = list(argv)
        self.calls.append(argv)
        if self.missing_binary:
            raise FileNotFoundError("docker")
        if self.boom:
            raise self.boom
        if argv[0] == "info":
            if not self.reachable:
                return 1, "", "Cannot connect to the Docker daemon at unix:///var/run/docker.sock. Is the docker daemon running?"
            return 0, self.info_text if self.info_text is not None else info_json(self.rootless, self.ident), ""
        if argv[0] == "run":
            return self._run(argv)
        raise AssertionError(f"預檢不該呼叫這個 docker 指令：{argv}")

    def _run(self, argv):
        if not self.image_local:
            return 125, "", "Unable to find image locally"
        ep = argv[argv.index("--entrypoint") + 1]
        if ep == "sh":
            if self.libc == "nosh":
                return 127, "", "exec: sh: not found"
            return 0, f"{self.libc}\n", ""
        if ep == "cat":
            if self.path_mode == "empty":
                return 1, "", "cat: can't open '/probe/probe': No such file or directory"
            if self.path_mode == "other":
                return 0, "not-the-nonce\n", ""
            for i, a in enumerate(argv):
                if a == "-v":
                    src = argv[i + 1].split(":")[0]
                    with open(os.path.join(src, "probe"), encoding="utf-8") as f:
                        return 0, f.read(), ""
        raise AssertionError(f"不認得的 docker run：{argv}")


class NoRealProcess:
    """mixin：測試期間任何啟動 docker 的 subprocess 呼叫都視為「呼叫了真實 docker」而失敗（git 等其他程式照常執行）。"""

    def block_processes(self):
        for name in ("run", "Popen", "check_output", "call", "check_call"):
            real = getattr(subprocess, name)

            def guard(*a, _real=real, **kw):
                cmd = a[0] if a else kw.get("args")
                first = cmd[0] if isinstance(cmd, (list, tuple)) and cmd else str(cmd).split()[0] if cmd else ""
                if os.path.basename(str(first)) in ("docker", "podman"):
                    raise AssertionError("測試不得呼叫真實 docker")
                return _real(*a, **kw)
            p = mock.patch.object(subprocess, name, side_effect=guard)
            p.start()
            self.addCleanup(p.stop)
