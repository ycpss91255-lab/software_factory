"""Shared fixtures for the sandbox image tests (#281): fake CLI archives, fake versions, fake fetcher."""
import _paths  # noqa: F401
import gzip
import hashlib
import io
import os
import tarfile

import sandbox_image  # noqa: E402

MEMBERS = {"claude": "package/claude", "codex": "package/vendor/bin/codex", "agy": "antigravity"}


def archive_bytes(name):
    """Same bytes on every call: the gzip header carries mtime=0, not the clock (#329: pinned sha512 vs. a later download)."""
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0) as gz, tarfile.open(fileobj=gz, mode="w") as tf:
        data = (name + "-binary").encode()
        info = tarfile.TarInfo(MEMBERS[name])
        info.size, info.mode = len(data), 0o644
        tf.addfile(info, io.BytesIO(data))
        extra = tarfile.TarInfo("package/README.md")
        extra.size = 1
        tf.addfile(extra, io.BytesIO(b"x"))
    return buf.getvalue()


def fake_versions(tamper=None):
    out = {}
    for i, n in enumerate(sandbox_image.CLIS):
        out[n] = {"version": f"1.{i}.0", "url": f"https://example.invalid/{n}/1.{i}.0/{n}.tgz",
                  "sha512": hashlib.sha512(archive_bytes(n)).hexdigest(), "member": MEMBERS[n]}
    if tamper:
        out[tamper]["sha512"] = "0" * 128
    return out


class Fetcher:
    def __init__(self):
        self.urls = []

    def __call__(self, url, dest):
        self.urls.append(url)
        name = [n for n in sandbox_image.CLIS if f"/{n}/" in url][0]
        with open(dest, "wb") as f:
            f.write(archive_bytes(name))


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def real_dockerfile():
    return read(sandbox_image.DOCKERFILE)
