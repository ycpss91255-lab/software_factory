"""coordinator（#144）：與使用者互動的 main session 的邏輯。

只做四件事：以 herdr 派工與監控 lead、維護狀態表、轉述上報、轉交使用者回覆。
不讀 issue 內文與 PR diff；狀態只來自 lead 的一行回報（report.py）與 herdr agent 狀態。
herdr 以注入的 run(argv)->(rc, out) 呼叫（argv 不含 herdr 本身），測試用假的。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import report  # noqa: E402

STATE_BY_STATUS = {"done": "完成", "blocked": "被擋", "needs-decision": "需要決定"}
NOTIFY_STATES = ("完成", "被擋", "需要決定")
STATE_BY_AGENT = {"blocked": "被擋", "working": "進行中", "idle": "進行中", "unknown": "進行中"}


def lead_name(n):
    return f"i{n}-claude-lead"


def _h(machine, argv):
    return (["--machine", machine] if machine else []) + list(argv)


def dispatch(n, run, cwd, machine=None, kind="claude", workspace=None):
    """開 `i<n>` tab 並啟動該 issue 的 lead；prompt 只含 issue 編號。"""
    tab = ["tab", "create", "--cwd", cwd, "--label", f"i{n}", "--no-focus"]
    if workspace:
        tab += ["--workspace", workspace]
    run(_h(machine, tab))
    run(_h(machine, ["agent", "start", lead_name(n), "--kind", kind, "--timeout", "120000"]))
    run(_h(machine, ["agent", "prompt", lead_name(n), f"你是 issue #{n} 的 lead，依設定檔執行該 issue 的 workflow。"]))


def watch(n, run, machine=None, timeout_ms=600000):
    return run(_h(machine, ["agent", "wait", lead_name(n), "--timeout", str(timeout_ms)]))


def forward_reply(n, text, run, machine=None):
    """使用者的決定原文轉給 lead；記錄決策留言由 lead 負責（#124）。"""
    return run(_h(machine, ["agent", "prompt", lead_name(n), text]))


def relay_to_user(line):
    """lead 上報訊息（`needs-owner #<n> <url>`）轉成一句給使用者的請求，只含編號與連結。"""
    parts = (line or "").split()
    if len(parts) != 3 or parts[0] != report.LABEL or not parts[1].startswith("#") or not parts[1][1:].isdigit():
        raise ValueError(f"不是合法的上報訊息：{line!r}")
    return f"issue {parts[1]} 需要你決定，請見 {parts[2]}"


class StatusTable:
    def __init__(self):
        self.rows = {}
        self._pending = []

    def _set(self, n, state, now, url=None):
        row = self.rows.setdefault(n, {"state": None, "handoff_url": None, "updated": None})
        changed = row["state"] != state
        row["state"], row["updated"] = state, now
        if url:
            row["handoff_url"] = url
        if changed and state in NOTIFY_STATES:
            self._pending.append(f"#{n} {state}" + (f" {row['handoff_url']}" if row["handoff_url"] else ""))

    def dispatched(self, n, now):
        self._set(n, "進行中", now)

    def on_report(self, line, now):
        r = report.parse_report(line)
        if r is None:
            raise ValueError(f"不是合法的回報：{line!r}")
        self._set(r["issue"], STATE_BY_STATUS[r["status"]], now, r["handoff_url"])

    def on_agent_status(self, n, agent_status, now):
        row = self.rows.get(n)
        if row and row["state"] in ("完成", "需要決定") and agent_status != "blocked":
            return  # 已有明確回報，不被 herdr 狀態覆蓋
        self._set(n, STATE_BY_AGENT.get(agent_status, "進行中"), now)

    def pop_notification(self):
        return self._pending.pop(0) if self._pending else None

    def render(self):
        lines = ["| issue | 狀態 | 最後交接留言 | 更新 |", "|---|---|---|---|"]
        for n in sorted(self.rows):
            r = self.rows[n]
            lines.append(f"| #{n} | {r['state']} | {r['handoff_url'] or '-'} | {r['updated']} |")
        return "\n".join(lines) + "\n"
