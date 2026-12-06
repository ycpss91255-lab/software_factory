"""issue lead（#143）：每個 issue 一個 herdr 長駐 agent，全權負責該 issue 到完成。

全部以 herdr 啟動：coordinator 呼叫 launch() 開 `i<n>` tab 與 `i<n>-claude-lead`；lead 在自己的 tab 內
跑該 issue 的 workflow（workflow 只是薄層）。本模組只含判斷與流程，對外動作（驗收、修正、合併、清理、
留言、label）一律經注入的 io，所以能以假資料測試；實際的 gh 呼叫由 io 實作者負責（帳號明確、不用 gh auth switch）。

只在三種情況上報（report.KINDS）：需要使用者決定、無法恢復的阻礙（含閘門連續失敗超過上限）、跨 issue 衝突。
其餘由 lead 自己處理。完成時一定留最終交接留言（#122）；回傳結果含 report.py 格式的一行（只印在 lead 自己的輸出）。
lead 不回傳 coordinator（#371）：完成與上報只寫到 forge（交接留言與狀態標籤），coordinator 需要時從 forge 讀取。
"""
import hashlib
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # python -I 不含腳本目錄
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shared"))  # 共用程式（#287）
import handoff  # noqa: E402
import herdr_drive  # noqa: E402
import lead_io  # noqa: E402
import report  # noqa: E402
import seams  # noqa: E402
import team_layout  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ESCALATION_KINDS = report.KINDS
# lead 能自己決定並記錄的類別（#124）；範圍、seam、跳過、不可逆操作一律上報。
LEAD_DECIDES = ("approve", "reject", "return", "merge")
MAX_FAILURES = 3
ROLE = "supervisor"  # 交接區塊的角色列舉尚未含 lead（#122）；lead 取代 supervisor 的驗收職責

# 整組關閉時，在「關閉 agent 與 pane」之後、「清理 worktree」之前依序執行的掛鉤（#243）。
# 清理 docker 資源（#248）之後以 register_cleanup_hook("docker", fn) 掛進來；fn(issue, io) 失敗（丟例外）視同該步失敗。
CLEANUP_HOOKS = []


def register_cleanup_hook(name, fn):
    """註冊整組關閉的掛鉤；同名的掛鉤只留最後一個。回傳 fn，可當裝飾器用。"""
    CLEANUP_HOOKS[:] = [h for h in CLEANUP_HOOKS if h[0] != name] + [(name, fn)]
    return fn


# lead 不以 herdr 傳訊給 coordinator（#371）；上報與跨 issue 訊息改走 session message（#380）：寫進 lead 的任務文字，
# 政策另擋 lead 對 coordinator 送 herdr agent prompt／pane send-text
NO_RETURN = ("完成資訊只寫到 forge（最終交接留言），不通知 coordinator，coordinator 需要時自己查 forge；"
             "不得以 herdr（agent prompt、pane send-text 等）傳訊給 coordinator 或其他 issue 的 lead（政策擋）。"
             "使用者只與 coordinator 和 lead 互動：下層（builder、tester、reviewer、researcher）需要人介入時，"
             "不請使用者操作下層 pane，以 needs-coordinator 上報（#380）。")


def notify_text(coordinator):
    """lead 傳給 coordinator 的 session message 規則（#380）：只送 lead_run 或 session_message.py 印出的固定格式一行。"""
    who = f"coordinator session `{coordinator}`" if coordinator else "coordinator session（名稱見設定檔 [coordinator] name）"
    return (f"lead_run 上報（結束碼 2 或 3）時，stdout 在結果 JSON 之後多一行固定格式 `<標籤> #<n> <留言連結>`："
            f"以 SendMessage 把這一行原樣送給 {who}，不加任何其他內容；done 不送，沒有這一行也不送。"
            f"其他要給 coordinator 或其他 issue lead（i<m>-claude-lead）的訊息，一律先以 "
            f"python3 -I herdr-tracks/use/session_message.py（skill 的相對路徑，同 references/lead.md；不寫絕對路徑以免帶出家目錄）記錄在 issue 並組出固定格式一行，再以 SendMessage 原樣送出。")


def lead_name(issue):
    return f"i{issue}-claude-lead"


def tab_label(issue):
    return f"i{issue}"


def prompt(issue, config_path, cmd=None, coordinator=None):
    """啟動 lead 的 prompt：只含 issue 編號與設定檔路徑，其餘規則在 skill 的 references/lead.md。
    有 cmd（lead_run.py 的完整指令，#164）時，改為要求執行該指令並依結束碼處理。
    coordinator：coordinator 的 session 名稱（設定檔 [coordinator] name，#380），寫進 session message 的收件者。"""
    notify = notify_text(coordinator)
    if cmd:
        return (f"你是 issue #{issue} 的 lead。在這個 pane 執行下列指令，並依結束碼處理：\n{cmd}\n"
                f"結束碼 0 = 完成，4 = 驅動中的 agent 需要處理或仍在工作（讀 stdout 的 reason 與 detail：blocked 且有 approve_cmd 就執行那個"
                f"指令；有 approve_cmds 就逐一執行其中全部指令（每位停在核准畫面的角色各一個，已含 approve_cmd）（approvals.py，依政策判定後才回應核准提示並留稽核紀錄；結束碼 0 已批准、2 已拒絕、3 上報、4 沒有提示），"
                f"不要自己手動送按鍵；blocked 但沒有 approve_cmd（下層畫面暫時無法辨識）就稍候再以相同指令重跑，同一畫面持續太久 lead_run 會自己上報；approvals 結束碼 3 就依 references/lead.md 上報：重大清單標 ready-for-human 交給人，信任等下層需要人介入的提示標 needs-coordinator，不請使用者操作下層 pane；running 就直接重跑），"
                f"處理後以相同指令重跑即可接續，不會重複交派；"
                f"2 或 3 = 已完成上報，送出 session message 後結束；1 = 參數或設定錯誤，回報給使用者。不要自己審查內容或繞過這個指令。"
                f"{notify}{NO_RETURN}")
    return (f"你是 issue #{issue} 的 lead。依 tdd-workflow skill 的 references/lead.md，用設定檔 {config_path} "
            f"全權負責這個 issue 到完成：驅動 builder／tester、請 reviewer 審、依閘門判斷通過或退回、經 lead_run 合併（--merge；不自己下 gh pr merge，政策會擋）、清理。"
            f"只有需要使用者決定、無法恢復的阻礙、跨 issue 衝突才上報（issue 依原因加 needs-decision／needs-info／ready-for-human／needs-coordinator 並留決策請求）；"
            f"完成時留最終交接留言。{notify}{NO_RETURN}")


def require_src_cwd(cwd):
    """lead（與 main session）一律在 <ws>/src 啟動（#388）：skill 由 repo 內 .claude/skills 提供，在 <ws>（非 git 上層）
    啟動時載入不到。回傳正規化後的路徑；最後一層不是 src 就丟 ValueError（呼叫端在任何 herdr 呼叫之前檢查）。"""
    norm = str(cwd or "").rstrip("/\\")        # 只去掉結尾分隔符；遠端 Windows 路徑的反斜線保留原樣
    if norm.replace("\\", "/").rsplit("/", 1)[-1] != "src":
        raise ValueError(f"lead 必須在 <ws>/src 啟動（#388），收到的工作目錄是 {cwd!r}")
    return norm


def _soft(herdr):
    """注入的 herdr(*args) 失敗時丟 RuntimeError：轉成 wait_shell_ready 需要的含 error 的 dict。"""
    def call(*args):
        try:
            return herdr(*args)
        except RuntimeError as e:
            return {"error": str(e)}
    return call


def launch(issue, config_path, workspace, cwd, gh_user, herdr=None, model=None, effort=None, sleep=None, cmd=None, box=None,
           coordinator=None):
    """以 herdr 開 `i<n>` tab、初始化帳號環境、啟動 `i<n>-claude-lead` 並送出 prompt。herdr 可注入假的。
    sleep：保留給既有呼叫端，不再使用（固定等待改為 shell 就緒標記，#363）。"""
    import roles
    coordinator = roles.require_coordinator(coordinator)   # session message 的收件者必填（#380）：在任何 herdr 呼叫之前
    cwd = require_src_cwd(cwd)   # lead 在 <ws>/src 啟動（#388）：在任何 herdr 呼叫之前
    herdr = herdr or herdr_drive.herdr
    name = lead_name(issue)
    def run(argv):   # 把注入的 herdr(*args)->dict 轉成 team_layout 的 run(argv)->(rc, out)
        try:
            return 0, json.dumps(herdr(*argv))
        except RuntimeError as e:
            return 1, str(e)
    # issue team 版面（#271）：lead 是 `i<n>` tab 的根 pane，由 team_layout 建立
    pane = team_layout.ensure_slot(tab_label(issue), "lead", box or herdr_drive.default_box(None), workspace=workspace,
                                   cwd=cwd, run=run)["pane_id"]
    # shell 就緒標記出現才啟動（#363，共用 #361 的等待）；逾時關閉 pane 並丟 ShellNotReady
    herdr_drive.wait_shell_ready(_soft(herdr), pane, lambda m: herdr_drive.pane_init_cmd(gh_user, cwd, issue=issue, marker=m))
    herdr("agent", "start", name, "--kind", "claude", "--pane", pane, "--timeout", "120000",
          "--", *herdr_drive.start_args("claude", name, model, effort))
    # 先讀畫面、清空輸入框；核准提示在畫面上就不送（#356），比照 herdr 的 agent_blocked 以例外回報給 coordinator
    sent = herdr_drive.prompt_agent(lambda argv: herdr(*argv),
                                    lambda: herdr_drive.read_text(herdr("agent", "read", name, "--source", "visible")),
                                    name, prompt(issue, config_path, cmd, coordinator))
    if "waiting" in sent:
        raise RuntimeError(f"herdr agent prompt {name} 未送出：agent_blocked（{sent['waiting']}，#356）")
    return name


def load_seams(issue, io):
    """經 io.issue_body 讀 issue 內文並解析「## Test seams」（#121）；回傳 (seams, errors)，不再由呼叫端手動帶入。"""
    return seams.parse_seams(io.issue_body(issue))


def judge(result, failures, max_failures=MAX_FAILURES):
    """依一次驗收結果決定下一步，回傳 {"action": merge|return|escalate, ...}。

    result 欄位：gates_ok、review（pass／return）、feedback、decision（需要決定的事）、conflict（他 issue）、blocker、
    reason（blocker 的上報原因，report.STOP_REASONS；lead_run 的每個停止點都指定，#367；沒帶時視為 unrecoverable）、
    pre_existing（base 上已重現的既有問題，#306：不擋，合併時帶給最終交接留言）。
    閘門或審查連續失敗達上限是內建停止點，以 coordinator_decision（needs-coordinator）上報，不交給人（#367）。
    """
    if result.get("blocker"):
        kind = result.get("reason") or "unrecoverable"
        if kind not in report.STOP_REASONS:
            raise ValueError(f"停止點的原因不合法：{kind!r}（可用：{', '.join(report.STOP_REASONS)}）")
        return {"action": "escalate", "escalation": {"kind": kind, "question": result["blocker"]}}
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
        act = {"action": "merge", "decisions": decisions, "pre_existing": list(result.get("pre_existing") or [])}
        if result.get("binding"):   # 驗收對象（#313）：合併時逐項比對
            act["binding"] = result["binding"]
        return act
    if failures >= max_failures:
        return {"action": "escalate", "escalation": {
            "kind": "coordinator_decision",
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
        return close_team(issue, io, "merged", rs.get("pr"), rs.get("head_sha"), bool(rs.get("reported")))
    if rs["stage"] == "closed":   # PR 已關閉未合併（#243）：不再 blocked，整組關閉
        return close_team(issue, io, "closed", rs.get("pr"), rs.get("head_sha"), bool(rs.get("reported")))
    failures = int(_hook(io, "fix_rounds", 0, issue) or 0)
    recorded = False
    while True:
        res = io.verify(issue)
        act = judge(res, failures, max_failures)
        if act["action"] == "return":
            before = _hook(io, "fix_rounds", None, issue)
            io.fix(issue, act["feedback"])
            after = _hook(io, "fix_rounds", None, issue)
            # 依 io 實際累加的輪數計（#355）：同一輪結果再退回時 Runner 不累加，這裡也不算；沒有掛鉤時照舊每次加 1
            failures += max(0, int(after) - int(before)) if before is not None and after is not None else 1
            continue
        if act["action"] != "merge":
            break
        why = _hook(io, "merge_guard", None, issue, act.get("binding"))
        if why:
            act = {"action": "escalate", "escalation": {"kind": "coordinator_decision", "question": f"合併閘門拒絕：{why}"}}
            break
        try:
            if not recorded:
                for d in act["decisions"]:
                    io.record_decision(issue, d)
                recorded = True
            # 合併綁定驗收對象（#313）；io 若不收綁定（舊的替身）才退回只傳 issue，真實 io 缺綁定一律拒絕合併
            m = io.merge(issue, act["binding"]) if act.get("binding") else io.merge(issue)
        except lead_io.StaleVerificationError as e:   # 驗收後 head、base 或 PR 變動：回到驗收，計入上限（#313）
            failures += 1
            if failures >= max_failures:
                act = {"action": "escalate", "escalation": {"kind": "coordinator_decision", "question":
                       f"驗收後 PR 連續 {failures} 次變動，超過上限 {max_failures}，未合併：{e}"}}
                break
            continue
        except lead_io.ClosedUnmergedError as e:   # 合併途中 PR 被關閉（例如移出 merge queue）：同樣整組關閉（#243）
            return close_team(issue, io, "closed", e.pr, "", False)
        except lead_io.GhError as e:   # 合併被拒、逾時、被移出 queue：無法恢復的阻礙，上報而不是中斷（#164）
            act = {"action": "escalate", "escalation": {"kind": "unrecoverable", "question": f"合併失敗：{e}"}}
            break
        return close_team(issue, io, "merged", m.get("pr"), m.get("head_sha"), False,
                          decisions=[d.get("summary", "") for d in act["decisions"]],
                          pre_existing=act.get("pre_existing", ()))
    return _escalate(issue, io, act["escalation"])


TEAM_SCOPE = "issue team（非 lead 的 agent 與 pane、worktree、信任記錄、位置表）"


def close_team(issue, io, outcome, pr, head_sha, reported, reason="", decisions=(), pre_existing=()):
    """PR 關閉後整組關閉 issue team 並收尾（#210、#233、#243）；自動路徑與 --abandon 共用這個函式。

    outcome：merged（PR 已合併）、closed（PR 已關閉未合併）、abandoned（--abandon，PR 已關閉未合併或尚無 PR）。
    固定順序：關閉非 lead 的 agent 與 pane → 註冊的掛鉤（CLEANUP_HOOKS，例如 docker 清理）→ 清理（worktree、信任、位置表，並留清理留言）
    → 最終交接留言（forge 上的唯一完成記錄，#371）；lead 與 `i<n>` tab 由 coordinator 依 forge 狀態關閉，lead 不回傳。
    合併已成功時（merged）每步失敗只記錄並繼續，最後在留言列出未完成項（#210）；PR 關閉未合併與放棄沒有這個前提，
    任一步失敗就停在該步、記錄並上報（ready-for-human），不回報 done；重跑同一個指令從頭冪等重試。
    reported 為真表示最終交接留言已存在，不重貼。"""
    _hook(io, "begin_close", None, outcome, pr)
    stop = outcome != "merged"
    incomplete = []
    steps = [("close_agents", lambda: _hook(io, "close_agents", None, issue))]
    steps += [(f"hook:{name}", (lambda f=fn: f(issue, io))) for name, fn in CLEANUP_HOOKS]
    steps.append(("cleanup", lambda: io.cleanup(issue)))
    for name, fn in steps:
        try:
            fn()
        except Exception as e:  # noqa: BLE001
            if not stop:
                incomplete.append(name)
                continue
            detail = str(e)[:200] if isinstance(e, lead_io.GhError) else type(e).__name__
            return _escalate(issue, io, {"kind": "unrecoverable", "question":
                f"整組關閉在「{name}」失敗，已停在該步，未回報完成：{detail}；排除後重跑同一個指令，會從頭冪等重試"})
    url = None
    if not reported:
        if outcome == "merged":
            prose = f"issue #{issue} 已通過閘門與審查並以 merge commit 合併（PR #{pr}）。"
        elif outcome == "closed":
            prose = f"issue #{issue} 的 PR #{pr} 已關閉未合併，lead 依規則整組關閉 {TEAM_SCOPE}，不再保留。"
        else:
            prose = (f"issue #{issue} 已放棄（原因：{reason}）；" + (f"對應的 PR #{pr} 已關閉未合併" if pr else "尚無 PR") +
                     f"，lead 已整組關閉 {TEAM_SCOPE}。")
        prose += "清理完成。" if "cleanup" not in incomplete else "清理未完成。"
        if pre_existing:   # 審查發現的既有問題（#306）：base 上同樣重現，不擋本 PR，列出待開後續 issue（目前不自動開）
            prose += ("\n\n## 既有問題（base 已重現，不擋本 PR；需開後續 issue）\n" +
                      "\n".join(f"- {x}" for x in pre_existing))
        prose += _audit_text(io, issue)   # 核准紀錄（#205）：有紀錄才附上，失敗不影響完成
        if incomplete:
            prose += ("\n\n未完成項：" + "、".join(incomplete) +
                      "。已記錄，需要人工補做；重跑同一個指令只會補做收尾，不會再合併。")
        nxt = "無" if not incomplete else "補做未完成項：" + "、".join(incomplete)
        if pre_existing:
            nxt = ("" if nxt == "無" else nxt + "；") + f"為 {len(pre_existing)} 項既有問題開後續 issue"
        block = _block(issue, "ok", pr, head_sha, list(decisions), [], nxt)
        url = _step("comment", lambda: io.comment(issue, handoff.render(prose, block)), incomplete)
    if not url:
        url = _step("issue_url", lambda: io.issue_url(issue), incomplete) or ""
    line = report.format_report({"status": "done", "issue": issue, "handoff_url": url})
    res = {"status": "done", "report": line}
    if incomplete:
        res["incomplete"] = incomplete
    return res


def _step(name, fn, incomplete):
    """盡力執行一個記錄步驟；失敗只記入 incomplete，不中斷其餘步驟（#186）。"""
    try:
        return fn()
    except Exception as e:  # noqa: BLE001 - 記錄步驟失敗不得讓上報本身失敗
        incomplete.append(name)
        # 原因只寫標準錯誤（已遮蔽 token），不貼到 GitHub；否則 incomplete 只有步驟名，無從判斷（#296）
        print(f"警告：{name} 未完成：{type(e).__name__}: {herdr_drive.redact(str(e))[:300]}", file=sys.stderr)
        return None


def _escalate(issue, io, escalation):
    """上報：決策請求留言、依原因加標籤（只寫 forge，不回傳 coordinator，#371）。缺欄位補預設；內容未通過格式或隱私檢查時改用泛用訊息；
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
    nxt = ("等待 owner 決定" if status == "needs-decision" else
           "等待 coordinator 依 contract 決定" if e["kind"] == "coordinator_decision" else "等待排除阻礙")
    block = _block(issue, "blocked", None, "", [], [question], nxt, thash)
    # 同一阻礙重複上報（重跑 lead）時，不重貼相同留言、不重加標籤（#218）
    if not _already(io, "has_comment", False, issue, thash):
        curl = _step("comment", lambda: io.comment(issue, handoff.render(prose, block)), incomplete)
    else:   # 重跑沒有重貼：沿用既有上報留言的連結（#380）
        curl = _step("comment_url", lambda: _hook(io, "escalation_comment_url", "", issue, thash), [])
    try:
        label = report.label_for(e)
    except ValueError:   # 重大清單誤標 coordinator_decision（#367）：保守地交給人
        label = report.HUMAN_LABEL
    held = any(_already(io, "has_label", False, issue, n) for n in (label, *(report.LEGACY_LABELS if label == "needs-decision" else ())))
    if not held:
        _step("label", lambda: io.add_label(issue, label), incomplete)
    try:
        line = report.format_notify(e)
    except ValueError:
        line = f"{label} #{issue} {url}".strip()
    res = {"status": status, "report": line}
    msg = session_message(label, issue, curl)
    if msg:
        res["session_message"] = msg
    if incomplete:
        res["incomplete"] = incomplete
    return res


def session_message(label, issue, comment_url):
    """上報後給 coordinator 的 session message（#380）：決策請求留言已在 issue 上才有（留言連結）；沒有連結或格式不符回 None
    （原因寫標準錯誤），lead 就不送，coordinator 仍可從 forge 的標籤得知。"""
    if not comment_url:
        print(f"警告：#{issue} 沒有上報留言連結，不輸出 session message（#380）", file=sys.stderr)
        return None
    try:
        return report.format_session_message(label, issue, str(comment_url).strip())
    except ValueError as e:
        print(f"警告：#{issue} 的 session message 不合格式，不輸出：{e}", file=sys.stderr)
        return None


def _guarded(issue, io, fn, passthrough=(), err=None):
    """未預期的例外不得靜默中斷（#186）：fn() 丟例外就記為 blocked 並盡力留下上報記錄。"""
    err = err or sys.stderr
    try:
        return fn()
    except passthrough:
        raise
    except Exception as exc:  # noqa: BLE001
        print(f"lead 未預期的例外：{type(exc).__name__}: {exc}", file=err)
        res = _escalate(issue, io, {   # 工具缺陷：由 coordinator 分流（needs-coordinator，#367）
            "kind": "coordinator_decision",
            "question": f"lead 流程發生未預期的例外（{type(exc).__name__}），流程已中止並記為 blocked；詳細訊息見 lead 的終端輸出。"})
        res.update({"status": "blocked", "reason": "unexpected_exception", "error": type(exc).__name__})
        return res


def run_issue_safe(issue, io, max_failures=MAX_FAILURES, passthrough=(), err=None):
    """run_issue 的外層保護（#186）：未預期的例外不得靜默中斷，一律記為 blocked 並盡力留下上報記錄。

    passthrough：要原樣丟出的例外型別（例如「等待中」的信號，由呼叫端處理）。例外細節只寫標準錯誤，不貼到 GitHub。
    """
    return _guarded(issue, io, lambda: run_issue(issue, io, max_failures), passthrough, err)


def abandon_issue(issue, io, reason, pr, head_sha, reported, err=None):
    """放棄 issue（#243，lead_run.py --abandon）：與 PR 關閉後的自動路徑共用 close_team。
    呼叫端必須先確認 PR 已關閉未合併或尚無 PR，並已在 issue 記錄放棄（lead_io.record_abandon）。"""
    return _guarded(issue, io, lambda: close_team(issue, io, "abandoned", pr, head_sha, reported, reason=reason), err=err)
