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
    def __init__(self, rootless=True, ident="AAAA:BBBB:CCCC", libc="glibc", image_local=True, path_mode="ok",
                 reachable=True, missing_binary=False, boom=None, info_text=None, no_dockerfile=False,
                 agent_image="ok", base_image="proj:devel", build_rc=0, inject_labels=None):
        self.rootless, self.ident, self.libc, self.image_local = rootless, ident, libc, image_local
        self.path_mode, self.reachable, self.missing_binary, self.boom, self.info_text = path_mode, reachable, missing_binary, boom, info_text
        self.no_dockerfile = no_dockerfile
        self.agent_image, self.base_image, self.build_rc, self.inject_labels = agent_image, base_image, build_rc, inject_labels
        self.image_labels, self.build_context = None, None
        self.calls = []

    def builds(self):
        return [c for c in self.calls if c and c[0] == "build"]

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
        if argv[:2] == ["image", "inspect"]:
            return self._inspect(argv)
        if argv[0] == "build":
            return self._build(argv)
        raise AssertionError(f"預檢不該呼叫這個 docker 指令：{argv}")

    def _expected(self):
        import sandbox_image
        with open(sandbox_image.DOCKERFILE, encoding="utf-8") as f:
            return sandbox_image.expected_labels(self.base_image, sandbox_image.load_versions(), f.read())

    def _inspect(self, argv):
        if self.image_labels is not None:
            labels = dict(self.image_labels)
        elif self.agent_image == "absent":
            return 1, "", "Error: No such image: " + argv[-1]
        else:
            labels = self._expected()
            if self.agent_image == "outdated":
                labels["herdr-tracks.cli.claude"] = "0.0.1"
            elif self.agent_image == "issue-label":
                labels["herdr-tracks.issue"] = "5"
            elif self.agent_image == "no-shared":
                labels.pop("herdr-tracks.shared")
        return 0, json.dumps(labels) + "\n", ""

    def _build(self, argv):
        ctx = argv[-1]
        self.build_context = sorted(os.listdir(ctx)) if os.path.isdir(ctx) else None
        if self.build_rc:
            return self.build_rc, "", "build failed"
        labels = {}
        for i, a in enumerate(argv):
            if a == "--label":
                k, _, v = argv[i + 1].partition("=")
                labels[k] = v
        labels.update(self.inject_labels or {})
        self.image_labels = labels
        return 0, "built\n", ""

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
