"""coordinator（#144）：與使用者互動的 main session 的邏輯。

只做四件事：以 herdr 派工與監控 lead、維護狀態表、轉述上報、轉交使用者回覆。
不讀 issue 內文與 PR diff；狀態只來自 lead 的一行回報（report.py）與 herdr agent 狀態。
herdr 以注入的 run(argv)->(rc, out) 呼叫（argv 不含 herdr 本身），測試用假的。
"""
import argparse
import json
import os
import shlex
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shared"))  # 共用程式（#287）
import notify_events  # noqa: E402
import report  # noqa: E402
import sandbox  # noqa: E402
import use_check  # noqa: E402

RELAY_ASK = {"needs-decision": "決定", "needs-info": "補充資訊", "ready-for-human": "處理"}
# needs-coordinator（#367）：lead_run 內建停止點，由 coordinator 依 contract 決定，不轉成請使用者處理
COORDINATOR_ASK = "需要 coordinator 依 contract 決定"
STATE_BY_STATUS = {"done": "完成", "blocked": "被擋", "needs-decision": "需要決定"}
NEEDS_COORDINATOR = "需 coordinator 決定"
NEEDS_HUMAN = "需要人處理"
STATE_BY_LABEL = {"needs-coordinator": NEEDS_COORDINATOR, "ready-for-human": NEEDS_HUMAN}   # 其餘上報標籤為「需要決定」
STUCK_APPROVAL = "疑似卡住（核准提示）"   # 畫面停在核准提示超過時限（#309）
NOTIFY_STATES = ("完成", "被擋", "需要決定", NEEDS_COORDINATOR, NEEDS_HUMAN, "疑似卡住", STUCK_APPROVAL, "疑似異常")
KEEP_STATES = ("被擋", "需要決定", NEEDS_COORDINATOR, NEEDS_HUMAN, "疑似卡住", STUCK_APPROVAL, "疑似異常")   # 整組保留（含 tab），不關閉（#233）
LIVE_STATES = ("進行中", "疑似卡住", STUCK_APPROVAL)   # 還沒有明確回報、需要由 herdr 狀態或最終回報推導的狀態
STATE_BY_AGENT = {"blocked": "被擋", "working": "進行中", "idle": "進行中", "unknown": "進行中"}


def lead_name(n):
    return f"i{n}-claude-lead"


def _h(machine, argv):
    return (["--machine", machine] if machine else []) + list(argv)


def dispatch(n, run, cwd, machine=None, kind="claude", workspace=None, box=None):
    """開 `i<n>` tab 並啟動該 issue 的 lead；prompt 只含 issue 編號。
    lead 的根 pane 由 team_layout 建立（#271），之後 agent 一律在該 pane 內啟動。"""
    import herdr_drive
    import team_layout
    pane = team_layout.ensure_slot(f"i{n}", "lead", box or herdr_drive.default_box(None), workspace=workspace,
                                   machine=machine, cwd=cwd, run=run)["pane_id"]
    # 關閉提示建議（#356）；遠端不帶（PowerShell 可能吃掉 JSON 引號，claude 會直接結束），見 herdr_drive.NO_SUGGEST_ARGS
    extra = ["--", *herdr_drive.NO_SUGGEST_ARGS] if kind == "claude" and not machine else []
    def call(*args):   # run(argv)->(rc, out) 轉成 wait_shell_ready 的介面
        rc, out = run(_h(machine, args))
        return {"error": out} if rc else {}
    # shell 就緒標記出現才啟動（#363）；這條路徑不初始化帳號環境，只印標記
    herdr_drive.wait_shell_ready(call, pane, lambda m: herdr_drive.marker_cmd(m, bool(machine)))
    run(_h(machine, ["agent", "start", lead_name(n), "--kind", kind, "--pane", pane, "--timeout", "120000", *extra]))
    sent = _prompt_lead(n, f"你是 issue #{n} 的 lead，依設定檔執行該 issue 的 workflow。", run, machine, kind)
    if "waiting" in sent:
        raise RuntimeError(f"herdr agent prompt {lead_name(n)} 未送出：agent_blocked（{sent['waiting']}，#356）")


def _prompt_lead(n, text, run, machine=None, kind="claude"):
    """經 herdr_drive.prompt_agent 送給 lead（#356）：先讀畫面，有核准提示不送，輸入框有字先清空。"""
    import herdr_drive

    def read():
        rc, out = run(_h(machine, ["agent", "read", lead_name(n), "--source", "visible"]))
        return out if rc == 0 else ""
    return herdr_drive.prompt_agent(lambda argv: run(_h(machine, argv)), read, lead_name(n), text, kind=kind)


def watch(n, run, machine=None, timeout_ms=600000):
    return run(_h(machine, ["agent", "wait", lead_name(n), "--timeout", str(timeout_ms)]))


def forward_reply(n, text, run, machine=None):
    """使用者的決定原文轉給 lead；記錄決策留言由 lead 負責（#124）。
    上報後的決定（#296）：text 用 lead_run_command(..., decision=<原文>) 組出的指令，lead 照原樣執行即可接續。"""
    sent = _prompt_lead(n, text, run, machine)
    return sent["result"] if "result" in sent else (1, f"agent_blocked: {sent['waiting']}（#356，未送出）")


def relay_to_user(line):
    """lead 上報訊息（`<上報標籤> #<n> <url>`）轉成一句給使用者的請求，只含編號與連結；舊標籤視為 needs-decision。
    needs-coordinator（#367）不是給使用者的請求：寫成需要 coordinator 依 contract 決定。"""
    label, n, url = parse_escalation(line)
    if label == "needs-coordinator":
        return f"issue #{n} {COORDINATOR_ASK}，請見 {url}"
    return f"issue #{n} 需要你{RELAY_ASK[label]}，請見 {url}"


def line_issue(line):
    """最終回報行（report 格式）或上報行（`<上報標籤> #<n> <url>`，#367）的 issue 編號；兩者都不是回傳 None。"""
    r = report.parse_report(line)
    if r:
        return r["issue"]
    try:
        return parse_escalation(line)[1]
    except ValueError:
        return None


def parse_escalation(line):
    """`<上報標籤> #<n> <url>` → (標籤（舊標籤轉成 needs-decision）, n, url)；不合法丟 ValueError。"""
    parts = (line or "").split()
    label = report.canonical_label(parts[0]) if parts else ""
    if len(parts) != 3 or label not in report.ESCALATION_LABELS or not parts[1].startswith("#") or not parts[1][1:].isdigit():
        raise ValueError(f"不是合法的上報訊息：{line!r}")
    return label, int(parts[1][1:]), parts[2]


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
        self.rows[n].setdefault("dispatched_at", now)   # 派工時間：看板算派工到完成的總時間（#324）

    def blocked(self, n, now):
        """派工失敗等無法由 lead 回報的阻礙：直接記為被擋並通知一次。"""
        self._set(n, "被擋", now)

    def on_report(self, line, now):
        r = report.parse_report(line)
        if r is None:
            raise ValueError(f"不是合法的回報：{line!r}")
        self._set(r["issue"], STATE_BY_STATUS[r["status"]], now, r["handoff_url"])

    def on_line(self, line, now):
        """回報檔或 lead 畫面上的一行：最終回報走 on_report，上報行走 on_escalation（#367）。"""
        return self.on_report(line, now) if report.parse_report(line) else self.on_escalation(line, now)

    def on_escalation(self, line, now):
        """lead 的上報行（`<上報標籤> #<n> <url>`）：needs-coordinator 與 ready-for-human 各有自己的狀態（#367），其餘為需要決定。"""
        label, n, url = parse_escalation(line)
        self._set(n, STATE_BY_LABEL.get(label, "需要決定"), now, url)

    def on_agent_status(self, n, agent_status, now):
        row = self.rows.get(n)
        if row and row["state"] in ("完成", "需要決定", NEEDS_COORDINATOR, NEEDS_HUMAN) and agent_status != "blocked":
            return  # 已有明確回報，不被 herdr 狀態覆蓋
        state = STATE_BY_AGENT.get(agent_status, "進行中")
        if row and row["state"] == "進行中" and state == "進行中" and agent_status != "working":
            return  # idle／unknown 不算心跳，避免閒置的 lead 永遠不被判定為卡住
        self._set(n, state, now)

    def on_closed(self, n, now, items, residual):
        """記錄完成後的關閉結果（#188）：關閉時間、已關閉項目、殘留；不產生通知。"""
        row = self.rows.setdefault(n, {"state": None, "handoff_url": None, "updated": None})
        row["closed"] = {"at": now, "items": list(items), "residual": list(residual)}

    def lead_gone(self, n, now):
        """lead 已結束（agent 與 tab 都不在）卻沒有任何最終回報：標成「疑似異常」並通知一次。"""
        self._set(n, "疑似異常", now)

    def check_stale(self, now, timeout_s):
        """心跳：進行中的 issue 超過 timeout_s 秒沒有任何更新就標成「疑似卡住」並通知一次；now 與 updated 須為數字（epoch 秒）。
        之後 lead 的回報或 herdr 狀態會把狀態更新回來。回傳這次新標記的 issue 清單。"""
        out = []
        for n in sorted(self.rows):
            row = self.rows[n]
            if row["state"] != "進行中":
                continue
            try:
                idle = float(now) - float(row["updated"])
            except (TypeError, ValueError):
                continue
            if idle > timeout_s:
                self._set(n, "疑似卡住", row["updated"])  # 保留最後更新時間，不重設計時
                out.append(n)
        return out

    def check_stuck(self, n, obs, now, lim):
        """以副作用判斷卡住（#309）：obs 來自 stuck.observe（畫面雜湊、最後 commit、交接結果檔），lim 為各角色 stuck-after 秒數。
        有進展：算心跳（更新時間設為 now），先前因卡住標記的狀態改回進行中，不通知。
        判定卡住：標成疑似卡住或疑似卡住（核准提示），同一段卡住只通知一次（herdr 狀態把表改回進行中也不重複通知）。
        只處理進行中、疑似卡住的 issue；回傳判定（None、疑似卡住、疑似卡住（核准提示））。"""
        import stuck
        row = self.rows.get(n)
        if not row or row["state"] not in LIVE_STATES:
            return None
        probe, verdict = stuck.evaluate(row.get("probe"), obs, now, lim)
        row["probe"] = probe
        if verdict is None:
            if probe.get("progress") == now and "agents" in probe and probe["agents"]:
                row["updated"] = now
                if row["state"] != "進行中":
                    row["state"] = "進行中"
            return None
        row["state"] = verdict
        if probe.get("notified") != verdict:
            probe["notified"] = verdict
            self._pending.append(f"#{n} {verdict}" + (f" {row['handoff_url']}" if row["handoff_url"] else ""))
        return verdict

    def save(self, path):
        """原子寫入（先寫暫存檔再 replace），重啟後以 load 續跑；檔案只含狀態與連結，不含 token 或內文。"""
        d = os.path.dirname(os.path.abspath(path))
        fd, tmp = tempfile.mkstemp(dir=d, prefix=".status-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump({"rows": {str(n): r for n, r in self.rows.items()}, "pending": self._pending}, f, ensure_ascii=False)
            os.replace(tmp, path)
        except BaseException:
            if os.path.exists(tmp):
                os.remove(tmp)
            raise

    @classmethod
    def load(cls, path):
        t = cls()
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            t.rows = {int(n): r for n, r in data["rows"].items()}
            t._pending = list(data.get("pending", []))
        except (OSError, ValueError, KeyError, AttributeError):
            return cls()   # 檔案不存在或損毀：從空表開始，狀態會由 lead 回報與 herdr 重新推導
        return t

    def pop_notification(self):
        return self._pending.pop(0) if self._pending else None

    @staticmethod
    def _resources(row):
        """agent 與 tab 的處置（#233）：完成後整組關閉；被擋、需要決定、疑似卡住或異常整組保留（含 tab），標示原因。"""
        state = row["state"]
        if state in KEEP_STATES:
            return f"保留（{state}）：agent 與 tab 不關閉"
        if state == "完成":
            closed = row.get("closed")
            if not closed:
                return "待關閉"
            return f"殘留 {len(closed['residual'])} 項" if closed.get("residual") else "已關閉"
        return "-"

    def render(self):
        lines = ["| issue | 狀態 | 最後交接留言 | 更新 | 資源 |", "|---|---|---|---|---|"]
        for n in sorted(self.rows):
            r = self.rows[n]
            lines.append(f"| #{n} | {r['state']} | {r['handoff_url'] or '-'} | {r['updated']} | {self._resources(r)} |")
        return "\n".join(lines) + "\n"


# ---- 命令列入口（#164）：dispatch、status、watch、report ----
HERE = os.path.dirname(os.path.abspath(__file__))


def final_report(n, run, machine=None, lines=80):
    """唯讀：讀 lead 最後的畫面，取最後一行屬於本 issue 的回報（report.py 格式）；讀不到或沒有回傳 None。"""
    try:
        rc, out = run(_h(machine, ["agent", "read", lead_name(n), "--source", "recent-unwrapped", "--lines", str(lines)]))
    except Exception:  # noqa: BLE001
        return None
    if rc != 0 or not out:
        return None
    import herdr_drive
    for raw in reversed(herdr_drive.strip_input_box(out).splitlines()):   # 輸入框內未送出的文字不是回報（#356）
        if line_issue(raw.strip()) == n:   # 上報行也算（#367）
            return raw.strip()
    return None


def read_report_file(path, n):
    """讀 lead_run.py 寫的最終回報狀態檔（#206）：回傳屬於 issue n 的合法回報行，檔案不存在、損毀或不是本 issue 的回傳 None。"""
    try:
        with open(path, encoding="utf-8") as f:
            for raw in reversed(f.read().splitlines()):
                if line_issue(raw.strip()) == n:   # lead_run 上報時寫的是上報行（#367）
                    return raw.strip()
    except (OSError, UnicodeDecodeError):
        return None
    return None


def refresh(n, run, machine, table, now, report_file=None):
    """依 lead 的最終回報與 herdr 的 lead 狀態更新狀態表（#187、#206），不讀 issue 內文與 PR diff。
    順序：回報狀態檔（agent 關閉後仍在，以回報為準）→ herdr 的 lead 狀態；agent 已閒置或已不在時再讀 pane 最後的回報行。
    回傳 skipped（已有明確回報，不動）、unknown（herdr 讀不到，不動）、alive、reported、abnormal。"""
    row = table.rows.get(n)
    if row and row["state"] not in LIVE_STATES:
        return "skipped"
    line = read_report_file(report_file, n) if report_file else None
    if line:
        table.on_line(line, now)
        return "reported"
    try:
        rc, out = run(_h(machine, ["agent", "list"]))
        agents = json.loads(out)["result"]["agents"] if rc == 0 else None
    except Exception:  # noqa: BLE001
        agents = None
    if agents is None:
        return "unknown"
    mine = next((a for a in agents if a.get("name") == lead_name(n)), None)
    if mine and mine.get("agent_status") == "working":
        table.on_agent_status(n, "working", now)
        return "alive"
    line = final_report(n, run, machine)   # 閒置、done 或已不在：以 lead 最後印出的回報行為準
    if line:
        table.on_line(line, now)
        return "reported"
    if mine:
        table.on_agent_status(n, mine.get("agent_status"), now)
        return "alive"
    if not row or row["state"] != "疑似異常":
        table.lead_gone(n, now)
    return "abnormal"


def lead_run_command(config, issue, slug, ws, cwd, base=None, coordinator=None, branch_type=None, no_behavior=False, report_file=None,
                     skip_issue_lint=None, abandon=None, decision=None):
    """lead 在自己的 pane 內要執行的 lead_run.py 指令（路徑全部經 shlex.quote）。
    abandon（#243）：放棄這個 issue 的原因；有值就加 --abandon（只允許 PR 已關閉未合併或尚無 PR）。
    decision（#296）：上報後使用者的決定原文；有值就加 --decision，由 lead_run 記錄、移除上報標籤並重新派工。"""
    q = shlex.quote
    # 只傳設定檔路徑（#174）：worktree-add.sh 靠 HERDR_TRACKS_CONFIG 決定是否自動信任；不傳任何 token
    parts = ["HERDR_TRACKS_CONFIG=" + q(config), "python3", "-I", q(os.path.join(HERE, "lead_run.py")), "--config", q(config), "--issue", str(issue),
             "--slug", q(slug), "--ws", q(ws), "--cwd", q(cwd)]
    if base:
        # 只在明確指定時傳遞；沒給就讓 lead_run.py 解析 repo 預設分支（#176、#183）
        parts += ["--base", q(base)]
    if coordinator:
        parts += ["--coordinator", q(coordinator)]
    if branch_type:
        parts += ["--branch-type", q(branch_type)]
    if no_behavior:
        parts.append("--no-behavior")
    if skip_issue_lint is not None:   # "" = 旗標不帶原因（lead_run 用預設原因）
        parts += ["--skip-issue-lint"] + ([q(skip_issue_lint)] if skip_issue_lint else [])
    if abandon is not None:
        parts += ["--abandon", q(abandon)]
    if decision is not None:
        parts += ["--decision", q(decision)]
    if report_file:
        parts += ["--report-file", q(report_file)]   # 最終回報行寫在這裡，coordinator 讀它（#206）
    return " ".join(parts)


# ---- 派工失敗（#169）：分類原因、關閉本次開的 tab 與 pane ----
BLOCKED_EXIT = 5
BLOCK_REASONS = (
    ("agent_not_ready", ("agent_not_ready", "blocked during startup"),
     "agent 啟動時被擋（常見：信任資料夾、登入或授權提示）；用 herdr pane read 看畫面，處理後重新 dispatch"),
)
GENERIC_REASON = ("launch_failed", "啟動 lead 失敗；檢查 herdr 是否在執行、設定檔與帳號，修正後重新 dispatch")


def classify_failure(message):
    low = (message or "").lower()
    for reason, needles, hint in BLOCK_REASONS:
        if any(n in low for n in needles):
            return reason, hint
    return GENERIC_REASON


def _owned_label(n, label):
    parts = (label or "").split()   # tab 標籤可能帶圖示前綴
    return bool(parts) and parts[-1] == f"i{n}"


def close_issue_resources(n, run, machine=None):
    """關閉 `i<n>` 的 tab 與 `i<n>-` 開頭的 agent pane（依命名比對，不動其他資源）；
    tab 內有非本 issue 的 agent 時保留 tab，只關本 issue 的 pane。回傳已關閉項目的描述清單。"""
    def listing(kind, key):
        rc, out = run(_h(machine, [kind, "list"]))
        return json.loads(out)["result"][key] if rc == 0 else []
    agents, tabs = listing("agent", "agents"), listing("tab", "tabs")
    mine = [a for a in agents if (a.get("name") or "").startswith(f"i{n}-")]
    closed, closed_panes = [], set()
    for t in tabs:
        if not _owned_label(n, t.get("label")):
            continue
        inside = [a for a in agents if a.get("tab_id") == t["tab_id"]]
        if any(a not in mine for a in inside):
            continue
        run(_h(machine, ["tab", "close", t["tab_id"]]))
        closed.append(f"tab {t['tab_id']}")
        closed_panes.update(a["pane_id"] for a in inside)
    for a in mine:
        if a["pane_id"] in closed_panes:
            continue
        run(_h(machine, ["pane", "close", a["pane_id"]]))
        closed.append(f"pane {a['pane_id']}")
    return closed


def residual_resources(n, run, machine=None):
    """關閉後仍存在的資源描述（唯讀）：`i<n>-` 開頭的 agent，與沒有外人 agent 在內的 `i<n>` tab。
    herdr 讀不到時回傳一筆「無法確認」，不當成已清乾淨。"""
    try:
        out = []
        rc, txt = run(_h(machine, ["agent", "list"]))
        if rc != 0:
            return ["無法確認：herdr agent list 失敗"]
        agents = json.loads(txt)["result"]["agents"]
        rc, txt = run(_h(machine, ["tab", "list"]))
        if rc != 0:
            return ["無法確認：herdr tab list 失敗"]
        tabs = json.loads(txt)["result"]["tabs"]
    except Exception:  # noqa: BLE001
        return ["無法確認：herdr 輸出無法解析"]
    mine = [a for a in agents if (a.get("name") or "").startswith(f"i{n}-")]
    out += [f"agent {a['name']}" for a in mine]
    for t in tabs:
        if _owned_label(n, t.get("label")) and all(a in mine for a in agents if a.get("tab_id") == t["tab_id"]):
            out.append(f"tab {t['tab_id']}")
    return out


def close_verified(n, run, machine=None, box=None):
    """關閉 `i<n>` 的 agent 與 tab，再驗證無殘留；仍有殘留就重試一次（#188）。
    回傳 {"closed": [...], "residual": [...]}；殘留要記錄在狀態表與清理留言，不重試第二次。"""
    closed = []
    try:
        closed += close_issue_resources(n, run, machine)
    except Exception:  # noqa: BLE001
        pass
    residual = residual_resources(n, run, machine)
    if residual:
        try:
            closed += close_issue_resources(n, run, machine)
        except Exception:  # noqa: BLE001
            pass
        residual = residual_resources(n, run, machine)
    if box:   # 整組關閉時一併刪除 issue team 的位置表（#271）
        import team_layout
        try:
            if team_layout.forget(box, n):
                closed.append(f"位置表 team-{n}.layout.json")
        except OSError:
            pass
    return {"closed": closed, "residual": residual}


def close_and_record(n, run, machine, table, now, box=None):
    """issue 完成後關閉相關資源並記錄到狀態表；已記錄過的不重複關閉。回傳結果或 None。"""
    row = table.rows.get(n)
    if not row or row["state"] != "完成" or row.get("closed"):
        return None
    res = close_verified(n, run, machine, box)
    table.on_closed(n, now, res["closed"], res["residual"])
    return res


def close_summary(n, res):
    left = "；".join(res["residual"]) if res["residual"] else "無"
    done = "、".join(res["closed"]) if res["closed"] else "無"
    return f"關閉 #{n}：已關閉 {done}；殘留：{left}"


def sweep(table, run, machine=None, extra=()):
    """孤兒掃描（唯讀）：狀態為完成、或呼叫端指定已完成的 issue，列出仍存在的 `i<n>-*` agent 與 tab。"""
    cands = sorted({n for n, r in table.rows.items() if r["state"] == "完成"} | set(extra))
    out = []
    for n in cands:
        left = residual_resources(n, run, machine)
        if left:
            out.append({"issue": n, "items": left})
    return out


def read_issue_screens(n, run, machine=None, lines=80):
    """唯讀：讀取 `i<n>-` 開頭 agent 的 pane 畫面（只讀不按鍵），經 redact 遮蔽後串接。
    任何一步失敗都忽略（回傳已取得的部分），不影響後續清理。"""
    import herdr_drive
    try:
        rc, out = run(_h(machine, ["agent", "list"]))
        agents = json.loads(out)["result"]["agents"] if rc == 0 else []
    except Exception:  # noqa: BLE001
        return ""
    texts = []
    for a in agents:
        if not (a.get("name") or "").startswith(f"i{n}-") or not a.get("pane_id"):
            continue
        try:
            # #196：visible 優先（Windows 的 recent-unwrapped 幾乎全空白），空白才退回
            rc, out = run(_h(machine, ["pane", "read", a["pane_id"], "--source", "visible"]))
            if rc != 0 or not (out or "").strip():
                rc, out = run(_h(machine, ["pane", "read", a["pane_id"], "--source", "recent-unwrapped", "--lines", str(lines)]))
        except Exception:  # noqa: BLE001
            continue
        if rc == 0 and out:
            texts.append(herdr_drive.redact(herdr_drive.strip_input_box(out)))   # 忽略輸入框（#356）
    return "\n".join(texts)


def refine_reason(n, run, machine, reason, hint):
    """先讀 pane 再歸類；歸類得出已知原因就取代通用原因，未知則保留原值。"""
    import herdr_drive
    text = read_issue_screens(n, run, machine)
    c = herdr_drive.classify_block(text)
    return (reason, hint) if c["reason"] == "unknown" else (c["reason"], c["hint"])


def _herdr_run(argv):
    p = subprocess.run(["herdr", *argv], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if p.returncode == 0:  # 成功只回 stdout，stderr 的警告不得混進 JSON（#204）
        return 0, p.stdout.strip()
    return p.returncode, (p.stdout + p.stderr).strip()


def check_coordinator_name(name, run, machine=None):
    """--coordinator 名稱檢查（#301）：以 `herdr agent list` 確認有完全同名的 agent；回傳 None（通過）或錯誤 dict。
    空字串、只有空白、大小寫或前後空白不同都不算；agent list 失敗或輸出無法解析時拒絕（不放行）。"""
    hint = f"先在 coordinator 自己的 pane 執行 `herdr agent rename <pane> {name.strip() or '<名稱>'}`，再以同一名稱重新 dispatch"
    if not name or not name.strip():
        return {"error": "--coordinator 名稱是空的；lead 將無法通知 coordinator", "hint": hint}
    try:
        rc, out = run(_h(machine, ["agent", "list"]))
        names = [a.get("name") for a in json.loads(out)["result"]["agents"]] if rc == 0 else None
    except Exception:  # noqa: BLE001  輸出壞掉一律視為讀不到
        names = None
    if names is None:
        return {"error": "無法以 herdr agent list 確認 --coordinator 名稱，不派工", "hint": "確認 herdr 可用後重新 dispatch"}
    if name not in names:
        return {"error": f"找不到名為 {name!r} 的 herdr agent，lead 將無法通知 coordinator，不派工", "hint": hint}
    return None


def _emit(obj):
    print(json.dumps(obj, ensure_ascii=False))


def _flush_notifications(t):
    out = []
    while True:
        m = t.pop_notification()
        if m is None:
            return out
        out.append(m)


def report_file_for(state, n):
    """coordinator 與 lead 約定的回報狀態檔：狀態表存檔旁的 reports/lead-<n>.report（#206）。"""
    return os.path.join(os.path.dirname(os.path.abspath(state)), "reports", f"lead-{n}.report")


def _warn_state_in_worktree(state):
    """狀態表與回報檔（reports/）若放在 git 工作樹內（src 或 worktree）會弄髒它們：只警告，不阻擋（#214）。"""
    import herdr_drive
    if herdr_drive.box_in_worktree(os.path.dirname(os.path.abspath(state))):
        print("警告：狀態表存檔位置在 git 工作樹內（src 或 worktree 會被弄髒）；"
              "請改放 <ws>/.box 之類的非 git 資料夾（--state <ws>/.box/state.json）", file=sys.stderr)


def _team_box(a):
    """issue team 位置表所在的 box（#271）：--box 優先，其次 --ws 的 <ws>/.box；都沒給就是 None（不動位置表）。"""
    import herdr_drive
    box = getattr(a, "box", None)
    if box:
        return box
    ws = getattr(a, "ws", None)
    return herdr_drive.default_box(ws) if ws else None


# ---- 以 token 換時間（#317）：批次派工與 expand ----
BATCH_OPTIONS = ("config", "ws", "cwd", "base", "branch_type", "machine", "workspace", "coordinator", "box")


def _default_gh(cfg):
    import lead_io
    io = lead_io.LeadIO(cfg["forge"]["repo"], cfg["forge"]["accounts"]["lead"])
    return io.gh


def expand_plan(state, gh=None, resources=None):
    """佇列中現在能開工的 issue（不派工）；佇列是空的就不查 GitHub。Stop hook 與 expand --dry-run 共用。"""
    import expand
    q = expand.load_queue(state)
    if not any(e.get("status") == "queued" for e in q["issues"].values()):
        return {"ready": [], "deferred": [], "skipped": [], "capacity": None}, q
    import tomllib
    with open(q["options"]["config"], "rb") as f:
        cfg = tomllib.load(f)
    gh = gh or _default_gh(cfg)
    rows = StatusTable.load(state).rows
    live = {n for n, r in rows.items() if r.get("state") in LIVE_STATES}
    cap = (resources or expand.capacity)(cfg, running=len(live), machine=q["options"].get("machine"))
    held = {n: "in_progress" if r.get("state") in LIVE_STATES else "done" if r.get("state") == "完成" else "kept"
            for n, r in rows.items() if r.get("state") in LIVE_STATES + KEEP_STATES + ("完成",)}
    return expand.plan(q, live, lambda n: expand.relations(gh, cfg["forge"]["repo"], n), cap, held), q


def run_expand(a, run, launcher, ts, gh, resources):
    """dispatch --issues：排入佇列後展開；expand：只展開。能開工的 issue 逐一以單一 issue 的 dispatch 啟動
    （同一套預檢與失敗清理），單一失敗不影響其他；全部試過才以非零結束碼回報失敗。"""
    import expand
    if a.cmd == "dispatch":
        try:
            specs = expand.parse_specs(a.issues)
        except ValueError as e:
            _emit({"error": str(e)})
            return 1
        q = expand.load_queue(a.state)
        expand.enqueue(q, specs, {k: getattr(a, k, None) for k in BATCH_OPTIONS})
        expand.save_queue(a.state, q)
    try:
        p, q = expand_plan(a.state, gh, resources)
    except Exception as e:  # noqa: BLE001  設定或 gh 帳號有誤：不派工
        _emit({"error": f"無法計算可展開的 issue：{str(e)[:200]}"})
        return 1
    summary = {"ready": [n for n, _, _ in p["ready"]], "dispatched": [], "failed": [], "deferred": p["deferred"],
               "skipped": p["skipped"], "capacity": p["capacity"]}
    if not getattr(a, "dry_run", False):
        for x in p["skipped"]:   # 不再排隊：已關閉的標 closed，其餘（進行中、保留、完成）回到 dispatched，保留預估檔案
            q["issues"][x["issue"]]["status"] = "closed" if x["reason"] == "closed" else "dispatched"
        if p["skipped"]:
            expand.save_queue(a.state, q)
        o = q["options"]
        for n, slug, files in p["ready"]:
            argv = ["dispatch", "--config", o["config"], "--issue", str(n), "--slug", slug, "--ws", o["ws"], "--cwd", o["cwd"],
                    "--state", a.state]
            for k in ("base", "branch_type", "machine", "workspace", "coordinator", "box"):
                if o.get(k) is not None:
                    argv += ["--" + k.replace("_", "-"), o[k]]
            try:
                rc = main(argv, run=run, launcher=launcher, now=ts)
            except Exception as e:  # noqa: BLE001  單一 issue 的意外不影響其他
                _emit({"error": str(e)[:300], "blocked": n})
                rc = 1
            q["issues"][n].update(status="dispatched" if rc == 0 else "failed", files=files, retry=False)
            expand.save_queue(a.state, q)
            summary["dispatched" if rc == 0 else "failed"].append(n)
    _emit({"expand": summary})
    return 1 if summary["failed"] else 0


def main(argv=None, run=None, launcher=None, now=None, git=None, gh=None, resources=None):
    ap = argparse.ArgumentParser(description="coordinator：派工、狀態表、轉述；不讀 issue 內文與 PR diff")
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("dispatch", help="開 i<n> tab 並啟動 lead")
    d.add_argument("--config", required=True)
    one = d.add_mutually_exclusive_group(required=True)
    one.add_argument("--issue", type=int)
    one.add_argument("--issues", help="一次派出多個 issue：<編號>[:<slug>],…；先排入佇列再 expand（#317）")
    d.add_argument("--slug", help="--issue 時必填")
    d.add_argument("--ws", required=True)
    d.add_argument("--cwd", required=True)
    d.add_argument("--base", default=None, help="明確指定 base 分支；沒給就由 lead_run.py 解析 repo 預設分支")
    d.add_argument("--branch-type", choices=("feat", "fix", "docs", "chore", "test", "refactor"),
                   help="分支類型，轉給 lead_run.py；沒給就用它的預設")
    d.add_argument("--no-behavior", action="store_true", help="只改文件、沒有行為變更：轉給 lead_run.py 略過 Test seams 檢查")
    d.add_argument("--skip-issue-lint", nargs="?", const="", default=None, metavar="REASON",
                   help="轉給 lead_run.py：明確略過 issue 格式檢查，原因會由 lead 留言記錄在 issue")
    d.add_argument("--machine")
    d.add_argument("--workspace", default=os.environ.get("HERDR_WORKSPACE_ID", "w1"))
    d.add_argument("--coordinator", help="本 coordinator 的 agent 名稱，lead 完成或上報時通知它；"
                                         "須先以 herdr agent rename 命名自己的 pane，名稱不存在就不派工（#301）")
    st = sub.add_parser("status", help="印出狀態表並套用心跳逾時")
    w = sub.add_parser("watch", help="以 herdr agent wait 監控 lead 並更新狀態")
    w.add_argument("--issue", type=int, required=True)
    w.add_argument("--timeout-ms", type=int, default=600000)
    w.add_argument("--machine")
    r = sub.add_parser("report", help="記錄 lead 的一行回報（done／blocked／needs-decision／needs-info／ready-for-human／needs-coordinator）")
    r.add_argument("--line", required=True)
    r.add_argument("--machine", help="lead 所在的機器（完成後關閉 lead 與 tab 用）")
    r.add_argument("--no-close", action="store_true", help="done 後不關閉 lead 與 tab（預設會關閉，#188）")
    sw = sub.add_parser("sweep", help="孤兒掃描：已完成的 issue 仍存在的 agent 與 tab（預設只列出）")
    sw.add_argument("--done", default="", help="額外指定已完成的 issue（逗號分隔）；呼叫端自行確認")
    sw.add_argument("--close", action="store_true", help="關閉並記錄（預設只列出）")
    sw.add_argument("--machine")
    ex = sub.add_parser("expand", help="計算並派出佇列中所有現在能開工的 issue（相依、檔案重疊、資源；#317）")
    ex.add_argument("--dry-run", action="store_true", help="只列出會派出哪些 issue，不派工")
    for p in (d, st, w, r, sw, ex):
        p.add_argument("--state", required=True, help="狀態表存檔路徑")
    for p in (d, st, r, sw):
        p.add_argument("--box", help="issue team 位置表所在的 box（預設 <ws>/.box；整組關閉時刪除位置表，#271）")
    for p in (st, r, sw):
        p.add_argument("--ws", help="工作區根（用來推 box；dispatch 本來就有）")
    st.add_argument("--refresh", action="store_true", help="讀 herdr 的 lead 狀態與最終回報更新狀態表（#187）；沒給就只讀存檔")
    st.add_argument("--machine", help="與 --refresh 搭配：lead 所在的機器")
    st.add_argument("--stale-timeout", type=int, help="進行中超過這麼多秒沒更新就標成疑似卡住")
    st.add_argument("--stuck", action="store_true", help="以副作用判斷卡住（#309）：唯讀讀 i<n>- agent 的畫面、worktree 最後 commit、交接結果檔")
    st.add_argument("--stuck-after", action="append", default=[], metavar="ROLE=SEC",
                    help="與 --stuck 搭配：覆寫某角色的時限（lead、builder、tester、review、default），可重複")
    import dashboard
    dashboard.add_args(sub.add_parser("dashboard", help="長時間運行的只讀看板：定期刷新、狀態變化主動通知、效能指標（#324）"))
    wn = sub.add_parser("watch-notify", help="監看 <box>/notify.jsonl，每個新事件印一行（以背景工作或 Monitor 執行；#368）")
    wbox = wn.add_mutually_exclusive_group(required=True)
    wbox.add_argument("--ws", help="工作區根：box 為 <ws>/.box（與 lead_run 預設相同）")
    wbox.add_argument("--box", help="直接指定 box（lead_run 給了 --box 時用同一個）")
    wn.add_argument("--interval", type=float, default=notify_events.DEFAULT_INTERVAL, help="檢查間隔秒數（預設 2）")
    wn.add_argument("--iterations", type=int, help="檢查幾次後結束（預設不結束）")
    a = ap.parse_args(argv)
    if a.cmd == "dashboard":
        return dashboard.main(a, run=run, now=now, git=git)
    if a.cmd == "watch-notify":
        if a.interval < 0 or (a.iterations is not None and a.iterations < 1):
            ap.error("--interval 不得為負，--iterations 至少 1")
        return notify_events.watch(_team_box(a), a.interval, a.iterations)
    if a.cmd == "dispatch" and a.issue is not None and not a.slug:
        ap.error("--issue 需要 --slug")
    if a.cmd == "dispatch" and a.issues and (a.no_behavior or a.skip_issue_lint is not None):
        ap.error("--no-behavior、--skip-issue-lint 只適用單一 --issue（各 issue 不同，批次不轉傳）")
    ts = now if now is not None else time.time()
    if a.cmd == "expand" or (a.cmd == "dispatch" and a.issues):   # 以 token 換時間（#317）：批次與 expand
        return run_expand(a, run, launcher, ts, gh, resources)
    t = StatusTable.load(a.state)

    if a.cmd == "dispatch":
        import roles
        try:
            import tomllib
            with open(a.config, "rb") as f:
                cfg = tomllib.load(f)
            resolved = roles.resolve_all(cfg)
            gh_user = resolved["accounts"].get("lead")
            if not gh_user:
                raise ValueError("設定缺少 lead 帳號")
            sandbox.load_config(cfg)      # [sandbox] 有誤就是設定錯誤（#280）
        except (OSError, ValueError) as e:
            _emit({"error": f"設定檔有誤：{e}"})
            return 1
        try:    # use 預檢（#251）：與 lead_run 共用同一個 gate，在任何 herdr 呼叫與狀態表寫入之前；沒有略過旗標
            rc, pre = use_check.gate(a.ws, cfg)
        except ValueError as e:
            _emit({"error": f"設定檔有誤：{e}"})
            return 1
        if rc:
            _emit(use_check.blocked_payload(pre))
            return rc
        if a.coordinator is None:   # 沿用現行行為，但提醒 lead 不會通知（#301）
            print("警告：沒有給 --coordinator，lead 完成或上報時不會通知任何 agent", file=sys.stderr)
        else:   # 名稱檢查（#301）：在建立任何 tab 或 pane 之前；不存在就不派工、不動狀態表
            bad = check_coordinator_name(a.coordinator, run or _herdr_run, a.machine)
            if bad:
                _emit(bad)
                return 1
        rc, sbx = sandbox.gate(cfg, a.ws)     # 沙箱預檢（#280）：失敗一律停止，記為被擋並通知，不降級為無沙箱、不啟動 lead
        if rc:
            t.blocked(a.issue, ts)
            notes = _flush_notifications(t)
            t.save(a.state)
            _emit(sandbox.blocked_payload(sbx, a.issue))
            for m in notes:
                print(m)
            return rc
        if launcher is None:
            import lead
            launcher = lead.launch
        _warn_state_in_worktree(a.state)
        cmd = lead_run_command(a.config, a.issue, a.slug, a.ws, a.cwd, a.base, a.coordinator,
                               a.branch_type, a.no_behavior, report_file=report_file_for(a.state, a.issue),
                               skip_issue_lint=a.skip_issue_lint)
        try:
            name = launcher(a.issue, a.config, a.workspace, a.cwd, gh_user, cmd=cmd, box=_team_box(a))
        except Exception as e:  # noqa: BLE001  啟動失敗一律走同一條路：記錄、清理、固定結束碼
            reason, hint = classify_failure(str(e))
            try:   # 先讀 pane 再關閉（#177）；讀不到就保留通用原因
                reason, hint = refine_reason(a.issue, run or _herdr_run, a.machine, reason, hint)
            except Exception:  # noqa: BLE001
                pass
            result = {"error": str(e)[:300], "blocked": a.issue, "reason": reason, "hint": hint}
            try:
                result["closed"] = close_issue_resources(a.issue, run or _herdr_run, a.machine)
            except Exception as ce:  # noqa: BLE001  清理失敗不能蓋掉原本的失敗原因
                result["closed"] = []
                result["cleanup_error"] = str(ce)[:200]
            t.blocked(a.issue, ts)
            notes = _flush_notifications(t)
            t.save(a.state)
            _emit(result)
            for m in notes:
                print(m)
            return BLOCKED_EXIT
        t.dispatched(a.issue, ts)
        t.save(a.state)
        _emit({"dispatched": a.issue, "agent": name})
        return 0

    if a.cmd == "report":
        parts = a.line.split()
        try:
            if parts and report.canonical_label(parts[0]) in report.ESCALATION_LABELS:
                text = relay_to_user(a.line)
                t.on_escalation(a.line, ts)
                t.pop_notification()
                t.save(a.state)
                print(text)
                return 0
            t.on_report(a.line, ts)
        except ValueError as e:
            _emit({"error": str(e)})
            return 1
        notes = _flush_notifications(t)
        closing = None
        if not a.no_close and parts and parts[0] == "done":   # done：關閉 lead 與 tab（lead 無法關閉自己，#188）
            n = int(parts[1].lstrip("#"))
            closing = (n, close_and_record(n, run or _herdr_run, a.machine, t, ts, _team_box(a)))
        t.save(a.state)
        for m in notes:
            print(m)
        if closing and closing[1] is not None:
            print(close_summary(*closing))
        return 0

    if a.cmd == "sweep":
        run = run or _herdr_run
        extra = [int(x) for x in a.done.split(",") if x.strip().isdigit()]
        found = sweep(t, run, a.machine, extra)
        _emit({"orphans": found})
        if a.close:
            for o in found:
                n = o["issue"]
                res = close_verified(n, run, a.machine, _team_box(a))
                if n in t.rows:
                    t.on_closed(n, ts, res["closed"], res["residual"])
                print(close_summary(n, res))
            t.save(a.state)
        return 0

    if a.cmd == "watch":
        run = run or _herdr_run
        rc, out = watch(a.issue, run, a.machine, a.timeout_ms)
        try:
            status = json.loads(out)["result"]["agent"]["agent_status"] if rc == 0 else None
        except (ValueError, KeyError, TypeError):
            status = None
        final = read_report_file(report_file_for(a.state, a.issue), a.issue)
        if final:   # lead 已寫下最終回報：以回報為準，不論 herdr 的 agent 狀態（#206）
            t.on_line(final, ts)
        elif status:
            t.on_agent_status(a.issue, status, ts)
        else:   # wait 失敗（agent 已結束或不存在）：改讀 lead 的實際狀態與最終回報（#187）
            refresh(a.issue, run, a.machine, t, ts, report_file=report_file_for(a.state, a.issue))
        notes = _flush_notifications(t)
        t.save(a.state)
        _emit({"issue": a.issue, "agent_status": status})
        for m in notes:
            print(m)
        return 0

    # status
    if a.stuck:   # 時限格式先檢查，錯了就不呼叫 herdr、不動狀態表（#309）
        import stuck
        try:
            lim = stuck.limits(dict(stuck.parse_limit(x) for x in a.stuck_after))
        except ValueError as e:
            _emit({"error": str(e)})
            return 1
    if a.refresh:
        run = run or _herdr_run
        for n in sorted(t.rows):
            refresh(n, run, a.machine, t, ts, report_file=report_file_for(a.state, n))
        for n in sorted(t.rows):   # 已完成卻還沒關閉的 issue：補關（#188）
            res = close_and_record(n, run, a.machine, t, ts, _team_box(a))
            if res is not None:
                print(close_summary(n, res))
    if a.stuck:
        run = run or _herdr_run
        box = _team_box(a)
        for n in sorted(t.rows):
            if t.rows[n]["state"] in LIVE_STATES:
                t.check_stuck(n, stuck.observe(n, run, a.machine, ws=a.ws, box=box, git=git), ts, lim)
    if a.stale_timeout:
        t.check_stale(ts, a.stale_timeout)
    notes = _flush_notifications(t)
    t.save(a.state)
    print(t.render(), end="")
    for m in notes:
        print(m)
    return 0


if __name__ == "__main__":
    sys.exit(main())
