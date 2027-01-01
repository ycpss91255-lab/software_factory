#!/usr/bin/env python3
import argparse
import hashlib
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shared"))
import evidence  # noqa: E402
import handoff  # noqa: E402
import target  # noqa: E402
import tool_paths  # noqa: E402

KINDS = ("approve", "reject", "return", "skip", "scope_change", "seam_change", "destructive", "merge")
AUTHORITY = {
    "admin": set(KINDS),
    "supervisor": {"approve", "reject", "return"},
    "coordinator": {"approve", "reject", "return"},
    "builder": set(), "tester": set(), "reviewer": set(), "researcher": set(),
}
_TITLE_WHO = {"admin": "owner"}


def can_decide(role, kind):
    return kind in AUTHORITY.get(role, set())


def check_decision(d):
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
    out = []
    for i, r in enumerate(records or ()):
        if not isinstance(r, dict) or r.get("author") not in trusted:
            continue
        m = _MARKER_RE.search(str(r.get("body") or ""))
        if m:
            out.append((i, m.group(1), str(r["body"]).strip()))
    return out


def resume_due(records, trusted):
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


COORDINATOR_PREFIX = "coordinator-"
OWNER_PREFIX = "owner-"
DECIDERS = {"owner": ("admin", OWNER_PREFIX), "coordinator": ("coordinator", COORDINATOR_PREFIX)}


def decision_id(by, text):
    if by not in DECIDERS:
        raise ValueError(f"決定者只能是 {'、'.join(DECIDERS)}：{by!r}")
    return DECIDERS[by][1] + hashlib.sha256(str(text).strip().encode("utf-8")).hexdigest()[:10]


def coordinator_id(text):
    return decision_id("coordinator", text)


def _heading(by, date, text, basis):
    errors = evidence.check_decision(text, basis)
    if errors:
        raise ValueError("；".join(errors))
    return f"結論：{text.splitlines()[0]}\n\n{by} 決定（{date}）"


def decision_comment(by, kind, basis, text, date, reason="", acceptance="", waiver=""):
    text, basis = str(text or "").strip(), str(basis or "").strip()
    if not basis:
        raise ValueError("決定必須寫依據（--basis）")
    did = decision_id(by, text)
    errs = check_decision({"id": did, "kind": kind, "by": DECIDERS[by][0], "summary": text})
    if errs:
        raise ValueError("；".join(errs))
    lines = [_heading(by, date, text, basis), "", f"決定：{text}", f"類型：{kind}"]
    if reason:
        lines.append(f"理由：{reason}")
    lines.append(f"依據：{basis}")
    lines.append(f"驗收條件：{acceptance.strip() or '不變'}")
    if by == "owner":
        lines.append("記錄：coordinator 依使用者在對話中的決定記錄")
    if waiver:
        lines.append(waiver)
    lines += ["", marker(did)]
    return "\n".join(lines) + "\n"


_WAIVER_LINE = re.compile(r"\n豁免檢查項：([a-z_]+(?:、[a-z_]+)*)（PR #([1-9]\d*) @ ([0-9a-f]{40})）\n\n\[decision:")


def waiver_line(checks, pr):
    if not pr or pr.get("state") != "OPEN" or not pr.get("headRefOid"):
        raise ValueError("豁免檢查項須有開啟中的 PR 與 head")
    return f"豁免檢查項：{'、'.join(dict.fromkeys(checks))}（{return_target(pr)}）"


def waivers(found):
    out = []
    for _, did, body in found:
        by = next((role for role, prefix in DECIDERS.values() if did.startswith(prefix)), None)
        body = body.replace("\r\n", "\n")
        hit = _WAIVER_LINE.search(body)
        summary = re.search(r"(?m)^決定：[ \t]*(\S.*)$", body)
        kinds = re.findall(r"(?m)^類型：(.+)$", body)
        if not by or not hit or not summary or kinds != ["approve"]:
            continue
        record = {"id": did, "kind": "approve", "by": by, "summary": summary[1],
                  "pr": int(hit[2]), "head": hit[3], "checks": hit[1].split("、")}
        if _matches_comment(record, body):
            out.append(record)
    return out


def return_target(pr):
    if not pr or pr.get("state") != "OPEN":
        return "尚無開啟的 PR"
    if not pr.get("headRefOid"):
        raise ValueError("記錄退回決定時無法確認 PR head")
    return f"PR #{pr['number']} @ {pr['headRefOid']}"


def coordinator_comment(kind, basis, text, date, reason=""):
    return decision_comment("coordinator", kind, basis, text, date, reason)


def forwarded_comment(by, text, date, source=""):
    text = str(text or "").strip()
    if not text or not re.fullmatch(r"https://[\w.-]+/\S+", source or ""):
        raise ValueError("轉述決定須附內容與來源連結")
    src = "使用者" if by == "owner" else "coordinator"
    return (f"{_heading(by, date, text, source)}\n\n決定：{text}\n依據：{source}\n\n"
            f"記錄：lead 依 coordinator 轉述的{src}決定記錄；重跑 lead_run 時會移除上報標籤，並依此決定重新派工。\n\n"
            f"{marker(decision_id(by, text))}\n")


def format_comment(d, date, basis="", reason=""):
    errs = check_decision(d)
    if errs:
        raise ValueError("；".join(errs))
    who = _TITLE_WHO.get(d["by"], d["by"])
    lines = [_heading(who, date, d["summary"], basis or ""), "", f"決定：{d['summary']}"]
    if reason:
        lines.append(f"理由：{reason}")
    if basis:
        lines.append(f"依據：{basis}")
    lines += ["", marker(d["id"])]
    return "\n".join(lines) + "\n"


REFS_DIR = os.path.join(tool_paths.skills_dir(), "tdd-workflow", "references")
_DECISION_TITLE = re.compile(
    r"^[ \t]*(?:#{1,6}[ \t]+)?(?:"
    r"\S+[ \t]+(?:決定|依 owner 回覆執行)[（(]|owner 決定[：:]|"
    r"Revision[ \t]+\d+\b|使用者決定[（(]|補充[（(]使用者決定[）)])",
    re.MULTILINE,
)
_DECISION_BODY = re.compile(r"(?<![非未待])已決定|^#{1,6}[ \t]+決議(?:[：:\s]|$)")
_UNCHECKED_ITEM = re.compile(r"^\s*(?:[-+*]|\d+[.)])\s+\[ \]\s+")


def _is_decision_comment(body):
    body = str(body or "")
    return bool(_MARKER_RE.search(body) or _DECISION_TITLE.search(body))


def _has_decision(body):
    return any(
        not _UNCHECKED_ITEM.match(line) and (_DECISION_BODY.search(line) or _is_decision_comment(line))
        for line in body.splitlines()
    )


def lookup(keywords, refs_dir, issues):
    kws = [str(k).strip() for k in keywords or () if str(k or "").strip()]
    if not kws:
        raise ValueError("lookup 需要至少一個關鍵字")
    low = [k.lower() for k in kws]
    hits = []

    def scan(where, text):
        t = str(text or "")
        for k, kl in zip(kws, low):
            if kl in t.lower():
                hits.append({"where": where, "keyword": k, "text": t.strip()[:200]})
                return

    refs = sorted(f for f in os.listdir(refs_dir) if f.endswith(".md")) if os.path.isdir(refs_dir) else []
    for f in refs:
        with open(os.path.join(refs_dir, f), encoding="utf-8") as fh:
            for i, line in enumerate(fh, 1):
                scan(f"references/{f}:{i}", line)
    cwd = os.getcwd()
    repo = target.path(cwd) if os.path.isfile(target.record_path(cwd)) else cwd
    agents = os.path.join(repo, "AGENTS.md")
    if os.path.isfile(agents):
        with open(agents, encoding="utf-8") as fh:
            for i, line in enumerate(fh, 1):
                scan(f"AGENTS.md:{i}", line)
    issues = [x for x in issues or () if isinstance(x, dict)]
    for x in issues:
        n = x.get("number")
        state = str(x.get("state") or "").upper()
        body = str(x.get("body") or "")
        if state == "CLOSED":
            scan(f"#{n} 標題", x.get("title"))
        if state == "CLOSED" or (state == "OPEN" and _has_decision(body)):
            for i, line in enumerate(body.splitlines(), 1):
                scan(f"#{n}:{i}", line)
        for c in x.get("comments") or ():
            if isinstance(c, dict) and _is_decision_comment(c.get("body")):
                scan(c.get("url") or f"#{n} 留言", c.get("body"))
    return {"keywords": kws, "sources": {"references": len(refs), "issues": len(issues)}, "hits": hits}


def check_lookup(question, result):
    if not str(question or "").strip():
        return ["缺少要問使用者的問題"]
    if not isinstance(result, dict):
        return ["缺少 lookup 結果（先跑 decisions.py lookup <關鍵字>）"]
    kws = [str(k).strip() for k in result.get("keywords") or () if str(k or "").strip()]
    src = result.get("sources") if isinstance(result.get("sources"), dict) else {}
    errs = []
    if not kws:
        errs.append("lookup 結果沒有關鍵字（「已查」不能是空的）")
    if not isinstance(src.get("references"), int) or src["references"] <= 0:
        errs.append("lookup 沒有搜尋 skill references/")
    if not isinstance(src.get("issues"), int) or src["issues"] <= 0:
        errs.append("lookup 沒有搜尋 issue（已關閉 issue 與決策留言）")
    if not isinstance(result.get("hits"), list):
        errs.append("lookup 結果缺 hits")
    if kws and not any(k.lower() in str(question).lower() for k in kws):
        errs.append("lookup 的關鍵字都沒有出現在問題裡：查的不是這個問題")
    return errs


def checked_line(result, limit=5):
    kws = "、".join(str(k).strip() for k in result["keywords"] if str(k).strip())
    hits = result.get("hits") or []
    if not hits:
        return f"已查：{kws}（references 與 issue），無命中"
    where = "、".join(h["where"] for h in hits[:limit]) + ("…" if len(hits) > limit else "")
    return f"已查：{kws}，命中 {len(hits)} 處：{where}"


def _matches_comment(d, body):
    body = body.replace("\r\n", "\n").rstrip()
    body = re.sub(r"\n<!-- outbox:(?:[0-9a-f]{32}){1,2} -->\Z", "", body)
    if "類型：return" in body.splitlines():
        body = re.sub(r"\n退回對象：(?:尚無開啟的 PR|PR #[1-9]\d* @ [0-9a-f]{7,40})\Z", "", body.rstrip())
    who = "(?:supervisor|lead)" if d["by"] == "supervisor" else _TITLE_WHO.get(d["by"], d["by"])
    return (body.rstrip().endswith("\n" + marker(d["id"]))
            and re.search(rf"(?m)^{who} 決定（\d{{4}}-\d{{2}}-\d{{2}}）$", body)
            and re.search(r"(?m)^決定：[ \t]*\S", body)
            and re.search(r"(?m)^依據：[ \t]*\S", body))


def audit(blocks, comments):
    string_count = 0
    missing, unauthorized, invalid = [], [], []
    for b in blocks:
        if b.get("status") == "blocked" and not b.get("decisions") and not b.get("blockers"):
            invalid.append("blocked 的交接區塊必須列出 blockers 或 decisions")
        for d in b.get("decisions", []):
            if isinstance(d, str):
                string_count += 1
                continue
            errs = check_decision(d)
            if errs:
                if isinstance(d, dict) and d.get("id") and any("無權" in e for e in errs):
                    unauthorized.append(d["id"])
                else:
                    invalid.append("；".join(errs))
                continue
            if not any(_matches_comment(d, body) for body in comments):
                missing.append(d["id"])
    return {"missing": missing, "unauthorized": unauthorized, "invalid": invalid,
            "string_count": string_count,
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
    lk = sub.add_parser("lookup", help="問使用者前先查已決議內容（#377）")
    lk.add_argument("keywords", nargs="+")
    lk.add_argument("--refs", default=REFS_DIR, help="skill references 目錄（預設本 skill 的 references/）")
    src = lk.add_mutually_exclusive_group(required=True)
    src.add_argument("--config", help="經 forge_state 以 lead 帳號唯讀列出 issue")
    src.add_argument("--issues-file", help="issue 快照 JSON（gh issue list --json number,state,title,body,comments 的形狀）")
    args = ap.parse_args(argv)
    if args.cmd == "lookup":
        if args.issues_file:
            with open(args.issues_file, encoding="utf-8") as f:
                issues = json.load(f)
        else:
            import tomllib
            import forge_state
            with open(args.config, "rb") as f:
                issues = forge_state.reader(tomllib.load(f)).issues()
        try:
            r = lookup(args.keywords, args.refs, issues)
        except ValueError as e:
            print(json.dumps({"error": str(e)}, ensure_ascii=False))
            return 1
        print(json.dumps(r, ensure_ascii=False))
        return 0
    comments = json.load(open(args.comments_file, encoding="utf-8"))
    r = audit(blocks_from(comments), comments)
    print(json.dumps(r, ensure_ascii=False))
    return 0 if r["complete"] else 1


if __name__ == "__main__":
    sys.exit(main())
