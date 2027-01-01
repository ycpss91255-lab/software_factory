import hashlib
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shared"))
import decisions as decision_log  # noqa: E402
import evidence  # noqa: E402
import handoff  # noqa: E402
import herdr_drive  # noqa: E402
import lead_io  # noqa: E402
import report  # noqa: E402
import seams  # noqa: E402
import team_layout  # noqa: E402
import herdr_space  # noqa: E402
import tool_paths  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ESCALATION_KINDS = report.KINDS
LEAD_DECIDES = ("approve", "reject", "return", "merge")
MAX_FAILURES = 3
SHELL_ATTEMPTS = 2
ROLE = "supervisor"

CLEANUP_HOOKS = []


def register_cleanup_hook(name, fn):
    CLEANUP_HOOKS[:] = [h for h in CLEANUP_HOOKS if h[0] != name] + [(name, fn)]
    return fn


NO_RETURN = ("完成資訊只寫到 forge（最終交接留言），不通知 coordinator，coordinator 需要時自己查 forge；"
             "不得以 herdr（agent prompt、pane send-text 等）傳訊給 coordinator 或其他 issue 的 lead（政策擋）。"
             "使用者只與 coordinator 和 lead 互動：下層（builder、tester、reviewer、researcher）需要人介入時，"
             "不請使用者操作下層 pane，以 needs-coordinator 上報（#380）。")


def notify_text(coordinator):
    lead_pattern = (coordinator.removesuffix("-coordinator") + "-i<m>-lead"
                    if coordinator and coordinator.endswith("-coordinator") else "i<m>-claude-lead")
    who = f"coordinator session `{coordinator}`" if coordinator else "coordinator session（名稱見設定檔 [coordinator] name）"
    return (f"lead_run 上報（結束碼 2 或 3）時，stdout 在結果 JSON 之後多一行固定格式 `<標籤> #<n> <留言連結>`："
            f"以 SendMessage 把這一行原樣送給 {who}，不加任何其他內容；done 不送，沒有這一行也不送。"
            f"其他要給 coordinator 或其他 issue lead（{lead_pattern}）的訊息，一律先以 "
            f"python3 -I {tool_paths.ws_tool('use/session_message.py')}（相對於 <ws> 的安裝位置，同 references/lead.md；不寫絕對路徑以免帶出家目錄）記錄在 issue 並組出固定格式一行，再以 SendMessage 原樣送出。")


def lead_name(issue):
    return f"i{issue}-claude-lead"


def tab_label(issue):
    return f"i{issue}"


def prompt(issue, config_path, cmd=None, coordinator=None):
    notify = notify_text(coordinator)
    if cmd:
        return (f"你是 issue #{issue} 的 lead。在這個 pane 執行下列指令，並依結束碼處理：\n{cmd}\n"
                f"結束碼 0 = 完成，4 = 驅動中的 agent 需要處理或仍在工作（讀 stdout 的 reason 與 detail：blocked 且有 approve_cmd 就執行那個"
                f"指令；有 approve_cmds 就逐一執行其中全部指令（每位停在核准畫面的角色各一個，已含 approve_cmd）（approvals.py，依政策判定後才回應核准提示並留稽核紀錄；結束碼 0 已批准、2 已拒絕、3 上報、4 沒有提示），"
                f"不要自己手動送按鍵；blocked 但沒有 approve_cmd（下層畫面暫時無法辨識）就稍候再以相同指令重跑，同一畫面持續太久 lead_run 會自己上報；approvals 結束碼 3 就依 references/lead.md 上報：重大清單標 ready-for-human 交給人，信任等下層需要人介入的提示標 needs-coordinator，不請使用者操作下層 pane；running 就直接重跑），"
                f"處理後以相同指令重跑即可接續，不會重複交派；"
                f"2 且 reason 為 start_failed 時由 lead 依 detail 重跑或換家，不送訊息。其餘 2 或 3 = 已完成上報，送出 session message 後結束；1 = 參數或設定錯誤，回報給使用者；"
                f"6 = use 預檢未過（init 未完成，沒有啟動任何 agent）：把 stdout 的缺項與修正指令回報給使用者，由使用者執行 init，結束；"
                f"8 = herdr 名稱衝突或查詢失敗，停止派工並回報衝突資訊。"
                f"7 = 沙箱預檢擋下（沒有啟動任何 agent）：把 stdout JSON 的 report 欄位（blocked #<n> <issue 連結>）以 session message 原樣送給 coordinator，結束。"
                f"不要自己審查內容或繞過這個指令。"
                f"{notify}{NO_RETURN}")
    return (f"你是 issue #{issue} 的 lead。依 tdd-workflow skill 的 references/lead.md，用設定檔 {config_path} "
            f"全權負責這個 issue 到完成：驅動 builder／tester、請 reviewer 審、依閘門判斷通過或退回、經 lead_run 合併（--merge；不自己下 gh pr merge，政策會擋）、清理。"
            f"只有需要使用者決定、無法恢復的阻礙、跨 issue 衝突才上報（issue 依原因加 needs-decision／needs-info／ready-for-human／needs-coordinator 並留決策請求）；"
            f"完成時留最終交接留言。留言請遵循 references/writing.md。{notify}{NO_RETURN}")


def require_ws_cwd(cwd):
    norm = str(cwd or "").rstrip("/\\")
    name = norm.replace("\\", "/").rsplit("/", 1)[-1]
    if len(name) <= 3 or not name.endswith("_ws"):
        raise ValueError(f"lead 必須在 <name>_ws 啟動（harness 在 ws 層，#620），收到的工作目錄是 {cwd!r}")
    return norm


def _soft(herdr):
    def call(*args):
        try:
            return herdr(*args)
        except RuntimeError as e:
            return {"error": str(e)}
    return call


def launch(issue, config_path, workspace, cwd, gh_user, herdr=None, model=None, effort=None, sleep=None, cmd=None, box=None,
           coordinator=None, test_host=None):
    import roles
    coordinator = roles.require_coordinator(coordinator)
    cwd = require_ws_cwd(cwd)
    herdr = herdr or herdr_drive.herdr
    code = herdr_space.code_for(cwd)
    name = herdr_space.agent_name(code, issue, "lead") if code else lead_name(issue)
    def run(argv):
        try:
            return 0, json.dumps(herdr(*argv))
        except RuntimeError as e:
            return 1, str(e)
    team_box = box or herdr_drive.default_box(cwd)
    for attempt in range(1, SHELL_ATTEMPTS + 1):
        got = team_layout.ensure_slot(tab_label(issue), "lead", team_box, workspace=workspace, cwd=cwd, run=run)
        pane, created = got["pane_id"], bool(got.get("created"))
        if code and box and os.environ.get("HERDR_PANE_ID"):
            table, _ = team_layout.load_table(box, issue)
            table["coordinator_pane"] = os.environ["HERDR_PANE_ID"]
            team_layout.save_table(box, issue, table)
        try:
            herdr_drive.wait_shell_ready(_soft(herdr), pane,
                                         lambda m: herdr_drive.pane_init_cmd(gh_user, cwd, issue=issue, marker=m),
                                         close=created, box=team_box)
            break
        except herdr_drive.PaneBusy:
            raise
        except herdr_drive.ShellNotReady:
            if not created or attempt == SHELL_ATTEMPTS:
                raise
    if cmd:
        herdr("pane", "run", pane, cmd)
        return name
    herdr_drive.start_with_retry(lambda: herdr("agent", "start", name, "--kind", "claude", "--pane", pane, "--timeout", "120000",
                                               "--", *herdr_drive.start_args("claude", name, model, effort)),
                                 new_pane=created, sleep=sleep,
                                 settle=lambda: herdr_drive.settle_shell(_soft(herdr), pane, close=created, box=team_box),
                                 inspect_pane=lambda: herdr_drive.process_info(_soft(herdr), pane))
    brief = prompt(issue, config_path, cmd, coordinator)
    if test_host:
        brief = f"測試用主機代稱：{test_host}。\n{brief}"
    sent = herdr_drive.prompt_agent(lambda argv: herdr(*argv),
                                    lambda: herdr_drive.read_text(herdr("agent", "read", name, "--source", "visible")),
                                    name, brief)
    if "waiting" in sent:
        raise RuntimeError(f"herdr agent prompt {name} 未送出：agent_blocked（{sent['waiting']}，#356）")
    return name


def load_seams(issue, io):
    return seams.parse_seams(io.issue_body(issue))


def root_cause_report(feedback):
    return ("## Root cause\n"
            "請先依最小範例重新核對根因，確認後再修正。\n"
            f"本輪回報的原因與依據：{feedback}")


class HumanApproval(str):
    pass


def judge(result, failures, max_failures=MAX_FAILURES):
    if result.get("blocker"):
        kind = result.get("reason") or "unrecoverable"
        if kind == "start_failed":
            return {"action": "start_failed", "detail": result["blocker"]}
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
                **{key: d[key] for key in ("is_defect", "defect_issue") if key in d},
                "options": d.get("options"), "recommendation": d.get("recommendation")}}
        decisions.append(d)
    if result.get("gates_ok") and result.get("review") == "pass":
        act = {"action": "merge", "decisions": decisions, "pre_existing": list(result.get("pre_existing") or [])}
        if result.get("binding"):
            act["binding"] = result["binding"]
        return act
    if failures >= max_failures:
        return {"action": "escalate", "cap_feedback": result.get("feedback", ""), "escalation": {
            "kind": "coordinator_decision",
            "question": f"閘門或審查連續 {failures} 次未通過，超過上限 {max_failures}。\n\n"
                        + root_cause_report(result.get("feedback", ""))}}
    return {"action": "return", "feedback": result.get("feedback", ""), "decisions": decisions}


def _block(issue, status, pr, sha, decisions, blockers, nxt, task_hash=""):
    return {"phase": "report", "role": ROLE, "issue": issue, "pr": pr, "head_sha": sha or "",
            "status": status, "decisions": decisions, "blockers": blockers, "next": nxt, "task_hash": task_hash}


def escalation_hash(kind, question):
    return "esc-" + hashlib.sha256(f"{kind}|{question}".encode("utf-8")).hexdigest()[:12]


def _already(io, name, default, *args):
    try:
        return bool(_hook(io, name, default, *args))
    except Exception:  # noqa: BLE001
        return default


def _audit_text(io, issue):
    fn = getattr(io, "audit_section", None)
    if not fn:
        return ""
    try:
        sec = fn(issue)
    except Exception:  # noqa: BLE001
        return ""
    return ("\n\n" + sec.strip()) if sec and sec.strip() else ""


def _hook(io, name, default, *args):
    fn = getattr(io, name, None)
    return fn(*args) if fn else default


def merge_base_feedback(err, command=None):
    base = getattr(err, "base", "") or "<base>"
    cmd = command or f"python3 -I {tool_paths.tool('use/merge_base.py')} --worktree <worktree>"
    return (f"合併前檢查：{err}\n"
            f"1. 在 PR 分支執行 git fetch origin 後，以固定入口合併 origin/{base}：{cmd}\n"
            f"   它做的是 git merge --no-edit origin/{base} 的同等合併並以 merge commit 提交（不 rebase、不 force push、不改寫已推送的歷史）；"
            "不直接 git commit，commit_tdd 也不建立 Merge commit。\n"
            "2. 結束碼 3 時先看 status。若為 red_conflict，保留 merge，不改任何檔案，回報 red_conflict 並將 files 填入 blockers。"
            "寫測試的 tester 交接後，重跑固定入口。若為 conflicts，用 CLI 內建的編輯功能解開其餘衝突，git add 後再執行同一指令。\n"
            "3. 合併後跑完測試與 commit_lint，原有測試不得刪除或弱化；push 到同一個 PR 分支，head 改變後依規則重新驗收與審查。\n"
            "4. 固定入口拒絕時（例如無衝突刪改紅燈測試檔）以 git merge --abort 還原，回報 blocked_real，blockers 列出拒絕理由與檔案，由 lead 上報。")


def run_issue(issue, io, max_failures=MAX_FAILURES):
    try:
        return _run_issue(issue, io, max_failures)
    finally:
        _hook(io, "release_final", None)


def _run_issue(issue, io, max_failures):
    rs = _hook(io, "resume_state", {"stage": "start"}, issue) or {"stage": "start"}
    if rs["stage"] == "blocked":
        return _escalate(issue, io, {"kind": "unrecoverable", "question": rs.get("reason") or "PR 狀態無法續跑"})
    if rs["stage"] == "wrapup":
        try:
            _hook(io, "_ensure_issue_closed", None, issue, rs.get("pr"))
        except lead_io.GhError as exc:
            if lead_io.transient(exc):
                raise
            res = _escalate(issue, io, {"kind": "unrecoverable", "question": f"收尾前確認 issue 關閉失敗，未回報完成：{exc}"})
            return dict(res, detail=str(exc))
        return close_team(issue, io, "merged", rs.get("pr"), rs.get("head_sha"), bool(rs.get("reported")), resumed=True)
    if rs["stage"] == "closed":
        return close_team(issue, io, "closed", rs.get("pr"), rs.get("head_sha"), bool(rs.get("reported")))
    failures = None
    syncs = 0
    recorded = False
    stale_head = None
    while True:
        try:
            res = io.verify(issue)
        except lead_io.MergeConflictError as exc:
            _hook(io, "release_final", None)
            feedback = merge_base_feedback(exc, _hook(io, "merge_base_command", None, issue))
            syncs = _hook(io, "sync_failures", syncs, issue)
            if syncs >= max_failures and not _hook(io, "local_fix", False, feedback, True):
                _hook(io, "record_cap", None, feedback, True)
                question = (f"目標分支沒有前進，builder 連續 {syncs} 次同步後仍衝突或落後，"
                            f"達上限 {max_failures}。\n{feedback}")
                return _escalate(issue, io, {"kind": "coordinator_decision", "question": question}, cause="sync_cap")
            getattr(io, "sync_base", io.fix)(issue, feedback)
            syncs += 1
            continue
        except lead_io.GhError as exc:
            if lead_io.transient(exc):
                raise
            return _escalate(issue, io, {"kind": "unrecoverable", "question": f"驗收失敗：{exc}"})
        if failures is None:
            failures = int(_hook(io, "fix_rounds", 0, issue) or 0)
        act = judge(res, failures, max_failures)
        if act["action"] != "merge":
            _hook(io, "release_final", None)
        if act["action"] == "start_failed":
            return {"status": "blocked", "reason": "start_failed", "detail": act["detail"]}
        if "cap_feedback" in act:
            if _hook(io, "local_fix", False, act["cap_feedback"]):
                act = judge(res, 0, 1)
            else:
                _hook(io, "record_cap", None, act["cap_feedback"])
        if act["action"] == "return":
            before = _hook(io, "fix_rounds", None, issue)
            io.fix(issue, act["feedback"])
            after = _hook(io, "fix_rounds", None, issue)
            failures += max(0, int(after) - int(before)) if before is not None and after is not None else 1
            continue
        if act["action"] != "merge":
            break
        why = _hook(io, "merge_guard", None, issue, act.get("binding"))
        if why and _hook(io, "redo_merge_handoff", False, issue, why, act.get("binding")):
            continue
        if why:
            kind = "unrecoverable" if isinstance(why, HumanApproval) else "coordinator_decision"
            act = {"action": "escalate", "escalation": {"kind": kind, "question": f"合併閘門拒絕：{why}"}}
            break
        try:
            if stale_head and (act.get("binding") or {}).get("head_sha") == stale_head:
                raise lead_io.StaleVerificationError("同步目標分支後仍是原本落後的 head，須重新驗收新提交")
            if not recorded:
                for d in act["decisions"]:
                    io.record_decision(issue, d)
                recorded = True
            m = io.merge(issue, act["binding"]) if act.get("binding") else io.merge(issue)
        except lead_io.StaleVerificationError as e:
            _hook(io, "release_final", None)
            failures += 1
            if failures >= max_failures:
                act = {"action": "escalate", "escalation": {"kind": "coordinator_decision", "question":
                       f"驗收後 PR 連續 {failures} 次變動，超過上限 {max_failures}，未合併：{e}"}}
                break
            continue
        except lead_io.MergeConflictError as e:
            _hook(io, "release_final", None)
            if isinstance(e, lead_io.StaleBaseError):
                stale_head = act["binding"]["head_sha"]
            feedback = merge_base_feedback(e, _hook(io, "merge_base_command", None, issue))
            syncs = _hook(io, "sync_failures", syncs, issue)
            if syncs >= max_failures and not _hook(io, "local_fix", False, feedback, True):
                _hook(io, "record_cap", None, feedback, True)
                question = (f"PR 與 base 衝突或落後，目標分支沒有前進，builder 連續 {syncs} 次同步後仍未通過，"
                            f"達上限 {max_failures}，未合併：{e}")
                return _escalate(issue, io, {"kind": "coordinator_decision", "question": question}, cause="sync_cap")
            getattr(io, "sync_base", io.fix)(issue, feedback)
            syncs += 1
            continue
        except lead_io.ChecksPendingError as e:
            act = {"action": "escalate", "escalation": {"kind": "coordinator_decision", "question": f"必要 CI 未跑完，未合併：{e}"}}
            break
        except lead_io.ClosedUnmergedError as e:
            return close_team(issue, io, "closed", e.pr, "", False)
        except lead_io.GhError as e:
            if lead_io.transient(e):
                raise
            act = {"action": "escalate", "escalation": {"kind": "unrecoverable", "question": f"合併失敗：{e}"}}
            break
        _hook(io, "record_merged", None, m.get("pr"))
        _hook(io, "release_final", None)
        return close_team(issue, io, "merged", m.get("pr"), m.get("head_sha"), False,
                          merge_sha=m.get("merge_sha"),
                          decisions=[d.get("summary", "") for d in act["decisions"]],
                          pre_existing=act.get("pre_existing", ()))
    review_items = res.get("review_items")
    cause = "review_cap" if "cap_feedback" in act and review_items else "other"
    return _escalate(issue, io, act["escalation"], review_items=review_items, cause=cause)


TEAM_SCOPE = "issue team（非 lead 的 agent 與 pane、worktree、信任記錄、位置表）"


def _needs_followup(item):
    description = item.split(": ", 1)[-1].rsplit("（base ", 1)[0]
    return not re.search(r"後續\s*issue\s*[:：]?\s*(?:#|https://[^\s]+/issues/)[1-9]\d*(?![A-Za-z0-9_])", description, re.I)


def close_team(issue, io, outcome, pr, head_sha, reported, reason="", decisions=(), pre_existing=(), resumed=False,
               merge_sha=None):
    comments = lead_io.recorded_comments(io, issue, bodies=True) if hasattr(io, "issue_comments") else []
    audit = decision_log.audit(decision_log.blocks_from(comments), comments)
    if not audit["complete"]:
        reasons = [f"{label}：{'、'.join(map(str, audit[key]))}" for key, label in (
            ("missing", "缺少有效決策留言"), ("unauthorized", "無權決定"), ("invalid", "格式錯誤")) if audit[key]]
        return _escalate(issue, io, {"kind": "unrecoverable", "question": "決策稽核失敗，停止收尾。" + "；".join(reasons)})
    _hook(io, "begin_close", None, outcome, pr)
    stop = outcome != "merged"
    incomplete = []
    steps = [("close_agents", lambda: _hook(io, "close_agents", None, issue))]
    steps += [(f"hook:{name}", (lambda f=fn: f(issue, io))) for name, fn in CLEANUP_HOOKS]
    def cleanup():
        for attempt in range(3):
            try:
                return io.cleanup(issue)
            except lead_io.GhError as exc:
                if "PR 狀態為 UNKNOWN" not in str(exc) or attempt == 2:
                    raise
                time.sleep(1 + attempt)

    steps.append(("cleanup", cleanup))
    details = []
    for name, fn in steps:
        try:
            fn()
        except Exception as e:  # noqa: BLE001
            detail = type(e).__name__
            if isinstance(e, lead_io.GhError):
                detail = str(e) if name == "cleanup" else str(e)[:200]
            if not stop:
                incomplete.append(name)
                if name != "close_agents":
                    details.append(f"{name}：{detail}")
                continue
            return _escalate(issue, io, {"kind": "unrecoverable", "question":
                f"整組關閉在「{name}」失敗，已停在該步，未回報完成：{detail}；排除後重跑同一個指令，會從頭冪等重試"})
    if details:
        return _escalate(issue, io, {"kind": "unrecoverable", "question":
            f"PR #{pr} 已合併，但收尾未完成（{'；'.join(details)}），未回報完成；排除後重跑同一個指令，只補做收尾，不會再合併"})
    if resumed and not incomplete:
        _hook(io, "clear_escalation", None, "ready-for-human")
    url = None
    if not reported:
        if outcome == "merged":
            prose = f"issue #{issue} 已通過閘門與審查並以 merge commit 合併（PR #{pr}）。"
            if merge_sha:
                prose += f"目標分支的合併提交為 {merge_sha}。"
        elif outcome == "closed":
            prose = f"issue #{issue} 的 PR #{pr} 已關閉未合併，lead 依規則整組關閉 {TEAM_SCOPE}，不再保留。"
        else:
            prose = (f"issue #{issue} 已放棄（原因：{reason}）；" + (f"對應的 PR #{pr} 已關閉未合併" if pr else "尚無 PR") +
                     f"，lead 已整組關閉 {TEAM_SCOPE}。")
        prose += "清理完成。" if "cleanup" not in incomplete else "清理未完成。"
        prose += _audit_text(io, issue)
        if getattr(io, "usage_section", None):
            try:
                prose += "\n\n" + io.usage_section(issue)
            except Exception:  # noqa: BLE001
                prose += "\n\n警告：無法統計本機模型用量。"
        if incomplete:
            prose += ("\n\n未完成項：" + "、".join(incomplete) +
                      "。已記錄，需要人工補做；重跑同一個指令只會補做收尾，不會再合併。")
        nxt = "無" if not incomplete else "補做未完成項：" + "、".join(incomplete)
        missing = sum(_needs_followup(item) for item in pre_existing)
        if missing:
            nxt = ("" if nxt == "無" else nxt + "；") + f"為 {missing} 項既有問題開後續 issue"
        source = _step("issue_url", lambda: io.issue_url(issue), incomplete) or ""
        prose = f"結論：{prose}\n\n依據：{source}"
        block = _block(issue, "ok", pr, head_sha, [f"{item}（{source}）" for item in decisions], [], nxt)
        summary = {"merged": "已合併", "closed": "已關閉未合併", "abandoned": "已放棄"}[outcome]
        url = _step("comment", lambda: post_handoff(io, issue, prose, block, source, summary, pre_existing), incomplete)
    if not url:
        url = _step("issue_url", lambda: io.issue_url(issue), incomplete) or ""
    line = report.format_report({"status": "done", "issue": issue, "handoff_url": url})
    res = {"status": "done", "report": line}
    if incomplete:
        res["incomplete"] = incomplete
    return res


def post_handoff(io, issue, prose, block, source, summary, pre_existing=()):
    original = {"prose": prose, "block": block, "pre_existing": list(pre_existing)}
    notice = f"此項未通過格式檢查，詳情見 lead 本機紀錄（{source}）"
    errors = []

    def checked(item, field):
        problems = lead_io.item_errors(item, field, source)
        if problems:
            errors.extend(problems)
            return notice
        return item

    block = dict(block)
    for field in ("decisions", "blockers"):
        block[field] = [checked(item, field) for item in block[field]]
    if pre_existing:
        prose += "\n\n## 既有問題（base 已重現，不擋本 PR）\n"
        prose += "\n".join("- " + ("缺後續 issue：" if _needs_followup(item) else "已追蹤：")
                           + checked(item, "既有問題") for item in pre_existing)
    if errors:
        _keep_original(issue, io, original, "；".join(errors))

    def minimal(error):
        if not errors:
            _keep_original(issue, io, original, error)
        return handoff.render(f"結論：issue #{issue} {summary}。\n\n依據：{source}", block)

    return lead_io.send_generated(io, issue, handoff.render(prose, block), "handoff", recover=minimal)


def _step(name, fn, incomplete):
    try:
        return fn()
    except Exception as e:  # noqa: BLE001
        incomplete.append(name)
        print(f"警告：{name} 未完成：{type(e).__name__}: {herdr_drive.redact(str(e))[:300]}", file=sys.stderr)
        return None


def _redacted(v, fn=herdr_drive.redact):
    if isinstance(v, str):
        return fn(v)
    if isinstance(v, dict):
        return {k: _redacted(x, fn) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_redacted(x, fn) for x in v]
    return v


def _keep_original(issue, io, original, error):
    raw = _redacted(original, herdr_drive.redact_secrets)
    print(f"#{issue} 上報原文（未上 forge）：{json.dumps(raw, ensure_ascii=False)}；檢查結果：{error}", file=sys.stderr)
    box = getattr(io, "box", None)
    if not box:
        return
    try:
        os.makedirs(box, exist_ok=True)
        with open(os.path.join(box, f"escalation-{issue}.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps({"time": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "issue": issue, "error": error,
                                "escalation": raw}, ensure_ascii=False) + "\n")
        return f"{os.path.basename(os.path.normpath(box))}/escalation-{issue}.jsonl"
    except OSError as oe:
        print(f"警告：#{issue} 上報原文未寫入本機紀錄：{type(oe).__name__}", file=sys.stderr)


def _review_blockers(items, escalation):
    url = escalation["url"]

    def problems(text):
        return (lead_io.item_errors(f"{text}（{url}）", "blockers", url)
                + report.validate_escalation(dict(escalation, question=text)))

    def public_line(value):
        line = " ".join(herdr_drive.redact(value).splitlines())
        for name, pattern in report.PRIVACY.items():
            line = pattern.sub(f"〈已遮蔽{name}〉", line)
        return line

    blockers = []
    for source, text in _redacted(items, public_line):
        if evidence.GUESS.search(text):
            text = "（轉述，未驗證）" + text
        item = f"{text}（{url}）"
        errors = problems(text)
        if errors:
            location = evidence.FILE_LINE.search(text)
            if location and location[0] not in source and not problems(location[0]):
                source += " " + location[0]
            if problems(source):
                source = "審查來源已遮蔽"
            item = f"{source} 未通過格式檢查：{'；'.join(dict.fromkeys(errors))}（{url}）"
        blockers.append(item)
    return blockers


class WorkerReport(str):
    def __new__(cls, text, narrative, count=1):
        value = super().__new__(cls, text)
        value.narrative = narrative
        value.record_count = count
        return value


def _escalate(issue, io, escalation, *, url=None, review_items=None, cause="other"):
    incomplete = []
    url = url or _step("issue_url", lambda: io.issue_url(issue), incomplete) or ""
    original = report.fill_escalation_defaults({**escalation, "issue": issue, "url": url})
    e = _redacted(original)
    blockers = []
    if review_items:
        _keep_original(issue, io, dict(original, review_items=review_items), "逐項檢查審查發現")
        blockers = _review_blockers(review_items, e)
        e["question"] = e["question"].partition("\n\n")[0] + "\n\n" + root_cause_report(
            "\n" + "\n".join("- " + item for item in blockers))
    status = "needs-decision" if e["kind"] == "needs_decision" else "blocked"
    date = time.strftime("%Y-%m-%d")
    data = original["question"] if isinstance(original["question"], WorkerReport) else None
    inline = located = False
    try:
        prose = report.format_decision_request(e, date)
        question = e["question"]
        if data:
            narrative = herdr_drive.redact(data.narrative)
            errors = lead_io.item_errors(f"{narrative}（{url}）", "blockers", url)
            errors.extend(lead_io.body_lint._privacy(prose))
            if errors:
                raise ValueError("；".join(errors))
            inline = True
    except ValueError as ve:
        question = "上報內容未通過格式或隱私檢查，已改用泛用訊息；詳情見 lead 的終端輸出"
        path = _keep_original(issue, io, original, str(ve))
        if data and data.record_count and path:
            question = f"未列出 {data.record_count} 筆重大指令紀錄，完整紀錄保存於 `{path}`。"
            located = True
        prose = f"決策請求（{date}）\n\n問題：{question}（{ve}）\n"
    thash = escalation_hash(e["kind"], f"worker|{e['question']}|{question}" if data else question)
    nxt = ("等待 owner 決定" if status == "needs-decision" else
           "等待 coordinator 依 contract 決定" if e["kind"] == "coordinator_decision" else "等待排除阻礙")
    if getattr(io, "lead_first", False) and question == e["question"]:
        options = e.get("options") or [
            {"name": "保留現場", "impact": "由 coordinator 確認阻擋原因與權限"},
            {"name": "退回原隊伍", "impact": "附上決定後由 lead 接續"},
        ]
        recommendation = e.get("recommendation") or "先保留現場，確認權限與驗收標準後再續派。"
        choices = "\n".join(f"- {option['name']}：{option['impact']}" for option in options)
        prose = f"結論：{question}（{url}）\n\n選項\n{choices}\n\n建議：{recommendation}"
    else:
        prose = f"結論：{nxt}（{url}）\n\n{prose}"
    block = _block(issue, "blocked", None, "", [], blockers or [f"{question}（{url}）"], nxt, thash)
    block["cause"] = cause

    def send():
        if not data:
            return post_handoff(io, issue, prose, block, url, nxt)
        body = handoff.render(prose, block)
        if not inline:
            return lead_io.send_generated(io, issue, body, "handoff")
        checked = handoff.render(prose.replace(question, narrative, 1),
                                 dict(block, blockers=[f"{narrative}（{url}）"]))
        return lead_io.send_generated(io, issue, body, "handoff", narrative=checked)

    if not _already(io, "has_comment", False, issue, thash):
        curl = _step("comment", send, incomplete)
    else:
        curl = _step("comment_url", lambda: _hook(io, "escalation_comment_url", "", issue, thash), [])
    try:
        label = report.label_for(e)
    except ValueError:
        label = report.HUMAN_LABEL
    held = any(_already(io, "has_label", False, issue, n) for n in (label, *(report.LEGACY_LABELS if label == "needs-decision" else ())))
    if not held:
        _step("label", lambda: io.add_label(issue, label), incomplete)
    try:
        line = report.format_notify(e)
    except ValueError:
        line = f"{label} #{issue} {url}".strip()
    res = {"status": status, "report": line}
    lead_io.invalidate_issue_if_cached(io, issue)
    confirmed = "label" not in incomplete and _already(io, "has_label", False, issue, label)
    msg = session_message(label, issue, curl) if confirmed else None
    if msg:
        res["session_message"] = msg
        if data and data.record_count and (located or inline):
            res["batch_delivered"] = True
    if incomplete:
        res["incomplete"] = incomplete
    return res


def session_message(label, issue, comment_url):
    if not comment_url:
        print(f"警告：#{issue} 沒有上報留言連結，不輸出 session message（#380）", file=sys.stderr)
        return None
    try:
        return report.format_session_message(label, issue, str(comment_url).strip())
    except ValueError as e:
        print(f"警告：#{issue} 的 session message 不合格式，不輸出：{e}", file=sys.stderr)
        return None


def _guarded(issue, io, fn, passthrough=(), err=None):
    err = err or sys.stderr
    try:
        return fn()
    except passthrough:
        raise
    except Exception as exc:  # noqa: BLE001
        if isinstance(exc, lead_io.GhError) and lead_io.transient(exc):
            return {"status": "waiting", "reason": "running", "detail": f"等待 GitHub 恢復：{exc}"}
        print(f"lead 未預期的例外：{type(exc).__name__}: {exc}", file=err)
        res = _escalate(issue, io, {
            "kind": "coordinator_decision",
            "question": f"lead 流程發生未預期的例外（{type(exc).__name__}），流程已中止並記為 blocked；詳細訊息見 lead 的終端輸出。"})
        res.update({"status": "blocked", "reason": "unexpected_exception", "error": type(exc).__name__})
        return res


def run_issue_safe(issue, io, max_failures=MAX_FAILURES, passthrough=(), err=None):
    return _guarded(issue, io, lambda: run_issue(issue, io, max_failures), passthrough, err)


def abandon_issue(issue, io, reason, pr, head_sha, reported, err=None):
    return _guarded(issue, io, lambda: close_team(issue, io, "abandoned", pr, head_sha, reported, reason=reason), err=err)
