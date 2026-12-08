import io
import json
import os
import shutil
import subprocess
import sys
import unittest
from unittest import mock

from init_helpers import CHAIN_CFG, WsCase, complete_marker, init

import use_check
import ws_harness

NAME = "ws-harness"
APP = os.path.join(".herdr-tracks", "app")


def git(d, *a):
    return subprocess.run(["git", "-C", d, "-c", "user.name=t", "-c", "user.email=t@users.noreply.github.com", *a],
                          capture_output=True, text=True, check=True).stdout.strip()


def row(plan):
    return [i for i in plan["items"] if i["name"] == NAME][0]


class UseCheckContentTest(WsCase):
    def setUp(self):
        super().setUp()
        src = os.path.join(self.ws, "src")
        os.makedirs(src)
        git(src, "init", "-q", "-b", "main")
        complete_marker(self.ws, home=self.home)

    def p(self, *parts):
        return os.path.join(self.ws, *parts)

    def gate(self, cfg=CHAIN_CFG):
        err = io.StringIO()
        rc, res = use_check.gate(self.ws, cfg, err=err, home=self.home, env={}, logged_in=lambda a, h: True)
        return rc, res, err.getvalue()

    def assert_outdated(self, *words):
        rc, res, err = self.gate()
        self.assertIsNone(rc, res)
        self.assertTrue(res["outdated"], res)
        for w in words:
            self.assertIn(w, err)
        self.assertIn("init", res["hint"])
        return res

    def test_complete_harness_is_not_outdated(self):
        rc, res, err = self.gate()
        self.assertIsNone(rc, res)
        self.assertFalse(res["outdated"], res)
        self.assertEqual(err, "")

    def test_app_without_tools_is_reported_outdated(self):
        shutil.rmtree(self.p(APP, "tools"))
        self.assert_outdated(os.path.join(APP, "tools"))

    def test_missing_harness_json_is_outdated(self):
        os.remove(self.p(ws_harness.MANIFEST))
        self.assert_outdated(ws_harness.MANIFEST)

    def test_extra_file_in_app_is_outdated(self):
        with open(self.p(APP, "use", "stale_tool.py"), "w", encoding="utf-8") as f:
            f.write("print(1)\n")
        self.assert_outdated(os.path.join(APP, "use", "stale_tool.py"))

    def test_same_version_with_different_app_content_is_outdated(self):
        hook = self.p(APP, "hooks", "gh_explicit_account.py")
        with open(hook, "a", encoding="utf-8") as f:
            f.write("\n")
        self.assert_outdated(os.path.join(APP, "hooks", "gh_explicit_account.py"))

    def test_harness_json_without_app_records_is_outdated(self):
        with open(self.p(ws_harness.MANIFEST), "w", encoding="utf-8") as f:
            json.dump({"files": {}}, f)
        self.assert_outdated(ws_harness.MANIFEST)

    def test_bytecode_caches_are_not_extra_files(self):
        cache = self.p(APP, "use", "__pycache__")
        os.makedirs(cache, exist_ok=True)
        with open(os.path.join(cache, "use_check.cpython-312.pyc"), "wb") as f:
            f.write(b"\0")
        rc, res, err = self.gate()
        self.assertFalse(res["outdated"], res)
        self.assertEqual(err, "")

    def test_unreadable_install_source_only_warns(self):
        with mock.patch.object(ws_harness, "entries", side_effect=OSError("source unreadable")):
            rc, res, err = self.gate(dict(CHAIN_CFG, init={"outdated": "block"}))
        self.assertIsNone(rc, res)
        self.assertIn("not compared", err)

    def test_outdated_block_mode_blocks_on_content_drift(self):
        shutil.rmtree(self.p(APP, "tools"))
        rc, res, _ = self.gate(dict(CHAIN_CFG, init={"outdated": "block"}))
        self.assertEqual(rc, use_check.USE_BLOCKED_EXIT, res)
        self.assertIn(os.path.join(APP, "tools"), " ".join(res["problems"]))


class AppRunDriftTest(WsCase):
    def setUp(self):
        super().setUp()
        complete_marker(self.ws)

    def drift_from_app(self):
        shared = os.path.join(self.ws, APP, "shared")
        code = ("import json, sys; sys.path.insert(0, sys.argv[1]); import ws_harness; "
                "print(json.dumps(ws_harness.drift(sys.argv[2])))")
        p = subprocess.run([sys.executable, "-I", "-c", code, shared, self.ws], capture_output=True, text=True,
                           env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)

    def test_app_copy_compares_against_the_recorded_install_source(self):
        self.assertEqual(self.drift_from_app(), [])
        shutil.rmtree(os.path.join(self.ws, APP, "tools"))
        self.assertTrue(any(r.startswith(os.path.join(APP, "tools")) for r in self.drift_from_app()))


class InitContentTest(WsCase):
    def setUp(self):
        super().setUp()
        plan = self.go(dry_run=False, consent=True)
        self.assertEqual(row(plan)["state"], "done")

    def go(self, **kw):
        return init.run(self.ws, home=self.home, only=[NAME], **kw)

    def test_harness_json_records_app_files(self):
        with open(os.path.join(self.ws, ws_harness.MANIFEST), encoding="utf-8") as f:
            files = json.load(f)["files"]
        self.assertIn(os.path.join(APP, "hooks", "gh_explicit_account.py"), files)

    def test_app_without_tools_is_not_done(self):
        shutil.rmtree(os.path.join(self.ws, APP, "tools"))
        self.assertEqual(row(self.go())["state"], "missing")

    def test_extra_app_file_is_listed_and_removed_on_apply(self):
        extra = os.path.join(self.ws, APP, "use", "stale_tool.py")
        with open(extra, "w", encoding="utf-8") as f:
            f.write("print(1)\n")
        plan = self.go()
        self.assertEqual(row(plan)["state"], "missing")
        self.assertIn(os.path.join(APP, "use", "stale_tool.py"), row(plan)["detail"])
        self.assertTrue(os.path.exists(extra))
        plan = self.go(dry_run=False, consent=True)
        self.assertEqual(row(plan)["state"], "done")
        self.assertFalse(os.path.exists(extra))

    def test_harness_json_without_app_records_is_not_done(self):
        man = os.path.join(self.ws, ws_harness.MANIFEST)
        with open(man, encoding="utf-8") as f:
            d = json.load(f)
        d["files"] = {k: v for k, v in d["files"].items() if not k.startswith(APP)}
        with open(man, "w", encoding="utf-8") as f:
            json.dump(d, f)
        self.assertEqual(row(self.go())["state"], "missing")


if __name__ == "__main__":
    unittest.main()
