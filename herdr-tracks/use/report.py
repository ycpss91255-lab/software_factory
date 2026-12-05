"""lead 與 coordinator 的回報與上報協定（#145）。

兩層之間只傳連結與摘要，內容全在 issue／PR 留言（#122、#124）。本模組只產生與驗證文字，
不連 GitHub；實際的 label 與留言由呼叫者依 escalation_plan／reply_plan 執行。
"""
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "gates"))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shared"))  # 共用程式（#287）
from comment_lint import AI_SIG  # noqa: E402
from pr_gates import PRIVACY  # noqa: E402
from uncovered import MAJOR_IDS  # noqa: E402

STATUSES = ("done", "blocked", "needs-decision")
KINDS = ("needs_decision", "unrecoverable", "cross_issue_conflict", "coordinator_decision")
# label 詞彙（#237）。上報原因 → 標籤的唯一對應表；escalation.md 的表須與此一致（測試強制）。
REASON_LABELS = {
    "needs_decision": "needs-decision",        # 需要決定（選項、取捨）
    "cross_issue_conflict": "needs-decision",  # 跨 issue 衝突：需要排定順序或調整範圍
    "seam_change": "needs-info",               # 規格或資訊不足，例如 Test seams 缺漏
    "unrecoverable": "ready-for-human",        # 需要人處理：重大清單、登入、外部權限、人工測試
    "coordinator_decision": "needs-coordinator",  # lead_run 內建停止點（#367）：coordinator 依 contract 決定，不問人
}
HUMAN_LABEL = "ready-for-human"
STOP_REASONS = ("unrecoverable", "coordinator_decision")   # lead_run 停止點（blocker）可用的原因，每個停止點都要指定（#367）
ESCALATION_LABELS = ("needs-decision", "needs-info", "ready-for-human", "needs-coordinator")
TRIAGE_LABEL = "needs-triage"
LEGACY_LABELS = ("needs-owner",)  # 已移除的舊標籤；舊 issue 上殘留時讀取視為 needs-decision（唯一允許出現處）
STATUS_LABELS = (TRIAGE_LABEL, *ESCALATION_LABELS, *LEGACY_LABELS)  # 同一 issue 只留其中一個
_URL = re.compile(r"^https?://\S+$")
_LINE = re.compile(r"^(\S+) #(\d+) (\S+)$")


def canonical_label(name):
    """舊標籤讀取時視為 needs-decision；其餘原樣。"""
    return "needs-decision" if name in LEGACY_LABELS else name


def _major_misrouted(e):
    """重大清單（uncovered.MAJOR）的上報不得交給 coordinator 決定（#367）。"""
    return e.get("rule") in MAJOR_IDS and e.get("kind") == "coordinator_decision"


def label_for(e):
    """上報原因 → 標籤：Test seams 缺漏（decision_kind=seam_change）為 needs-info，其餘依 kind。
    重大清單的規則 id（rule）配 coordinator_decision 一律拒絕（ValueError）：重大清單只能交給人。"""
    if _major_misrouted(e):
        raise ValueError(f"重大清單 {e['rule']} 只能上報給人（{HUMAN_LABEL}），不得標 needs-coordinator")
    reason = "seam_change" if e.get("kind") == "needs_decision" and e.get("decision_kind") == "seam_change" else e.get("kind")
    return REASON_LABELS[reason]


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _strings(v):
    if isinstance(v, str):
        yield v
    elif isinstance(v, dict):
        for x in v.values():
            yield from _strings(x)
    elif isinstance(v, (list, tuple)):
        for x in v:
            yield from _strings(x)


def _scan(obj):
    """個資與 AI 標記掃描（#95、#24）。"""
    errs = []
    for s in _strings(obj):
        for name, rx in PRIVACY.items():
            if rx.search(s):
                errs.append(f"含個資：{name}")
        if any(rx.search(s) for rx in AI_SIG):
            errs.append("含 AI 工具署名或標記（#24）")
    return errs


def validate_report(r):
    if not isinstance(r, dict):
        return ["回報必須是物件"]
    errs = [f"缺少欄位 {k}" for k in ("status", "issue", "handoff_url") if k not in r]
    if errs:
        return errs
    if r["status"] not in STATUSES:
        errs.append(f"status 不合法：{r['status']!r}（可用：{', '.join(STATUSES)}）")
    if not _is_int(r["issue"]):
        errs.append("issue 必須是整數")
    if not isinstance(r["handoff_url"], str) or not _URL.match(r["handoff_url"]):
        errs.append("handoff_url 必須是連結")
    return errs + _scan(r)


def format_report(r):
    errs = validate_report(r)
    if errs:
        raise ValueError("；".join(errs))
    return f"{r['status']} #{r['issue']} {r['handoff_url']}"


def parse_report(line):
    m = _LINE.match((line or "").strip())
    if not m or m.group(1) not in STATUSES:
        return None
    r = {"status": m.group(1), "issue": int(m.group(2)), "handoff_url": m.group(3)}
    return r if not validate_report(r) else None


# session message（#380）：lead 以 Claude Code 的 SendMessage 傳給 coordinator 或其他 issue 的 lead 的固定格式一行。
# 內容一律先記錄在 issue，訊息只帶「類型、issue、留言連結」；done 不送（coordinator 需要時查 forge）。
CROSS_ISSUE = "cross-issue"
MESSAGE_TYPES = (*ESCALATION_LABELS, CROSS_ISSUE)
_COMMENT_URL = re.compile(r"^https?://[^\s#]+/issues/(\d+)#(?:issuecomment-\d+|note_\d+)$")


def comment_issue(url):
    """issue 留言連結（GitHub 的 #issuecomment-<id>、GitLab 的 #note_<id>）→ issue 編號；不是留言連結回 None。"""
    m = _COMMENT_URL.match(url or "") if isinstance(url, str) else None
    return int(m.group(1)) if m else None


def format_session_message(kind, issue, url):
    """固定格式一行 `<類型> #<issue> <留言連結>`（#380）。類型只能是上報標籤或 cross-issue（done、blocked 不送）；
    連結必須是該 issue 的留言連結（不是 issue 本身）。不合法丟 ValueError。"""
    if kind not in MESSAGE_TYPES:
        raise ValueError(f"訊息類型不合法：{kind!r}（可用：{', '.join(MESSAGE_TYPES)}；done 不送）")
    if not _is_int(issue) or issue <= 0:
        raise ValueError(f"issue 必須是正整數：{issue!r}")
    if not url:
        raise ValueError("缺少留言連結：內容要先記錄在 issue，訊息只帶連結")
    n = comment_issue(url)
    if n is None:
        raise ValueError(f"不是 issue 留言連結：{url!r}（需要 …/issues/<n>#issuecomment-<id>）")
    if n != issue:
        raise ValueError(f"留言連結屬於 #{n}，不是 #{issue}")
    return f"{kind} #{issue} {url}"


def parse_session_message(line):
    """coordinator／lead 收到的 session message → (類型, issue, 留言連結)；整行不符固定格式回 None（不視為上報）。"""
    m = _LINE.match(line.strip()) if isinstance(line, str) else None
    if not m:
        return None
    try:
        format_session_message(m.group(1), int(m.group(2)), m.group(3))
    except ValueError:
        return None
    return m.group(1), int(m.group(2)), m.group(3)


def validate_escalation(e):
    if not isinstance(e, dict):
        return ["上報必須是物件"]
    errs = [f"缺少欄位 {k}" for k in ("kind", "issue", "question", "url") if not e.get(k)]
    if errs:
        return errs
    if e["kind"] not in KINDS:
        return [f"kind 不合法：{e['kind']!r}（可用：{', '.join(KINDS)}）"]
    if _major_misrouted(e):
        return [f"重大清單 {e['rule']} 只能上報給人（{HUMAN_LABEL}），不得標 needs-coordinator"]
    if not _is_int(e["issue"]):
        errs.append("issue 必須是整數")
    if not _URL.match(str(e["url"])):
        errs.append("url 必須是連結")
    if e["kind"] == "needs_decision":
        opts = e.get("options")
        if not isinstance(opts, list) or not opts:
            errs.append("needs_decision 必須列出選項")
        else:
            for o in opts:
                if not isinstance(o, dict) or not o.get("name") or not o.get("impact"):
                    errs.append("每個選項都要有 name 與 impact")
                    break
        if not e.get("recommendation"):
            errs.append("needs_decision 必須附 lead 的建議")
    if e["kind"] == "cross_issue_conflict" and not _is_int(e.get("other_issue")):
        errs.append("cross_issue_conflict 必須有 other_issue（整數）")
    return errs + _scan(e)


DEFAULT_QUESTION = "lead 需要 owner 處理，但上報內容沒有寫出問題；請檢視此 issue 的最新狀態與 lead 的回報。"
DEFAULT_IMPACT = "由 owner 決定後續流程"
_DEFAULT_OPTIONS = [
    {"name": "同意 lead 的建議", "impact": "lead 依建議繼續流程"},
    {"name": "不同意，由 owner 另行指示", "impact": "流程維持暫停，等 owner 指示後再繼續"},
]
_SEAM_OPTIONS = [
    {"name": "以留言提供 Test seams 後重跑", "impact": "owner 在 issue 追加留言提供「## Test seams」段落（不編輯內文），lead 重跑同一指令即可接續"},
    {"name": "同意本 issue 不設 Test seams", "impact": "owner 說明理由並記錄決策，lead 以略過 seams 檢查（--no-behavior）的方式繼續"},
]


def _norm_option(o):
    """選項正規化：字串視為只有名稱；缺 impact 補預設；無法辨識回 None。"""
    if isinstance(o, str) and o.strip():
        return {"name": o.strip(), "impact": DEFAULT_IMPACT}
    if isinstance(o, dict) and str(o.get("name") or "").strip():
        return {"name": str(o["name"]).strip(), "impact": str(o.get("impact") or "").strip() or DEFAULT_IMPACT}
    return None


def fill_escalation_defaults(e):
    """補齊上報缺漏的欄位（#186）：缺問題、選項、建議時用預設內容，讓 lead 的上報不因缺欄位而例外。

    只補不改：已完整的欄位原樣保留；回傳新物件，不修改輸入。
    """
    e = dict(e)
    if not str(e.get("question") or "").strip():
        e["question"] = DEFAULT_QUESTION
    if e.get("kind") == "needs_decision":
        raw = e.get("options")
        opts = [x for x in (_norm_option(o) for o in (raw if isinstance(raw, list) else [])) if x]
        if not opts:
            opts = [dict(o) for o in (_SEAM_OPTIONS if e.get("decision_kind") == "seam_change" else _DEFAULT_OPTIONS)]
        e["options"] = opts
        if not str(e.get("recommendation") or "").strip():
            e["recommendation"] = f"建議採用「{opts[0]['name']}」"
    return e


def format_decision_request(e, date):
    """決策請求留言（格式依 #16 的「owner 決定」標題慣例；結尾 JSON 區塊由 handoff.render 另加）。"""
    errs = validate_escalation(e)
    if errs:
        raise ValueError("；".join(errs))
    lines = [f"決策請求（{date}）", "", f"問題：{e['question']}"]
    if e.get("other_issue"):
        lines.append(f"衝突的 issue：#{e['other_issue']}")
    if e.get("options"):
        lines += ["", "選項與影響："]
        lines += [f"- {o['name']}：{o['impact']}" for o in e["options"]]
    if e.get("recommendation"):
        lines += ["", f"建議：{e['recommendation']}"]
    return "\n".join(lines) + "\n"


def format_notify(e):
    """給 coordinator 的訊息：只有 issue 編號與連結。"""
    errs = validate_escalation(e)
    if errs:
        raise ValueError("；".join(errs))
    return f"{label_for(e)} #{e['issue']} {e['url']}"


def escalation_plan(e):
    errs = validate_escalation(e)
    if errs:
        raise ValueError("；".join(errs))
    return {"issue": e["issue"], "add_label": label_for(e), "notify": format_notify(e)}


def validate_reply(r):
    if not isinstance(r, dict):
        return ["回覆必須是物件"]
    errs = [f"缺少欄位 {k}" for k in ("issue", "decision_id", "chosen", "decided_by", "url") if not r.get(k)]
    if errs:
        return errs
    if r["decided_by"] != "owner":
        errs.append("只有 owner 的決定能解除上報標籤（#124）")
    if "label" in r and canonical_label(r["label"]) not in ESCALATION_LABELS:
        errs.append(f"label 不是上報標籤：{r['label']!r}（可用：{', '.join(ESCALATION_LABELS)}）")
    return errs + _scan(r)


def reply_plan(r):
    """使用者決定經 coordinator 轉述後：lead 記錄決策留言（#124）並移除 label。"""
    errs = validate_reply(r)
    if errs:
        raise ValueError("；".join(errs))
    return {"issue": r["issue"], "remove_label": canonical_label(r.get("label") or "needs-decision"), "comment_marker": f"[decision:{r['decision_id']}]"}
