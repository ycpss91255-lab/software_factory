"""claude agent 一律關閉提示建議（#356）：啟動參數、pane 環境變數、送訊息前清空輸入框、讀畫面忽略輸入框。

強制方式（程式）：herdr_drive.start_args（claude）固定帶 `--settings {"promptSuggestionEnabled":false}`；
coordinator.dispatch 啟動 claude lead 時也帶同一組參數；pane_init_cmd 設 CLAUDE_CODE_ENABLE_PROMPT_SUGGESTION=false；
對 agent 送訊息一律經 herdr_drive.prompt_agent（claude 先讀畫面：有核准提示不清空也不送；輸入框有字就重複 ctrl+u 到清空為止，有上限）；strip_input_box 去掉 claude 輸入框內未送出的文字。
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
            lead.launch(7, "cfg.toml", "ws1", "/w/src", "acct", coordinator="coord-main", herdr=h, sleep=lambda s: None, box=box)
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
            coordinator.dispatch(7, run, cwd="/w/src", kind=kind, box=box)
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
            coordinator.dispatch(7, run, cwd="C:/w/src", machine="win", box=box)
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
 Read file

   Read(/etc/hostname)

 Allow this read outside the working directories?
 ❯ 1. Yes, allow reading from this directory (always)
   2. No, and don't ask again
   3. No, ask again next time
   4. Yes, but ask again next time
────────────────────────────────────────────────────────────
"""


RULE = "─" * 60


def box_screen(*lines):
    """claude 畫面：輸入框內是 lines（空 tuple 表示空輸入框）。"""
    body = [f"❯ {lines[0]}" if lines else "❯"] + [f"  {x}" for x in lines[1:]]
    return "\n".join(["● 上一輪的輸出", "", RULE, *body, RULE, "  Opus | Ctx 3%"]) + "\n"


class FakeAgent:
    """假 agent：每次 ctrl+u 依 claude 實測行為刪掉一點（先清最後一行的內容，再刪掉換行）。"""
    def __init__(self, lines, dialog=False, stuck=False):
        self.lines, self.dialog, self.stuck, self.calls, self.pending_nl = list(lines), dialog, stuck, [], False

    def read(self):
        return APPROVAL_SCREEN if self.dialog else box_screen(*self.lines)

    def call(self, argv):
        self.calls.append(list(argv))
        if argv[1] == "send-keys" and self.lines and not self.stuck:
            if self.lines[-1]:
                self.lines[-1] = ""
            else:
                self.lines.pop()
            if self.lines == [""]:
                self.lines = []
        return {"ok": True}


class ClearInputTest(unittest.TestCase):
    def send(self, agent, kind="claude"):
        return hd.prompt_agent(agent.call, agent.read, "i7-claude-lead", "hi", "--wait", kind=kind, sleep=lambda s: None)

    def test_residual_text_cleared_before_prompt(self):
        ag = FakeAgent(["coordinator：接受 reviewer 建議"])
        r = self.send(ag)
        self.assertEqual(r, {"result": {"ok": True}})
        self.assertEqual(ag.calls, [["agent", "send-keys", "i7-claude-lead", "ctrl+u"],
                                    ["agent", "prompt", "i7-claude-lead", "hi", "--wait"]])

    def test_multi_line_input_cleared_until_empty(self):
        ag = FakeAgent(["one", "two", "three"])
        self.send(ag)
        keys = [c for c in ag.calls if c[1] == "send-keys"]
        self.assertEqual(len(keys), 5)              # 3 行：清內容 3 次＋刪換行 2 次
        self.assertEqual(ag.calls[-1][1], "prompt")

    def test_empty_box_no_keys(self):
        ag = FakeAgent([])
        self.send(ag)
        self.assertEqual(ag.calls, [["agent", "prompt", "i7-claude-lead", "hi", "--wait"]])

    def test_dialog_present_no_keys_no_prompt(self):
        """繞過：核准提示在畫面上時送 ctrl+u 或 prompt 都會失敗。"""
        ag = FakeAgent(["x"], dialog=True)
        r = self.send(ag)
        self.assertEqual(r, {"waiting": "approval_prompt"})
        self.assertEqual(ag.calls, [])

    def test_uncleared_input_is_never_sent(self):
        ag = FakeAgent(["殘留"], stuck=True)
        r = self.send(ag)
        self.assertEqual(r, {"waiting": "input_not_cleared"})
        self.assertEqual(len(ag.calls), hd.CLEAR_MAX)
        self.assertFalse([c for c in ag.calls if c[1] == "prompt"])

    def test_unverified_kinds_do_not_get_keys(self):
        ag = FakeAgent(["x"])
        self.send(ag, kind="agy")
        self.assertEqual(ag.calls, [["agent", "prompt", "i7-claude-lead", "hi", "--wait"]])

    def test_lead_launch_clears_before_prompt_and_refuses_on_dialog(self):
        for dialog in (False, True):
            calls, lines = [], ["殘留"]

            def h(*argv, **kw):
                calls.append(argv)
                j = " ".join(argv)
                if "tab list" in j:
                    return {"result": {"tabs": []}}
                if "tab create" in j:
                    return {"result": {"tab": {"tab_id": "t1"}, "root_pane": {"pane_id": "p1"}}}
                if argv[:2] == ("agent", "read"):
                    return {"raw": APPROVAL_SCREEN if dialog else box_screen(*lines)}
                if argv[:2] == ("agent", "send-keys"):
                    lines.clear()
                return {}
            with tempfile.TemporaryDirectory() as box, mock.patch.object(hd.time, "sleep"):
                if dialog:
                    with self.assertRaises(RuntimeError):
                        lead.launch(7, "cfg.toml", "ws1", "/w/src", "acct", coordinator="coord-main", herdr=h, sleep=lambda s: None, box=box)
                else:
                    lead.launch(7, "cfg.toml", "ws1", "/w/src", "acct", coordinator="coord-main", herdr=h, sleep=lambda s: None, box=box)
            f = [list(c) for c in calls if c[:2] in (("agent", "send-keys"), ("agent", "prompt"))]
            if dialog:
                self.assertEqual(f, [])
            else:
                self.assertEqual(f[0], ["agent", "send-keys", "i7-claude-lead", "ctrl+u"])
                self.assertEqual(f[1][:3], ["agent", "prompt", "i7-claude-lead"])

    def test_coordinator_dispatch_and_forward(self):
        calls, state = [], {"lines": ["殘留"], "dialog": False}

        def run(argv):
            calls.append(list(argv))
            j = " ".join(argv)
            if "tab list" in j:
                return 0, '{"result":{"tabs":[]}}'
            if "tab create" in j:
                return 0, '{"result":{"tab":{"tab_id":"t1"},"root_pane":{"pane_id":"p1"}}}'
            if "agent read" in j:
                return 0, APPROVAL_SCREEN if state["dialog"] else box_screen(*state["lines"])
            if "send-keys" in argv:
                state["lines"] = []
            return 0, "{}"
        with tempfile.TemporaryDirectory() as box, mock.patch.object(hd.time, "sleep"):
            coordinator.dispatch(7, run, cwd="/w/src", box=box)
            state["lines"] = ["又一段"]
            coordinator.forward_reply(7, "選 B", run, machine="M")
            f = [c for c in calls if "send-keys" in c or "prompt" in c]
            self.assertEqual(f[0], ["agent", "send-keys", "i7-claude-lead", "ctrl+u"])
            self.assertEqual(f[1][:3], ["agent", "prompt", "i7-claude-lead"])
            self.assertEqual(f[2], ["--machine", "M", "agent", "send-keys", "i7-claude-lead", "ctrl+u"])
            self.assertEqual(f[3], ["--machine", "M", "agent", "prompt", "i7-claude-lead", "選 B"])
            state["dialog"], n = True, len(calls)
            rc, out = coordinator.forward_reply(7, "選 C", run)
            self.assertNotEqual(rc, 0)
            self.assertIn("approval_prompt", out)
            self.assertFalse([c for c in calls[n:] if "send-keys" in c or "prompt" in c])

    def test_agent_prompt_only_via_helper(self):
        """繞過：自己組 `agent prompt` 呼叫（不經 prompt_agent、不先看畫面與清空輸入框）就失敗。
        沒有例外：給 coordinator 的通知已改走 <box>/notify.jsonl（#368），不再有任何檔案對 coordinator 組 agent prompt。"""
        rx = re.compile(r"""["']agent["']\s*,\s*["']prompt["']\s*,""")
        found = {fn for fn, p in _paths.code_files() if rx.search(open(p, encoding="utf-8").read())}
        self.assertEqual(found, {"herdr_drive.py"})
        src = open(os.path.join(os.path.dirname(hd.__file__), "herdr_drive.py"), encoding="utf-8").read()
        self.assertEqual(len(rx.findall(src)), 1, "herdr_drive 只能在 prompt_agent 組 agent prompt")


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

    def test_coordinator_no_longer_reads_report_lines_from_screens(self):
        self.assertFalse(hasattr(coordinator, "final_report"))   # 狀態以 forge 為準（#371）

    def test_classify_block_ignores_input_box(self):
        scr = CLAUDE_SCREEN.replace("coordinator：接受 reviewer 建議", "please sign in")
        self.assertEqual(hd.classify_block(scr)["reason"], "unknown")


if __name__ == "__main__":
    unittest.main()
