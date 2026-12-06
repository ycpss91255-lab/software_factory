"""coordinator（#144）：與使用者互動的 main session 的邏輯。

只做四件事：以 herdr 派工與監控 lead、維護狀態表、轉述上報、轉交使用者回覆。
不讀 issue 內文與 PR diff。狀態一律以 forge 為準（#371）：lead 不回傳 coordinator，完成與上報只寫到 forge
（交接留言與狀態標籤），coordinator 需要時經 forge_state 唯讀查詢；herdr 的 agent 狀態只用來判斷 lead 是否還在、是否卡住。
herdr 以注入的 run(argv)->(rc, out) 呼叫（argv 不含 herdr 本身），forge 以注入的 forge(n)->dict 讀取，測試都用假的。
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
LIVE_STATES = ("進行中", "疑似卡住", STUCK_APPROVAL)   # forge 上還沒有結論、需要由 herdr 狀態推導的狀態
ESCALATED_STATES = ("需要決定", NEEDS_COORDINATOR, NEEDS_HUMAN)   # 由 forge 標籤推得；每次 refresh 重讀（沒有推送，#371）
STATE_BY_FORGE = {"done": "完成", "needs-decision": "需要決定", "needs-info": "需要決定", **STATE_BY_LABEL}
STATE_BY_AGENT = {"blocked": "被擋", "working": "進行中", "idle": "進行中", "unknown": "進行中"}


def lead_name(n):
    return f"i{n}-claude-lead"


def _h(machine, argv):
    return (["--machine", machine] if machine else []) + list(argv)


def dispatch(n, run, cwd, machine=None, kind="claude", workspace=None, box=None):
    """開 `i<n>` tab 並啟動該 issue 的 lead；prompt 只含 issue 編號。
    lead 的根 pane 由 team_layout 建立（#271），之後 agent 一律在該 pane 內啟動。"""
    import herdr_drive
    import lead
    import team_layout
    cwd = lead.require_src_cwd(cwd)   # lead 在 <ws>/src 啟動（#388）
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
    import lead
    sent = _prompt_lead(n, f"你是 issue #{n} 的 lead，依設定檔執行該 issue 的 workflow。{lead.NO_RETURN}", run, machine, kind)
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


def relay_to_user(line, question=None, lookup=None):
    """lead 上報訊息（`<上報標籤> #<n> <url>`）轉成給使用者的請求；舊標籤視為 needs-decision。
    問使用者之前必須先查已決議內容（#377）：question 是要問的事，lookup 是 decisions.lookup 的結果；
    缺任一項、「已查」是空的、或關鍵字都不在問題裡就丟 ValueError（不送出）。請求附「已查：…」一行。
    needs-coordinator（#367）沒有 question 時不是給使用者的請求：寫成需要 coordinator 依 contract 決定。"""
    import decisions
    label, n, url = parse_escalation(line)
    if label == "needs-coordinator" and question is None:
        return f"issue #{n} {COORDINATOR_ASK}，請見 {url}"
    errs = decisions.check_lookup(question, lookup)
    if errs:
        raise ValueError("轉給使用者前須先查已決議內容（decisions.py lookup）：" + "；".join(errs))
    ask = RELAY_ASK.get(label, "決定")
    return f"issue #{n} 需要你{ask}：{str(question).strip()}，請見 {url}\n{decisions.checked_line(lookup)}"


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

    def dispatched(self, n, now, config=None):
        self._set(n, "進行中", now)
        self.rows[n].setdefault("dispatched_at", now)   # 派工時間：看板算派工到完成的總時間（#324）
        if config:   # 之後 status --refresh、看板以它建立 forge 讀取器（#371）
            self.rows[n]["config"] = os.path.abspath(config)

    def on_forge(self, n, fs, now):
        """forge 判讀結果（forge_state.classify）：done 或上報標籤時更新狀態；沒有結論回 False，不動。"""
        state = STATE_BY_FORGE.get((fs or {}).get("kind"))
        if not state:
            return False
        self._set(n, state, now, fs.get("handoff_url"))
        row = self.rows[n]
        if fs.get("pr"):
            row["pr"] = fs["pr"]
        if fs.get("pr_state"):
            row["pr_state"] = fs["pr_state"]
        return True

    def blocked(self, n, now):
        """派工失敗等無法由 lead 回報的阻礙：直接記為被擋並通知一次。"""
        self._set(n, "被擋", now)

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


def refresh(n, run, machine, table, now, forge=None):
    """依 forge 與 herdr 的 lead 狀態更新狀態表（#187、#371），不讀 issue 內文與 PR diff。
    forge(n)->dict（forge_state 的判讀結果）是唯一的結論來源：done、上報標籤直接採用；lead 的畫面與回報檔不再採信。
    forge 沒有結論時才看 herdr：lead 在工作為進行中，已不在為疑似異常。上報過的列每次重讀（沒有推送）：
    標籤已移除（決定後 lead 重跑）就回到進行中。forge 讀取失敗回 unknown，不動任何狀態（不判完成、不判異常）。
    回傳 skipped、unknown、alive、reported、abnormal。"""
    row = table.rows.get(n)
    if row and row["state"] == "完成":
        return "skipped"
    fs = None
    if forge is not None:
        try:
            fs = forge(n)   # 回 None：這個 issue 沒有讀取器，視同沒給 forge
        except Exception:  # noqa: BLE001  forge 讀不到：不動，下次再查
            return "unknown"
    if fs is not None:
        if table.on_forge(n, fs, now):
            return "reported"
        if row and row["state"] in ESCALATED_STATES:
            table._set(n, "進行中", now)   # 上報標籤已移除：lead 依決定重跑中
    if row and row["state"] not in LIVE_STATES + ("疑似異常",):
        return "skipped"   # 被擋（派工失敗或 herdr 回報 blocked）、沒有讀取器時的上報狀態：保留，不由 herdr 改寫
    try:
        rc, out = run(_h(machine, ["agent", "list"]))
        agents = json.loads(out)["result"]["agents"] if rc == 0 else None
    except Exception:  # noqa: BLE001
        agents = None
    if agents is None:
        return "unknown"
    mine = next((a for a in agents if a.get("name") == lead_name(n)), None)
    if mine:
        table.on_agent_status(n, mine.get("agent_status"), now)
        return "alive"
    if not row or row["state"] != "疑似異常":
        table.lead_gone(n, now)
    return "abnormal"


def forge_readers(cfg_path=None, factory=None):
    """依設定檔建立 forge 讀取器（#371），以設定檔路徑快取；回傳 for_row(row)->forge(n) 或 None。
    --config 優先，其次派工時記在列上的 config；兩者都沒有或建立失敗回 None（refresh 不讀 forge，不判完成）。"""
    cache = {}

    def build(path):
        if path not in cache:
            try:
                if factory:
                    cache[path] = factory(path)
                else:
                    import tomllib
                    import forge_state
                    with open(path, "rb") as f:
                        cache[path] = forge_state.reader(tomllib.load(f))
            except Exception as e:  # noqa: BLE001  設定或帳號有誤：不讀 forge
                print(f"警告：無法建立 forge 讀取器（{type(e).__name__}: {str(e)[:120]}）；狀態只依 herdr 推導，不判完成",
                      file=sys.stderr)
                cache[path] = None
        return cache[path]

    def for_row(row):
        path = cfg_path or (row or {}).get("config")
        return build(path) if path else None
    return for_row


def warn_missing_config(rows, cfg_path=None):
    """沒有 --config、列上也沒有記設定檔（#371 之前派工的舊狀態檔）時，在標準錯誤列出這些 issue：它們不讀 forge、不判完成。"""
    if cfg_path:
        return []
    missing = sorted(n for n, r in rows.items() if r.get("state") != "完成" and not r.get("config"))
    if missing:
        print("警告：" + "、".join(f"#{n}" for n in missing) + " 在狀態表沒有記設定檔（#371 之前派工），不讀 forge、不判完成；"
              "請加 --config <設定檔>", file=sys.stderr)
    return missing


def lead_run_command(config, issue, slug, ws, cwd, base=None, branch_type=None, no_behavior=False,
                     skip_issue_lint=None, abandon=None, decision=None, decided_by="coordinator"):
    """lead 在自己的 pane 內要執行的 lead_run.py 指令（路徑全部經 shlex.quote）。
    不帶 --coordinator、--report-file（#371）：lead 不回傳 coordinator，狀態以 forge 為準。
    abandon（#243）：放棄這個 issue 的原因；有值就加 --abandon（只允許 PR 已關閉未合併或尚無 PR）。
    decision（#296）：上報後的決定原文；有值就加 --decision，由 lead_run 記錄、移除上報標籤並重新派工。
    decided_by（#377）：實際決定者；預設 coordinator（不加旗標），只有使用者親自決定時給 "owner"（加 --decided-by owner）。"""
    q = shlex.quote
    # 只傳設定檔路徑（#174）：worktree-add.sh 靠 HERDR_TRACKS_CONFIG 決定是否自動信任；不傳任何 token
    parts = ["HERDR_TRACKS_CONFIG=" + q(config), "python3", "-I", q(os.path.join(HERE, "lead_run.py")), "--config", q(config), "--issue", str(issue),
             "--slug", q(slug), "--ws", q(ws), "--cwd", q(cwd)]
    if base:
        # 只在明確指定時傳遞；沒給就讓 lead_run.py 解析 repo 預設分支（#176、#183）
        parts += ["--base", q(base)]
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
        if decided_by not in ("coordinator", "owner"):
            raise ValueError(f"decided_by 只能是 coordinator 或 owner：{decided_by!r}")
        if decided_by == "owner":
            parts += ["--decided-by", "owner"]
    return " ".join(parts)


def decide(io, target, n, kind, basis, text, date=None, by="coordinator"):
    """coordinator.py decide（#377）：把決定記錄到相關 issue 或 PR（target 為 issue 或 pr），標題與標記寫實際決定者
    （預設 coordinator；使用者在對話中親自決定的才給 owner）。io 提供 comment／pr_comment（lead 帳號的 LeadIO）。
    缺依據、決定者無權、含個資丟 ValueError，不留言。回傳留言網址。"""
    import decisions
    errs = report._scan(str(text or "")) + report._scan(str(basis or ""))
    if errs:
        raise ValueError("決定內容未通過檢查：" + "；".join(sorted(set(errs))))
    body = decisions.decision_comment(by, kind, basis, text, date or time.strftime("%Y-%m-%d"))
    if target == "pr":
        return io.pr_comment(n, body)
    if target != "issue":
        raise ValueError(f"target 只能是 issue 或 pr：{target!r}")
    return io.comment(n, body)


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


def _emit(obj):
    print(json.dumps(obj, ensure_ascii=False))


def _flush_notifications(t):
    out = []
    while True:
        m = t.pop_notification()
        if m is None:
            return out
        out.append(m)


def _warn_state_in_worktree(state):
    """狀態表若放在 git 工作樹內（src 或 worktree）會弄髒它們：只警告，不阻擋（#214）。"""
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
BATCH_OPTIONS = ("config", "ws", "cwd", "base", "branch_type", "machine", "workspace", "box")   # 不含 coordinator（#371）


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
            for k in ("base", "branch_type", "machine", "workspace", "box"):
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


def run_decide(a, io=None):
    """decide 子指令：以 lead 帳號（coordinator 讀寫 forge 用的帳號）留決策留言；io 測試時注入。"""
    try:
        if io is None:
            import tomllib
            import lead_io
            import roles
            with open(a.config, "rb") as f:
                cfg = tomllib.load(f)
            lead = roles.resolve_accounts(cfg).get("lead")
            if not lead or not (cfg.get("forge") or {}).get("repo"):
                raise ValueError("設定缺少 forge.repo 或 lead 帳號")
            io = lead_io.LeadIO(cfg["forge"]["repo"], lead)
        target, n = ("pr", a.pr) if a.pr is not None else ("issue", a.issue)
        url = decide(io, target, n, a.kind, a.basis, a.text, by=a.by)
    except Exception as e:  # noqa: BLE001  設定、權限、內容或 gh 失敗：不留言、回報原因
        _emit({"error": f"decide 失敗：{str(e)[:300]}"})
        return 1
    _emit({"decided": n, "target": target, "by": a.by, "url": url})
    return 0


def main(argv=None, run=None, launcher=None, now=None, git=None, gh=None, resources=None, forge=None, decide_io=None):
    """forge：注入的 forge(n)->dict（測試用）；沒給就依 --config 或派工時記下的設定檔建立（forge_state.reader）。"""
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
    d.add_argument("--coordinator", dest="ignored_coordinator_name", metavar="NAME",
                   help="已不使用：coordinator 的 session 名稱改由設定檔 [coordinator] name 提供（#380）；保留旗標只為相容（給了只警告）")
    st = sub.add_parser("status", help="印出狀態表並套用心跳逾時")
    w = sub.add_parser("watch", help="以 herdr agent wait 監控 lead 並更新狀態")
    w.add_argument("--issue", type=int, required=True)
    w.add_argument("--timeout-ms", type=int, default=600000)
    w.add_argument("--machine")
    r = sub.add_parser("report", help="已移除（#371）：lead 不回傳 coordinator；狀態與整組關閉改由 status --refresh 依 forge 判定")
    r.add_argument("--line")
    r.add_argument("--machine")
    r.add_argument("--no-close", action="store_true")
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
    for p in (st, w):
        p.add_argument("--config", help="讀 forge 用的設定檔（#371）；沒給就用派工時記在狀態表的設定檔")
    st.add_argument("--refresh", action="store_true",
                    help="從 forge 讀狀態（交接留言、狀態標籤、PR）並以 herdr 的 lead 狀態補判進行中與異常（#187、#371）；沒給就只讀存檔")
    st.add_argument("--machine", help="與 --refresh 搭配：lead 所在的機器")
    st.add_argument("--stale-timeout", type=int, help="進行中超過這麼多秒沒更新就標成疑似卡住")
    st.add_argument("--stuck", action="store_true", help="以副作用判斷卡住（#309）：唯讀讀 i<n>- agent 的畫面、worktree 最後 commit、交接結果檔")
    st.add_argument("--stuck-after", action="append", default=[], metavar="ROLE=SEC",
                    help="與 --stuck 搭配：覆寫某角色的時限（lead、builder、tester、review、default），可重複")
    rl = sub.add_parser("relay", help="上報轉給使用者：須附 decisions.py lookup 結果（#377）")
    rl.add_argument("--line", required=True, help="`<上報標籤> #<n> <url>`")
    rl.add_argument("--question", help="要問使用者的事（needs-coordinator 沒給就只寫成 coordinator 依 contract 決定）")
    rl.add_argument("--lookup-file", help="decisions.py lookup 的輸出 JSON")
    dc = sub.add_parser("decide", help="把 owner 或 coordinator 的決定記錄到 issue／PR（#377）")
    dc.add_argument("--config", required=True)
    tgt = dc.add_mutually_exclusive_group(required=True)
    tgt.add_argument("--issue", type=int)
    tgt.add_argument("--pr", type=int)
    dc.add_argument("--kind", required=True, help="決定類型（decisions.KINDS）")
    dc.add_argument("--basis", required=True, help="依據（規則、issue、contract 位置）")
    dc.add_argument("--by", choices=("coordinator", "owner"), default="coordinator",
                    help="實際決定者；預設 coordinator，使用者在對話中親自決定的才給 owner")
    dc.add_argument("text", help="決定")
    import dashboard
    dashboard.add_args(sub.add_parser("dashboard", help="長時間運行的只讀看板：定期刷新、狀態變化主動通知、效能指標（#324）"))
    a = ap.parse_args(argv)
    if a.cmd == "dashboard":
        return dashboard.main(a, run=run, now=now, git=git, forge=forge)
    if a.cmd == "decide":
        return run_decide(a, decide_io)
    if a.cmd == "relay":
        try:
            lk = None
            if a.lookup_file:
                with open(a.lookup_file, encoding="utf-8") as f:
                    lk = json.load(f)
            print(relay_to_user(a.line, a.question, lk))
        except (OSError, ValueError) as e:
            _emit({"error": str(e)[:300]})
            return 1
        return 0
    if a.cmd == "dispatch" and a.issue is not None and not a.slug:
        ap.error("--issue 需要 --slug")
    if a.cmd == "dispatch" and a.issues and (a.no_behavior or a.skip_issue_lint is not None):
        ap.error("--no-behavior、--skip-issue-lint 只適用單一 --issue（各 issue 不同，批次不轉傳）")
    ts = now if now is not None else time.time()
    if a.cmd == "expand" or (a.cmd == "dispatch" and a.issues):   # 以 token 換時間（#317）：批次與 expand
        return run_expand(a, run, launcher, ts, gh, resources)
    if a.cmd == "report":   # 狀態不再來自 lead 的回報行（#371）
        _emit({"error": "report 已移除（#371）：lead 不回傳 coordinator，狀態以 forge 為準；請用 status --refresh "
                        "（從 forge 讀交接留言與狀態標籤，done 時整組關閉）"})
        return 1
    t = StatusTable.load(a.state)
    readers = forge_readers(getattr(a, "config", None))
    if forge is None and (a.cmd == "watch" or (a.cmd == "status" and a.refresh)):
        warn_missing_config({n: r for n, r in t.rows.items() if a.cmd != "watch" or n == a.issue}, getattr(a, "config", None))

    def forge_for(n):
        return forge if forge is not None else readers(t.rows.get(n))   # None：沒有設定檔，不讀 forge

    if a.cmd == "dispatch":
        import roles
        try:
            import tomllib
            with open(a.config, "rb") as f:
                cfg = tomllib.load(f)
            resolved = roles.resolve_all(cfg, a.ws)
            gh_user = resolved["accounts"].get("lead")
            if not gh_user:
                raise ValueError("設定缺少 lead 帳號")
            coord = roles.require_coordinator(resolved["coordinator"])   # lead 的 session message 收件者（#380），必填
            sandbox.load_config(cfg)      # [sandbox] 有誤就是設定錯誤（#280）
        except (OSError, ValueError) as e:
            _emit({"error": f"設定檔有誤：{e}"})
            return 1
        try:    # use 預檢（#251）：與 lead_run 共用同一個 gate，在任何 herdr 呼叫與狀態表寫入之前；沒有略過旗標
            rc, pre = use_check.gate(a.ws, cfg, logged_in=use_check.gh_logged_in, config=a.config)
        except ValueError as e:
            _emit({"error": f"設定檔有誤：{e}"})
            return 1
        if rc:
            _emit(use_check.blocked_payload(pre))
            return rc
        if a.ignored_coordinator_name is not None:   # 舊指令相容（#371）：不再傳給 lead，只警告
            print("警告：--coordinator 已不使用：coordinator 的 session 名稱改由設定檔 [coordinator] name 提供（#380），"
                  "這個旗標的值不生效", file=sys.stderr)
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
        cmd = lead_run_command(a.config, a.issue, a.slug, a.ws, a.cwd, a.base,
                               a.branch_type, a.no_behavior, skip_issue_lint=a.skip_issue_lint)
        try:
            # lead 的 pane 一律在 <ws>/src（#388，skill 由 repo 內 .claude/skills 提供）；--cwd 只交給 lead_run 給 reviewer／tester
            name = launcher(a.issue, a.config, a.workspace, os.path.join(a.ws, "src"), gh_user, cmd=cmd, box=_team_box(a),
                            coordinator=coord)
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
        t.dispatched(a.issue, ts, config=a.config)
        t.save(a.state)
        _emit({"dispatched": a.issue, "agent": name})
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
        fg = forge_for(a.issue)
        if fg is not None or not status:   # forge 為準（#371）；wait 失敗（agent 已結束或不存在）時同樣改讀（#187）
            refresh(a.issue, run, a.machine, t, ts, forge=fg)
        else:
            t.on_agent_status(a.issue, status, ts)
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
            refresh(n, run, a.machine, t, ts, forge=forge_for(n))
        for n in sorted(t.rows):   # forge 判定完成卻還沒關閉的 issue：整組關閉（#188、#371）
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
