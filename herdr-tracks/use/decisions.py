#!/usr/bin/env python3
"""決策記錄與稽核（#124）：任何影響結果的決定都要記錄到 issue 或 PR；
只在 pane 或對話裡做的決定視為沒發生。定義誰有權做哪一類決定，並稽核交接區塊裡的決定是否都有留言。

用法：decisions.py audit --comments-file <留言 JSON 陣列檔>   完整結束碼 0，否則 1（輸出 JSON）
留言檔由呼叫者以 gh api 取得（每則留言內文一個字串，由舊到新）。
"""
import argparse
import hashlib
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # python -I 不含腳本目錄
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shared"))  # 共用程式（#287）
import handoff  # noqa: E402

KINDS = ("approve", "reject", "return", "skip", "scope_change", "seam_change", "destructive", "merge")
# 決策權限（#124）：owner／admin 全部；supervisor 只能單次批准、拒絕、退回；其餘角色只提出，不決定。
AUTHORITY = {
    "admin": set(KINDS),
    "supervisor": {"approve", "reject", "return"},
    # coordinator（#377）：依 contract 決定（接受偏離、判定 contract 疑義），破壞性操作與合併仍由 owner 決定
    "coordinator": {"approve", "reject", "return", "skip", "scope_change", "seam_change"},
    "builder": set(), "tester": set(), "reviewer": set(), "researcher": set(),
}
_TITLE_WHO = {"admin": "owner"}


def can_decide(role, kind):
    return kind in AUTHORITY.get(role, set())


def check_decision(d):
    """回傳錯誤清單；決定必須是物件（id、kind、by、summary），且決定者有權做該類決定。"""
    if not isinstance(d, dict):
        return ["決定必須是物件（id、kind、by、summary），不能只是一句話"]
    errs = [f"缺少欄位 {k}" for k in ("id", "kind", "by", "summary") if not d.get(k)]
    if errs:
        return errs
    if d["kind"] not in KINDS:
        errs.append(f"kind 不合法：{d['kind']!r}（可用：{', '.join(KINDS)}）")
    if d["by"] not in AUTHORITY:
        errs.append(f"by 不合法：{d['by']!r}（可用：{', '.join(AUTHORITY)}）")
    if not errs and not can_decide(d["by"], d["kind"]):
        errs.append(f"{d['by']} 無權做 {d['kind']} 類決定；只能提出，由有權限的角色決定")
    return errs


def marker(decision_id):
    return f"[decision:{decision_id}]"


_MARKER_RE = re.compile(r"\[decision:([A-Za-z0-9_.-]+)\]")


def trusted_decisions(records, trusted):
    """上報後接續用（#296）：信任作者（lead、admin 帳號）留下、含 [decision:<id>] 標記的決策留言，依時間由舊到新。
    records 是 [{"author", "body"}]；其他作者（含 builder、reviewer）的標記一律不算。回傳 [(位置, id, 內文)]。"""
    out = []
    for i, r in enumerate(records or ()):
        if not isinstance(r, dict) or r.get("author") not in trusted:
            continue
        m = _MARKER_RE.search(str(r.get("body") or ""))
        if m:
            out.append((i, m.group(1), str(r["body"]).strip()))
    return out


def resume_due(records, trusted):
    """是否該接續（#296）：最新的信任決策留言比最新的上報（信任作者的 blocked 交接區塊）還新。
    依決定重新派工後若仍受阻，新的上報留言會排在決定之後，因此不會在每次重跑反覆移除標籤。"""
    found = trusted_decisions(records, trusted)
    if not found:
        return False
    last_esc = -1
    for i, r in enumerate(records or ()):
        if isinstance(r, dict) and r.get("author") in trusted:
            b = handoff.parse(str(r.get("body") or ""))
            if b is not None and not handoff.validate(b) and b["status"] == "blocked":
                last_esc = i
    return found[-1][0] > last_esc


COORDINATOR_PREFIX = "coordinator-"   # coordinator 決定的標記 id 前綴（#377）
OWNER_PREFIX = "owner-"               # owner（使用者）決定的標記 id 前綴（#296、#377）
DECIDERS = {"owner": ("admin", OWNER_PREFIX), "coordinator": ("coordinator", COORDINATOR_PREFIX)}


def decision_id(by, text):
    """owner／coordinator 決定的標記 id：前綴標明實際決定者，後接決定文字的雜湊。
    decide 與 --decision 轉給 lead 的同一段文字、同一個決定者得到同一個標記，lead 不重貼。"""
    if by not in DECIDERS:
        raise ValueError(f"決定者只能是 {'、'.join(DECIDERS)}：{by!r}")
    return DECIDERS[by][1] + hashlib.sha256(str(text).strip().encode("utf-8")).hexdigest()[:10]


def coordinator_id(text):
    return decision_id("coordinator", text)


def decision_comment(by, kind, basis, text, date, reason=""):
    """coordinator.py decide 的決策留言（#377）：標題「<owner|coordinator> 決定（日期）」寫實際決定者，
    必須有依據，kind 須在決定者的權限內（owner 等同 admin）。"""
    text, basis = str(text or "").strip(), str(basis or "").strip()
    if not basis:
        raise ValueError("決定必須寫依據（--basis）")
    did = decision_id(by, text)
    errs = check_decision({"id": did, "kind": kind, "by": DECIDERS[by][0], "summary": text})
    if errs:
        raise ValueError("；".join(errs))
    lines = [f"{by} 決定（{date}）", "", f"決定：{text}", f"類型：{kind}"]
    if reason:
        lines.append(f"理由：{reason}")
    lines.append(f"依據：{basis}")
    if by == "owner":
        lines.append("記錄：coordinator 依使用者在對話中的決定記錄")
    lines += ["", marker(did)]
    return "\n".join(lines) + "\n"


def coordinator_comment(kind, basis, text, date, reason=""):
    return decision_comment("coordinator", kind, basis, text, date, reason)


def forwarded_comment(by, text, date):
    """lead_run.py --decision（#296、#377）：coordinator 轉給 lead 的決定；標題與標記寫實際決定者（預設 coordinator）。"""
    text = str(text or "").strip()
    src = "使用者" if by == "owner" else "coordinator"
    return (f"{by} 決定（{date}）\n\n決定：{text}\n\n"
            f"記錄：lead 依 coordinator 轉述的{src}決定記錄；重跑 lead_run 時會移除上報標籤，並依此決定重新派工。\n\n"
            f"{marker(decision_id(by, text))}\n")


def format_comment(d, date, basis="", reason=""):
    """決策留言：標題依 #16（「owner 決定（日期）」），內容寫決定、理由、依據，並帶可稽核的標記。"""
    errs = check_decision(d)
    if errs:
        raise ValueError("；".join(errs))
    who = _TITLE_WHO.get(d["by"], d["by"])
    lines = [f"{who} 決定（{date}）", "", f"決定：{d['summary']}"]
    if reason:
        lines.append(f"理由：{reason}")
    if basis:
        lines.append(f"依據：{basis}")
    lines += ["", marker(d["id"])]
    return "\n".join(lines) + "\n"


def audit(blocks, comments):
    """稽核交接區塊中的決定：每個決定都要合格、有權限，且有對應的決策留言（含標記）。
    回傳 {missing, unauthorized, invalid, complete}。"""
    text = "\n".join(comments)
    missing, unauthorized, invalid = [], [], []
    for b in blocks:
        if b.get("status") == "blocked" and not b.get("decisions") and not b.get("blockers"):
            invalid.append("blocked 的交接區塊必須列出 blockers 或 decisions")
        for d in b.get("decisions", []):
            errs = check_decision(d)
            if errs:
                if isinstance(d, dict) and d.get("id") and any("無權" in e for e in errs):
                    unauthorized.append(d["id"])
                else:
                    invalid.append("；".join(errs))
                continue
            if marker(d["id"]) not in text:
                missing.append(d["id"])
    return {"missing": missing, "unauthorized": unauthorized, "invalid": invalid,
            "complete": not (missing or unauthorized or invalid)}


def blocks_from(comments):
    out = []
    for c in comments:
        b = handoff.parse(c)
        if b is not None and not handoff.validate(b):
            out.append(b)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("audit")
    a.add_argument("--comments-file", required=True)
    args = ap.parse_args(argv)
    comments = json.load(open(args.comments_file, encoding="utf-8"))
    r = audit(blocks_from(comments), comments)
    print(json.dumps(r, ensure_ascii=False))
    return 0 if r["complete"] else 1


if __name__ == "__main__":
    sys.exit(main())
