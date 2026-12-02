"""lead 與 coordinator 的回報與上報協定（#145）。

兩層之間只傳連結與摘要，內容全在 issue／PR 留言（#122、#124）。本模組只產生與驗證文字，
不連 GitHub；實際的 label 與留言由呼叫者依 escalation_plan／reply_plan 執行。
"""
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "gates"))
from comment_lint import AI_SIG  # noqa: E402
from pr_gates import PRIVACY  # noqa: E402

STATUSES = ("done", "blocked", "needs-decision")
KINDS = ("needs_decision", "unrecoverable", "cross_issue_conflict")
LABEL = "needs-owner"
_URL = re.compile(r"^https?://\S+$")
_LINE = re.compile(r"^(\S+) #(\d+) (\S+)$")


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


def validate_escalation(e):
    if not isinstance(e, dict):
        return ["上報必須是物件"]
    errs = [f"缺少欄位 {k}" for k in ("kind", "issue", "question", "url") if not e.get(k)]
    if errs:
        return errs
    if e["kind"] not in KINDS:
        return [f"kind 不合法：{e['kind']!r}（只有三種：{', '.join(KINDS)}）"]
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
    return f"{LABEL} #{e['issue']} {e['url']}"


def escalation_plan(e):
    errs = validate_escalation(e)
    if errs:
        raise ValueError("；".join(errs))
    return {"issue": e["issue"], "add_label": LABEL, "notify": format_notify(e)}


def validate_reply(r):
    if not isinstance(r, dict):
        return ["回覆必須是物件"]
    errs = [f"缺少欄位 {k}" for k in ("issue", "decision_id", "chosen", "decided_by", "url") if not r.get(k)]
    if errs:
        return errs
    if r["decided_by"] != "owner":
        errs.append("只有 owner 的決定能解除 needs-owner（#124）")
    return errs + _scan(r)


def reply_plan(r):
    """使用者決定經 coordinator 轉述後：lead 記錄決策留言（#124）並移除 label。"""
    errs = validate_reply(r)
    if errs:
        raise ValueError("；".join(errs))
    return {"issue": r["issue"], "remove_label": LABEL, "comment_marker": f"[decision:{r['decision_id']}]"}
