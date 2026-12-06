import json
import os
import shutil
import tempfile
import unittest

import _paths  # noqa: F401
import dockerenv  # noqa: E402
import sandbox  # noqa: E402
from fake_docker import FakeDocker, NoRealProcess, info_json  # noqa: E402,F401

DOCKERFILE = "FROM ubuntu:24.04 AS devel-base\nRUN true\nFROM devel-base AS devel\nRUN true\n"
CFG = {"sandbox": {"enabled": True, "base_image": "proj:devel"}}


def consent_file(ws):
    return sandbox.consent_path(ws)


def write_consent(ws, value=None, raw=None, **overrides):
    path = consent_file(ws)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    body = {"key": sandbox.CONSENT_KEY, "value": value}
    body.update(overrides)
    with open(path, "w", encoding="utf-8") as f:
        f.write(raw if raw is not None else json.dumps(body, ensure_ascii=False, indent=2) + "\n")
    return path


def valid_value(**info_kw):
    return sandbox.consent_value(json.loads(info_json(rootless=False, **info_kw)), {})


class SandboxCase(NoRealProcess, unittest.TestCase):
    def setUp(self):
        self.block_processes()
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.ws = os.path.join(self.tmp, "p_ws")
        self.src = os.path.join(self.ws, "src")
        os.makedirs(self.src)
        self.dockerfile(DOCKERFILE)

    def dockerfile(self, text, rel="Dockerfile"):
        path = os.path.join(self.src, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    def pf(self, fake, cfg=None, **kw):
        return sandbox.preflight(CFG if cfg is None else cfg, self.ws, run=fake, env={}, **kw)
