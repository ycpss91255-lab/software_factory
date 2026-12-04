"""issue lead（#143）：每個 issue 一個 herdr 長駐 agent，全權負責該 issue 到完成並主動回報。

全部以 herdr 啟動：coordinator 呼叫 launch() 開 `i<n>` tab 與 `i<n>-claude-lead`；lead 在自己的 tab 內
跑該 issue 的 workflow（workflow 只是薄層）。本模組只含判斷與流程，對外動作（驗收、修正、合併、清理、
留言、label、通知）一律經注入的 io，所以能以假資料測試；實際的 gh 呼叫由 io 實作者負責（帳號明確、不用 gh auth switch）。

只在三種情況上報（report.KINDS）：需要使用者決定、無法恢復的阻礙（含閘門連續失敗超過上限）、跨 issue 衝突。
其餘由 lead 自己處理。完成時一定留最終交接留言（#122）並以 report.py 的一行格式回報。
"""
import hashlib
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # python -I 不含腳本目錄
import handoff  # noqa: E402
import herdr_drive  # noqa: E402
import lead_io  # noqa: E402
import report  # noqa: E402
import seams  # noqa: E402
import team_layout  # noqa: E402

ESCALATION_KINDS = report.KINDS
# lead 能自己決定並記錄的類別（#124）；範圍、seam、跳過、不可逆操作一律上報。
LEAD_DECIDES = ("approve", "reject", "return", "merge")
MAX_FAILURES = 3
ROLE = "supervisor"  # 交接區塊的角色列舉尚未含 lead（#122）；lead 取代 supervisor 的驗收職責


def lead_name(issue):
    return f"i{issue}-claude-lead"


def tab_label(issue):
    return f"i{issue}"


def prompt(issue, config_path, cmd=None):
    """啟動 lead 的 prompt：只含 issue 編號與設定檔路徑，其餘規則在 skill 的 references/lead.md。
    有 cmd（lead_run.py 的完整指令，#164）時，改為要求執行該指令並依結束碼處理。"""
    if cmd:
        return (f"你是 issue #{issue} 的 lead。在這個 pane 執行下列指令，並依結束碼處理：\n{cmd}\n"
                f"結束碼 0 = 完成，4 = 驅動中的 agent 需要處理或仍在工作（讀 stdout 的 reason 與 detail：blocked 且有 approve_cmd 就執行那個"
                f"指令（approvals.py，依政策判定後才回應核准提示並留稽核紀錄；結束碼 0 已批准、2 已拒絕、3 上報、4 沒有提示），"
                f"不要自己手動送按鍵；結束碼 3 或信任資料夾的提示就依 references/lead.md 上報給使用者；running 就直接重跑），"
                f"處理後以相同指令重跑即可接續，不會重複交派；"
                f"2 或 3 = 已完成上報，結束；1 = 參數或設定錯誤，回報給使用者。不要自己審查內容或繞過這個指令。")
    return (f"你是 issue #{issue} 的 lead。依 herdr-tracks skill 的 references/lead.md，用設定檔 {config_path} "
            f"全權負責這個 issue 到完成：驅動 builder／tester、請 reviewer 審、依閘門判斷通過或退回、經 lead_run 合併（--merge；不自己下 gh pr merge，政策會擋）、清理。"
            f"只有需要使用者決定、無法恢復的阻礙、跨 issue 衝突才上報（issue 依原因加 needs-decision／needs-info／ready-for-human 並留決策請求）；"
            f"完成時留最終交接留言並回報一行狀態。")


def launch(issue, config_path, workspace, cwd, gh_user, herdr=None, model=None, effort=None, sleep=None, cmd=None, box=None):
    """以 herdr 開 `i<n>` tab、初始化帳號環境、啟動 `i<n>-claude-lead` 並送出 prompt。herdr 可注入假的。"""
    herdr = herdr or herdr_drive.herdr
    sleep = sleep or time.sleep
    name = lead_name(issue)
    def run(argv):   # 把注入的 herdr(*args)->dict 轉成 team_layout 的 run(argv)->(rc, out)
        try:
            return 0, json.dumps(herdr(*argv))
        except RuntimeError as e:
            return 1, str(e)
    # issue team 版面（#271）：lead 是 `i<n>` tab 的根 pane，由 team_layout 建立
    pane = team_layout.ensure_slot(tab_label(issue), "lead", box or herdr_drive.default_box(None), workspace=workspace,
                                   cwd=cwd, run=run)["pane_id"]
    herdr("pane", "run", pane, herdr_drive.pane_init_cmd(gh_user, cwd, issue=issue))
    sleep(3)
    herdr("agent", "start", name, "--kind", "claude", "--pane", pane, "--timeout", "120000",
          "--", *herdr_drive.start_args("claude", name, model, effort))
    herdr("agent", "prompt", name, prompt(issue, config_path, cmd))
    return name


def load_seams(issue, io):
    """經 io.issue_body 讀 issue 內文並解析「## Test seams」（#121）；回傳 (seams, errors)，不再由呼叫端手動帶入。"""
    return seams.parse_seams(io.issue_body(issue))


def judge(result, failures, max_failures=MAX_FAILURES):
    """依一次驗收結果決定下一步，回傳 {"action": merge|return|escalate, ...}。

    result 欄位：gates_ok、review（pass／return）、feedback、decision（需要決定的事）、conflict（他 issue）、blocker。
    """
    if result.get("blocker"):
        return {"action": "escalate", "escalation": {"kind": "unrecoverable", "question": result["blocker"]}}
    if result.get("conflict") is not None:
        return {"action": "escalate", "escalation": {
            "kind": "cross_issue_conflict", "other_issue": result["conflict"],
            "question": f"與 #{result['conflict']} 的改動衝突，需要排定順序或調整範圍"}}
    decisions = []
    d = result.get("decision")
    if d:
        if d.get("kind") not in LEAD_DECIDES:
            return {"action": "escalate", "escalation": {
                "kind": "needs_decision", "question": d.get("question", ""), "decision_kind": d.get("kind"),
                "options": d.get("options"), "recommendation": d.get("recommendation")}}
        decisions.append(d)
    if result.get("gates_ok") and result.get("review") == "pass":
        return {"action": "merge", "decisions": decisions}
    if failures >= max_failures:
        return {"action": "escalate", "escalation": {
            "kind": "unrecoverable",
            "question": f"閘門或審查連續 {failures} 次未通過，超過上限 {max_failures}；最後的回饋：{result.get('feedback', '')}"}}
    return {"action": "return", "feedback": result.get("feedback", ""), "decisions": decisions}


def _block(issue, status, pr, sha, decisions, blockers, nxt, task_hash=""):
    return {"phase": "report", "role": ROLE, "issue": issue, "pr": pr, "head_sha": sha or "",
            "status": status, "decisions": decisions, "blockers": blockers, "next": nxt, "task_hash": task_hash}


def escalation_hash(kind, question):
    """上報內容的去重標記（#218）：同一種阻礙（類別與問題相同）得到同一個值。"""
    return "esc-" + hashlib.sha256(f"{kind}|{question}".encode("utf-8")).hexdigest()[:12]


def _already(io, name, default, *args):
    """去重用的查詢（#218）：io 沒提供、或查詢失敗都回 default（保守：照舊上報），不中斷上報。"""
    try:
        return bool(_hook(io, name, default, *args))
    except Exception:  # noqa: BLE001
        return default


def _audit_text(io, issue):
    """核准紀錄段落（#205）：io 提供 audit_section 才附上；讀取失敗或沒有紀錄一律當作沒有，不影響流程。"""
    fn = getattr(io, "audit_section", None)
    if not fn:
        return ""
    try:
        sec = fn(issue)
    except Exception:  # noqa: BLE001 — 稽核段落是附加資訊
        return ""
    return ("\n\n" + sec.strip()) if sec and sec.strip() else ""


def _hook(io, name, default, *args):
    """io 可選的續跑掛鉤（#210）：沒有就回預設值。掛鉤本身的例外不吞掉，交給 run_issue_safe 記為 blocked。"""
    fn = getattr(io, name, None)
    return fn(*args) if fn else default


def run_issue(issue, io, max_failures=MAX_FAILURES):
    """一個 issue 的完整流程；回傳 {"status": done|blocked|needs-decision, "report": 一行回報}。

    續跑（#210）：io.resume_state 回報目前階段——start／verify 從頭或從驗收接；wrapup（PR 已合併）只補收尾，
    不再驗收、不再合併；blocked（PR 已關閉未合併）上報。io.fix_rounds 是先前已用掉的退回輪數，計入上限。
    """
    rs = _hook(io, "resume_state", {"stage": "start"}, issue) or {"stage": "start"}
    if rs["stage"] == "blocked":
        return _escalate(issue, io, {"kind": "unrecoverable", "question": rs.get("reason") or "PR 狀態無法續跑"})
    if rs["stage"] == "wrapup":
        return _wrapup(issue, io, {"pr": rs.get("pr"), "head_sha": rs.get("head_sha")}, [], bool(rs.get("reported")))
    failures = int(_hook(io, "fix_rounds", 0, issue) or 0)
    while True:
        res = io.verify(issue)
        act = judge(res, failures, max_failures)
        if act["action"] == "return":
            io.fix(issue, act["feedback"])
            failures += 1
            continue
        break
    if act["action"] == "merge":
        try:
            for d in act["decisions"]:
                io.record_decision(issue, d)
            m = io.merge(issue)
        except lead_io.GhError as e:   # 合併被拒、逾時、被移出 queue：無法恢復的阻礙，上報而不是中斷（#164）
            act = {"action": "escalate", "escalation": {"kind": "unrecoverable", "question": f"合併失敗：{e}"}}
        else:
            return _wrapup(issue, io, m, [d.get("summary", "") for d in act["decisions"]], False)
    return _escalate(issue, io, act["escalation"])


def _wrapup(issue, io, merged, decisions, reported):
    """合併之後的收尾（#210）：清理、最終交接留言、回報。每一步失敗只記錄並繼續，最後在留言列出未完成項；
    合併已經成功，所以一律回報 done，不因收尾失敗而上報或重新合併。reported 為真表示最終交接留言已存在，不重貼。"""
    incomplete = []
    _step("cleanup", lambda: io.cleanup(issue), incomplete)
    url = None
    if not reported:
        prose = f"issue #{issue} 已通過閘門與審查並以 merge commit 合併（PR #{merged.get('pr')}）。"
        prose += "清理完成。" if "cleanup" not in incomplete else "清理未完成。"
        prose += _audit_text(io, issue)   # 核准紀錄（#205）：有紀錄才附上，失敗不影響完成
        if incomplete:
            prose += ("\n\n未完成項：" + "、".join(incomplete) +
                      "。已記錄，需要人工補做；重跑同一個指令只會補做收尾，不會再合併。")
        nxt = "無" if not incomplete else "補做未完成項：" + "、".join(incomplete)
        block = _block(issue, "ok", merged.get("pr"), merged.get("head_sha"), decisions, [], nxt)
        url = _step("comment", lambda: io.comment(issue, handoff.render(prose, block)), incomplete)
    if not url:
        url = _step("issue_url", lambda: io.issue_url(issue), incomplete) or ""
    line = report.format_report({"status": "done", "issue": issue, "handoff_url": url})
    _step("notify", lambda: io.notify(line), incomplete)
    res = {"status": "done", "report": line}
    if incomplete:
        res["incomplete"] = incomplete
    return res


def _step(name, fn, incomplete):
    """盡力執行一個記錄步驟；失敗只記入 incomplete，不中斷其餘步驟（#186）。"""
    try:
        return fn()
    except Exception:  # noqa: BLE001 - 記錄步驟失敗不得讓上報本身失敗
        incomplete.append(name)
        return None


def _escalate(issue, io, escalation):
    """上報：決策請求留言、依原因加標籤、通知 coordinator。缺欄位補預設；內容未通過格式或隱私檢查時改用泛用訊息；
    任何一步失敗都不丟例外，只在回傳的 incomplete 列出（#186）。"""
    incomplete = []
    url = _step("issue_url", lambda: io.issue_url(issue), incomplete) or ""
    e = report.fill_escalation_defaults({**escalation, "issue": issue, "url": url})
    status = "needs-decision" if e["kind"] == "needs_decision" else "blocked"
    date = time.strftime("%Y-%m-%d")
    try:
        prose = report.format_decision_request(e, date)
        question = e["question"]
    except ValueError as ve:
        question = "上報內容未通過格式或隱私檢查，已改用泛用訊息；詳情見 lead 的終端輸出"
        prose = f"決策請求（{date}）\n\n問題：{question}（{ve}）\n"
    thash = escalation_hash(e["kind"], question)
    block = _block(issue, "blocked", None, "", [], [question],
                   "等待 owner 決定" if status == "needs-decision" else "等待排除阻礙", thash)
    # 同一阻礙重複上報（重跑 lead）時，不重貼相同留言、不重加標籤（#218）；通知 coordinator 照舊
    if not _already(io, "has_comment", False, issue, thash):
        _step("comment", lambda: io.comment(issue, handoff.render(prose, block)), incomplete)
    label = report.label_for(e)
    held = any(_already(io, "has_label", False, issue, n) for n in (label, *(report.LEGACY_LABELS if label == "needs-decision" else ())))
    if not held:
        _step("label", lambda: io.add_label(issue, label), incomplete)
    try:
        line = report.format_notify(e)
    except ValueError:
        line = f"{label} #{issue} {url}".strip()
    _step("notify", lambda: io.notify(line), incomplete)
    res = {"status": status, "report": line}
    if incomplete:
        res["incomplete"] = incomplete
    return res


def run_issue_safe(issue, io, max_failures=MAX_FAILURES, passthrough=(), err=None):
    """run_issue 的外層保護（#186）：未預期的例外不得靜默中斷，一律記為 blocked 並盡力留下上報記錄。

    passthrough：要原樣丟出的例外型別（例如「等待中」的信號，由呼叫端處理）。例外細節只寫標準錯誤，不貼到 GitHub。
    """
    err = err or sys.stderr
    try:
        return run_issue(issue, io, max_failures)
    except passthrough:
        raise
    except Exception as exc:  # noqa: BLE001
        print(f"lead 未預期的例外：{type(exc).__name__}: {exc}", file=err)
        res = _escalate(issue, io, {
            "kind": "unrecoverable",
            "question": f"lead 流程發生未預期的例外（{type(exc).__name__}），流程已中止並記為 blocked；詳細訊息見 lead 的終端輸出。"})
        res.update({"status": "blocked", "reason": "unexpected_exception", "error": type(exc).__name__})
        return res
