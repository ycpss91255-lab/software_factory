"""lead 啟動也等 shell 就緒（#363）：lead.launch 與 coordinator.dispatch 共用 herdr_drive.wait_shell_ready（#361），
標記出現後才 agent start；逾時關閉 pane 並回報 shell 未就緒。原始碼掃描：任何 `agent start` 之前都要經過就緒等待。"""
import ast
import json
import os
import re
import tempfile
import unittest
from unittest import mock

import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import coordinator  # noqa: E402
import herdr_drive as hd  # noqa: E402
import lead  # noqa: E402
import team_layout as tl  # noqa: E402
from test_shell_ready import READY_AT, SlowShellHerdr  # noqa: E402

START = re.compile(r"""["']agent["']\s*,\s*["']start["']""")
READY_CALL = "wait_shell_ready("


def unready_starts(src):
    """回傳沒有先經過 wait_shell_ready 的 `agent start` 所在函式名稱（以最外層函式為單位，就緒等待須寫在 start 之前）。"""
    bad = []
    for node in ast.parse(src).body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        seg = ast.get_source_segment(src, node) or ""
        for m in START.finditer(seg):
            if READY_CALL not in seg[:m.start()]:
                bad.append(node.name)
    return bad


def slot(pane="pL"):
    return mock.patch.object(tl, "ensure_slot", return_value={"pane_id": pane, "tab_id": "t", "created": True,
                                                              "warnings": []})


def adapt(fake):
    """SlowShellHerdr（herdr(*args) 介面）轉成 coordinator 的 run(argv)->(rc, out)。"""
    def run(argv):
        argv = list(argv)
        if argv[:1] == ["--machine"]:
            argv = argv[2:]
        r = fake(*argv, check=False)
        return (1, json.dumps(r["error"])) if isinstance(r, dict) and "error" in r else (0, json.dumps(r or {}))
    return run


def launch(fake):
    with slot(), tempfile.TemporaryDirectory() as box, mock.patch.object(hd, "prompt_agent", return_value={"result": {}}):
        lead.launch(7, "cfg.toml", "ws1", "/w/src", "acct", coordinator="coord-main", herdr=fake, sleep=fake.sleep, box=box)


def dispatch(fake, machine=None):
    with slot(), tempfile.TemporaryDirectory() as box, \
            mock.patch.object(hd.time, "sleep", side_effect=fake.sleep), \
            mock.patch.object(hd, "prompt_agent", return_value={"result": {}}):
        coordinator.dispatch(7, adapt(fake), cwd="/w/src", machine=machine, box=box)


class LeadLaunchReadyTest(unittest.TestCase):
    def test_launch_starts_only_after_marker(self):
        fake = SlowShellHerdr()
        launch(fake)
        starts = fake.times("agent", "start")
        self.assertEqual(len(starts), 1)
        self.assertGreaterEqual(starts[0], READY_AT, "shell 尚未就緒就送出 lead 的 agent start")

    def test_launch_marker_never_appears_closes_pane_and_never_starts(self):
        fake = SlowShellHerdr(executes=False)
        with self.assertRaises(hd.ShellNotReady):
            launch(fake)
        self.assertEqual(fake.times("agent", "start"), [])
        self.assertTrue([a for _, a in fake.calls if a[:3] == ("pane", "close", "pL")], fake.calls)

    def test_dispatch_starts_only_after_marker_local_and_remote(self):
        for machine in (None, "win"):
            fake = SlowShellHerdr()
            dispatch(fake, machine)
            self.assertGreaterEqual(fake.times("agent", "start")[0], READY_AT, machine)

    def test_dispatch_marker_never_appears_closes_pane(self):
        fake = SlowShellHerdr(executes=False)
        with self.assertRaises(hd.ShellNotReady):
            dispatch(fake)
        self.assertEqual(fake.times("agent", "start"), [])
        self.assertTrue([a for _, a in fake.calls if a[:3] == ("pane", "close", "pL")])


class SourceScanTest(unittest.TestCase):
    def test_every_agent_start_goes_through_ready_wait(self):
        bad = {}
        for fn, p in _paths.code_files():
            with open(p, encoding="utf-8") as f:
                src = f.read()
            if START.search(src):
                got = unready_starts(src)
                if got:
                    bad[fn] = got
        self.assertEqual(bad, {})

    def test_bypass_start_without_wait_is_caught(self):
        src = 'def go(h, p):\n    h("pane", "run", p, "x")\n    h("agent", "start", "n", "--pane", p)\n'
        self.assertEqual(unready_starts(src), ["go"])

    def test_bypass_wait_after_start_is_caught(self):
        src = 'def go(h, p):\n    h("agent", "start", "n")\n    hd.wait_shell_ready(h, p, str)\n'
        self.assertEqual(unready_starts(src), ["go"])

    def test_wait_before_start_passes(self):
        src = 'def go(h, p):\n    hd.wait_shell_ready(h, p, str)\n    h("agent", "start", "n")\n'
        self.assertEqual(unready_starts(src), [])


if __name__ == "__main__":
    unittest.main()
