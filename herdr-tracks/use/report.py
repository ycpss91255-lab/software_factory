import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "gates"))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shared"))
from comment_lint import AI_SIG  # noqa: E402
from pr_gates import PRIVACY  # noqa: E402
from uncovered import MAJOR_IDS  # noqa: E402

STATUSES = ("done", "blocked", "needs-decision")
KINDS = ("needs_decision", "unrecoverable", "cross_issue_conflict", "coordinator_decision")
REASON_LABELS = {
    "needs_decision": "needs-decision",
    "cross_issue_conflict": "needs-decision",
    "seam_change": "needs-info",
    "unrecoverable": "ready-for-human",
    "coordinator_decision": "needs-coordinator",
}
HUMAN_LABEL = "ready-for-human"
STOP_REASONS = ("unrecoverable", "coordinator_decision")
ESCALATION_LABELS = ("needs-decision", "needs-info", "ready-for-human", "needs-coordinator")
TRIAGE_LABEL = "needs-triage"
LEGACY_LABELS = ("needs-owner",)
STATUS_LABELS = (TRIAGE_LABEL, *ESCALATION_LABELS, *LEGACY_LABELS)
ACTIVATION_LABEL = "等待啟用"
ACTIVATION_CHECK = re.compile(r"部署後由\s*coordinator\s*實測")
_ACTIVATION = re.compile(
    rf"^(?:結論[:：][ \t]*)?PR #\d+ 已合併，{ACTIVATION_LABEL}(?:，受 (#\d+(?:、#\d+)*) 阻擋)?。", re.M)
_ACTIVATION_RESULT = re.compile(
    r"^(?:結論[:：][ \t]*)?(?:部署後由[ \t]*coordinator[ \t]*)?實測結果[:：][ \t]*"
    r"執行[ \t]*`(?!<[^`\n]*>[ \t]*`)[^`\s][^`\n]*`[，,][ \t]*"
    r"輸出[:： \t][ \t]*(?:[0-9]|`(?![ \t]*<[^`\n]*>[ \t]*`)[^`\n]*[0-9A-Za-z][^`\n]*`)", re.M)
_URL = re.compile(r"^https?://\S+$")
_LINE = re.compile(r"^(\S+) #(\d+) (\S+)$")


def canonical_label(name):
    return "needs-decision" if name in LEGACY_LABELS else name


def activation_notice(pr, blockers):
    held = f"，受 {'、'.join(f'#{n}' for n in blockers)} 阻擋" if blockers else ""
    return f"PR #{pr} 已合併，{ACTIVATION_LABEL}{held}。"


def activation_blockers(body):
    m = _ACTIVATION.search(body or "")
    return [int(n) for n in re.findall(r"#(\d+)", m[1] or "")] if m else None


def has_activation_result(body):
    return bool(_ACTIVATION_RESULT.search(body or ""))


def _major_misrouted(e):
    return e.get("rule") in MAJOR_IDS and e.get("kind") == "coordinator_decision"


def label_for(e):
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


CROSS_ISSUE = "cross-issue"
MESSAGE_TYPES = (*ESCALATION_LABELS, CROSS_ISSUE)
_COMMENT_URL = re.compile(r"^https?://[^\s#]+/issues/(\d+)#(?:issuecomment-\d+|note_\d+)$")


def comment_issue(url):
    m = _COMMENT_URL.match(url or "") if isinstance(url, str) else None
    return int(m.group(1)) if m else None


def format_session_message(kind, issue, url):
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
    m = _LINE.match(line.strip()) if isinstance(line, str) else None
    if not m:
        return None
    try:
        format_session_message(m.group(1), int(m.group(2)), m.group(3))
    except ValueError:
        return None
    return m.group(1), int(m.group(2)), m.group(3)


def defect_errors(fields):
    is_defect = fields.get("is_defect")
    defect_issue = fields.get("defect_issue")
    if fields.get("decision_kind") == "side_effect" or "is_defect" in fields:
        if not isinstance(is_defect, bool):
            return ["請以布林值 is_defect 判斷是否為缺陷"]
    if is_defect is True and (not _is_int(defect_issue) or defect_issue <= 0):
        return ["缺陷須附正整數 issue 編號 defect_issue"]
    return []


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
        errs.extend(defect_errors(e))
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
    if isinstance(o, str) and o.strip():
        return {"name": o.strip(), "impact": DEFAULT_IMPACT}
    if isinstance(o, dict) and str(o.get("name") or "").strip():
        return {"name": str(o["name"]).strip(), "impact": str(o.get("impact") or "").strip() or DEFAULT_IMPACT}
    return None


def fill_escalation_defaults(e):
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
    errs = validate_escalation(e)
    if errs:
        raise ValueError("；".join(errs))
    lines = [f"決策請求（{date}）", "", f"問題：{e['question']}"]
    if e["kind"] == "needs_decision" and e.get("is_defect") is True:
        lines.append(f"缺陷追蹤：#{e['defect_issue']}")
    if e.get("other_issue"):
        lines.append(f"衝突的 issue：#{e['other_issue']}")
    if e.get("options"):
        lines += ["", "選項與影響："]
        lines += [f"- {o['name']}：{o['impact']}" for o in e["options"]]
    if e.get("recommendation"):
        lines += ["", f"建議：{e['recommendation']}"]
    return "\n".join(lines) + "\n"


def format_notify(e):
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
    errs = validate_reply(r)
    if errs:
        raise ValueError("；".join(errs))
    return {"issue": r["issue"], "remove_label": canonical_label(r.get("label") or "needs-decision"), "comment_marker": f"[decision:{r['decision_id']}]"}
