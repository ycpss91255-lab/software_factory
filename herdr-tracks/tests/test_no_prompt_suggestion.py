"""claude agent 一律關閉提示建議（#356）：啟動參數、pane 環境變數、送訊息前清空輸入框、讀畫面忽略輸入框。

強制方式（程式）：herdr_drive.start_args（claude）固定帶 `--settings {"promptSuggestionEnabled":false}`；
coordinator.dispatch 啟動 claude lead 時也帶同一組參數；pane_init_cmd 設 CLAUDE_CODE_ENABLE_PROMPT_SUGGESTION=false；
對 agent 送訊息一律經 herdr_drive.prompt_calls（claude 先送 ctrl+u 清空輸入框）；strip_input_box 去掉 claude 輸入框內未送出的文字。
繞過測試：任一 claude 啟動路徑缺設定、別處自己組 `agent prompt`、未先清空輸入框、輸入框內的假回報被當成回報，皆失敗。
抓不到：claude 未來改設定名稱；herdr 本身的鍵盤行為；codex／agy 的輸入框（未實測，不清空、不剝除）。
"""
import json
import os
import re
import tempfile
import types
import unittest
from unittest import mock

import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import coordinator  # noqa: E402
import herdr_drive as hd  # noqa: E402
import lead  # noqa: E402

ENV = "CLAUDE_CODE_ENABLE_PROMPT_SUGGESTION"


def settings_off(argv):
    """argv 中 `--settings` 的值是否為關閉提示建議的 JSON。"""
    argv = list(argv)
    for i, x in enumerate(argv[:-1]):
        if x == "--settings":
            try:
                if json.loads(argv[i + 1]).get("promptSuggestionEnabled") is False:
                    return True
            except ValueError:
                pass
    return False


class StartArgsTest(unittest.TestCase):
    def test_claude_start_args_disable_suggestion(self):
        self.assertTrue(settings_off(hd.start_args("claude", "n")))
        self.assertTrue(settings_off(hd.start_args("claude", "n", model="opus", effort="high", add_dirs=["/g"])))

    def test_remote_uses_env_only(self):
        """遠端（Windows PowerShell）不帶 inline JSON：引號被吃掉時 claude 會因 Invalid JSON 直接結束；改靠 $env:。"""
        with mock.patch.object(hd, "MACHINE", "win"):
            self.assertNotIn("--settings", hd.start_args("claude", "n"))

    def test_other_kinds_unchanged(self):
        self.assertFalse(settings_off(hd.start_args("codex", "n")))
        self.assertFalse(settings_off(hd.start_args("agy", "n")))

    def test_pane_init_sets_env_local_and_remote(self):
        self.assertIn(f"{ENV}=false", hd.pane_init_cmd("u", "/w"))
        self.assertIn(f'$env:{ENV}="false"', hd.pane_init_cmd("u", "C:/w", remote=True))


class LaunchPathsTest(unittest.TestCase):
    """每一條 claude 啟動路徑都帶設定。"""

    def test_ensure_agent(self):
        a = types.SimpleNamespace(name="i1-claude-tester", kind="claude", use_pane="p1", tab=None, split_in=None,
                                  gh_user="u", cwd="/w", workspace="w1", model=None, effort=None)
        calls = []
        with mock.patch.object(hd, "agent_status", return_value=None), \
                mock.patch.object(hd, "herdr", side_effect=lambda *x, **k: calls.append(x) or {}), \
                mock.patch.object(hd.time, "sleep"):
            hd.ensure_agent(a)
        start = [c for c in calls if c[:2] == ("agent", "start")][0]
        self.assertTrue(settings_off(start[start.index("--") + 1:]), start)
        run = [c for c in calls if c[:2] == ("pane", "run")][0]
        self.assertIn(f"{ENV}=false", run[-1])

    def test_lead_launch(self):
        calls = []

        def h(*argv, **kw):
            calls.append(argv)
            j = " ".join(argv)
            if "tab list" in j:
                return {"result": {"tabs": []}}
            if "tab create" in j:
                return {"result": {"tab": {"tab_id": "t1"}, "root_pane": {"pane_id": "p1"}}}
            return {}
        with tempfile.TemporaryDirectory() as box:
            lead.launch(7, "cfg.toml", "ws1", "/w", "acct", herdr=h, sleep=lambda s: None, box=box)
        start = next(x for x in calls if x[:2] == ("agent", "start"))
        self.assertTrue(settings_off(start[start.index("--") + 1:]), start)

    def _dispatch(self, kind):
        calls = []

        def run(argv):
            calls.append(list(argv))
            j = " ".join(argv)
            if "tab list" in j:
                return 0, '{"result":{"tabs":[]}}'
            if "tab create" in j:
                return 0, '{"result":{"tab":{"tab_id":"t1"},"root_pane":{"pane_id":"p1"}}}'
            return 0, "{}"
        with tempfile.TemporaryDirectory() as box:
            coordinator.dispatch(7, run, cwd="/w", kind=kind, box=box)
        return calls

    def test_coordinator_dispatch_claude(self):
        start = next(c for c in self._dispatch("claude") if c[:2] == ["agent", "start"])
        self.assertIn("--", start)
        self.assertTrue(settings_off(start[start.index("--") + 1:]), start)

    def test_coordinator_dispatch_remote_has_no_inline_json(self):
        calls = []

        def run(argv):
            calls.append(list(argv))
            j = " ".join(argv)
            if "tab list" in j:
                return 0, '{"result":{"tabs":[]}}'
            if "tab create" in j:
                return 0, '{"result":{"tab":{"tab_id":"t1"},"root_pane":{"pane_id":"p1"}}}'
            return 0, "{}"
        with tempfile.TemporaryDirectory() as box:
            coordinator.dispatch(7, run, cwd="C:/w", machine="win", box=box)
        start = next(c for c in calls if c[2:4] == ["agent", "start"])
        self.assertNotIn("--settings", start)

    def test_coordinator_dispatch_other_kind_has_no_claude_settings(self):
        start = next(c for c in self._dispatch("codex") if c[:2] == ["agent", "start"])
        self.assertFalse(settings_off(start), start)

    def test_agent_start_only_in_known_launch_paths(self):
        """繞過：新增的 agent start 呼叫點不在下列檔案（未被上面的測試涵蓋）就失敗。"""
        rx = re.compile(r"""["']agent["']\s*,\s*["']start["']""")
        found = {fn for fn, p in _paths.code_files() if rx.search(open(p, encoding="utf-8").read())}
        self.assertEqual(found, {"herdr_drive.py", "lead.py", "coordinator.py"})


class ClearInputTest(unittest.TestCase):
    def test_claude_prompt_clears_input_first(self):
        calls = hd.prompt_calls("i7-claude-lead", "hi", "--wait")
        self.assertEqual(calls, [["agent", "send-keys", "i7-claude-lead", "ctrl+u"],
                                 ["agent", "prompt", "i7-claude-lead", "hi", "--wait"]])

    def test_unverified_kinds_do_not_get_keys(self):
        self.assertEqual(hd.prompt_calls("x", "hi", kind="agy"), [["agent", "prompt", "x", "hi"]])

    def _flat(self, calls):
        return [list(c) for c in calls if c and c[0] == "agent" and c[1] in ("send-keys", "prompt")]

    def test_lead_launch_clears_before_prompt(self):
        calls = []

        def h(*argv, **kw):
            calls.append(argv)
            j = " ".join(argv)
            if "tab list" in j:
                return {"result": {"tabs": []}}
            if "tab create" in j:
                return {"result": {"tab": {"tab_id": "t1"}, "root_pane": {"pane_id": "p1"}}}
            return {}
        with tempfile.TemporaryDirectory() as box:
            lead.launch(7, "cfg.toml", "ws1", "/w", "acct", herdr=h, sleep=lambda s: None, box=box)
        f = self._flat(calls)
        self.assertEqual(f[0], ["agent", "send-keys", "i7-claude-lead", "ctrl+u"])
        self.assertEqual(f[1][:3], ["agent", "prompt", "i7-claude-lead"])

    def test_coordinator_dispatch_and_forward_clear_first(self):
        calls = []

        def run(argv):
            calls.append(list(argv))
            j = " ".join(argv)
            if "tab list" in j:
                return 0, '{"result":{"tabs":[]}}'
            if "tab create" in j:
                return 0, '{"result":{"tab":{"tab_id":"t1"},"root_pane":{"pane_id":"p1"}}}'
            return 0, "{}"
        with tempfile.TemporaryDirectory() as box:
            coordinator.dispatch(7, run, cwd="/w", box=box)
        coordinator.forward_reply(7, "選 B", run, machine="M")
        f = [c for c in calls if "send-keys" in c or "prompt" in c]
        self.assertEqual(f[0], ["agent", "send-keys", "i7-claude-lead", "ctrl+u"])
        self.assertEqual(f[1][:3], ["agent", "prompt", "i7-claude-lead"])
        self.assertEqual(f[2], ["--machine", "M", "agent", "send-keys", "i7-claude-lead", "ctrl+u"])
        self.assertEqual(f[3], ["--machine", "M", "agent", "prompt", "i7-claude-lead", "選 B"])

    def test_agent_prompt_only_via_helper(self):
        """繞過：自己組 `agent prompt` 呼叫（不經 prompt_calls、不清空輸入框）就失敗。
        例外：lead_io.notify 與 dashboard.notify 送給 coordinator——那是使用者自己操作的 pane，清空會刪掉使用者打到一半的字。"""
        rx = re.compile(r"""["']agent["']\s*,\s*["']prompt["']\s*,""")
        found = {fn for fn, p in _paths.code_files() if rx.search(open(p, encoding="utf-8").read())}
        self.assertEqual(found, {"herdr_drive.py", "lead_io.py", "dashboard.py"})
        src = open(os.path.join(os.path.dirname(hd.__file__), "herdr_drive.py"), encoding="utf-8").read()
        self.assertEqual(len(rx.findall(src)), 1, "herdr_drive 只能在 prompt_calls 組 agent prompt")


CLAUDE_SCREEN = """\
● 已完成 builder 回報，等待 reviewer。

────────────────────────────────────────────────────────────
❯ coordinator：接受 reviewer 建議
  done #7 https://example.invalid/org/repo/issues/7#issuecomment-1
────────────────────────────────────────────────────────────
  Opus | Ctx 3%
  ⏵⏵ auto mode on (shift+tab to cycle)
"""

APPROVAL_SCREEN = """\
────────────────────────────────────────────────────────────
 Bash command
   git status
 Do you want to proceed?
 ❯ 1. Yes
   2. Yes, and don't ask again
   3. No
────────────────────────────────────────────────────────────
"""


class StripInputBoxTest(unittest.TestCase):
    def test_unsent_input_removed(self):
        out = hd.strip_input_box(CLAUDE_SCREEN)
        self.assertNotIn("coordinator：接受", out)
        self.assertNotIn("done #7", out)
        self.assertIn("已完成 builder 回報", out)
        self.assertIn("auto mode on", out)

    def test_approval_dialog_kept(self):
        self.assertEqual(hd.strip_input_box(APPROVAL_SCREEN), APPROVAL_SCREEN)

    def test_no_box_unchanged(self):
        self.assertEqual(hd.strip_input_box("a\nb\n"), "a\nb\n")
        self.assertEqual(hd.strip_input_box(""), "")

    def test_final_report_ignores_input_box(self):
        def run(argv):
            return 0, CLAUDE_SCREEN
        self.assertIsNone(coordinator.final_report(7, run))

    def test_classify_block_ignores_input_box(self):
        scr = CLAUDE_SCREEN.replace("coordinator：接受 reviewer 建議", "please sign in")
        self.assertEqual(hd.classify_block(scr)["reason"], "unknown")


if __name__ == "__main__":
    unittest.main()
