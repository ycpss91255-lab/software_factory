"""SF 自己的 devel stage Dockerfile（#344）：讓 Pilot 能啟用 [sandbox]。

- sandbox 預檢的 devel stage 偵測（find_devel_dockerfile）對 SF 的 checkout 判為通過，且找到的是 repo 根目錄的 Dockerfile。
- devel stage 的基底是 glibc（Debian／Ubuntu），並安裝 python3 與 git。預檢的 libc 檢查要在本機映像內跑（測試不建置映像），
  所以這裡以靜態方式解析 Dockerfile 的 FROM 鏈；容器內實際執行行為由 Pilot 驗證。
- 繞過測試：移除 devel stage、或把基底改成 musl（alpine）時，同一組檢查必須失敗。
"""
import os
import re
import shutil
import tempfile
import unittest

import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import sandbox  # noqa: E402

SF_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
SF_DOCKERFILE = os.path.join(SF_ROOT, "Dockerfile")
GLIBC_REPOS = ("debian", "ubuntu")
FROM_RX = re.compile(r"^\s*FROM\s+(?:--\S+\s+)*(\S+)(?:\s+AS\s+(\S+))?\s*(?:#.*)?$", re.I)


def stages(text):
    """[(image, stage name or "")] in order, from the FROM lines."""
    out = []
    for line in text.splitlines():
        m = FROM_RX.match(line)
        if m:
            out.append((m.group(1), (m.group(2) or "").lower()))
    return out


def devel_base(text):
    """The external image the devel stage is built on (following FROM <earlier stage>); None if there is no devel stage."""
    st = stages(text)
    by_name = {name: image for image, name in st if name}
    if "devel" not in by_name:
        return None
    image, seen = by_name["devel"], set()
    while image.lower() in by_name and image.lower() not in seen:
        seen.add(image.lower())
        image = by_name[image.lower()]
    return image


def is_glibc_base(image):
    """Static libc judgement of a base image reference: only Debian / Ubuntu without an alpine/musl tag counts as glibc."""
    if not image or "$" in image:
        return False
    ref = image.split("@", 1)[0]
    name, _, tag = ref.rpartition(":") if ":" in ref.rsplit("/", 1)[-1] else (ref, "", "")
    repo = name.rsplit("/", 1)[-1].lower()
    return repo in GLIBC_REPOS and not re.search(r"alpine|musl", ref, re.I)


def devel_run_text(text):
    """All RUN instructions (continuations joined) of the stages from the devel base chain up to the devel stage."""
    runs, cur = {}, None
    joined = re.sub(r"\\\n", " ", text)
    for line in joined.splitlines():
        m = FROM_RX.match(line)
        if m:
            cur = (m.group(2) or "").lower()
            runs.setdefault(cur, [])
            continue
        if cur is not None and re.match(r"^\s*RUN\s", line, re.I):
            runs[cur].append(line)
    names = ["devel"]
    by_name = {name: image for image, name in stages(text) if name}
    nxt = by_name.get("devel", "").lower()
    while nxt in by_name and nxt not in names:
        names.append(nxt)
        nxt = by_name[nxt].lower()
    return "\n".join(r for n in names for r in runs.get(n, []))


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


class SfDockerfileTest(unittest.TestCase):
    def test_sandbox_devel_detection_passes_for_sf(self):
        self.assertEqual(sandbox.find_devel_dockerfile(SF_ROOT), SF_DOCKERFILE)

    def test_devel_stage_is_glibc_based(self):
        base = devel_base(read(SF_DOCKERFILE))
        self.assertIsNotNone(base)
        self.assertTrue(is_glibc_base(base), base)

    def test_devel_stage_installs_python3_and_git(self):
        runs = devel_run_text(read(SF_DOCKERFILE))
        for pkg in ("python3", "git"):
            self.assertRegex(runs, rf"(?<![\w.+-]){pkg}(?![\w.+-])", pkg)


class BypassTest(unittest.TestCase):
    """Removing the devel stage or switching to a musl base must fail the same checks."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.text = read(SF_DOCKERFILE)

    def write(self, text):
        with open(os.path.join(self.tmp, "Dockerfile"), "w", encoding="utf-8") as f:
            f.write(text)

    def test_copy_of_sf_dockerfile_is_detected(self):
        self.write(self.text)
        self.assertTrue(sandbox.find_devel_dockerfile(self.tmp))

    def test_without_devel_stage_detection_fails(self):
        stripped = re.sub(r"(?im)^(\s*FROM\s+(?:--\S+\s+)*\S+)\s+AS\s+devel\b", r"\1 AS build", self.text)
        self.assertNotEqual(stripped, self.text)
        self.write(stripped)
        self.assertIsNone(sandbox.find_devel_dockerfile(self.tmp))
        self.assertIsNone(devel_base(stripped))

    def test_musl_base_fails(self):
        base = devel_base(self.text)
        for musl in ("alpine:3.20", "python:3.12-alpine", "docker.io/library/alpine"):
            with self.subTest(musl):
                swapped = self.text.replace(base, musl)
                self.assertNotEqual(swapped, self.text)
                self.assertFalse(is_glibc_base(devel_base(swapped)))


class HelperTest(unittest.TestCase):
    def test_judgement_helpers(self):
        self.assertTrue(is_glibc_base("debian:bookworm-slim"))
        self.assertTrue(is_glibc_base("docker.io/library/ubuntu:24.04"))
        self.assertFalse(is_glibc_base("${BASE_IMAGE}"))
        self.assertFalse(is_glibc_base("busybox:musl"))
        self.assertEqual(devel_base("FROM ubuntu:24.04 AS devel-base\nFROM devel-base AS devel\n"), "ubuntu:24.04")
        self.assertIsNone(devel_base("FROM ubuntu:24.04 AS develop\n"))


if __name__ == "__main__":
    unittest.main()
