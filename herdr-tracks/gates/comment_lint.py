#!/usr/bin/env python3
"""留言檢查（#123）：完整但聚焦、不冗餘、每種資訊只有一個存放處。唯讀，不連 GitHub。

用法：comment_lint.py <留言檔> [--issue issue本文檔] [--pr PR描述檔] [--prev 前則留言檔 ...] [--config 設定.toml]
結束碼：0 = 沒有閘門失敗（警示不影響）；1 = 至少一個閘門失敗

閘門：個資（沿用 #95 的規則）、AI 工具署名（#24）。
警示：行數、客套用語、過長的程式碼區塊（完整 log 應放證據檔）、與 issue 本文／PR 描述／前則留言重複、
      證據段落放錯地方（紅綠證據屬於 PR 描述）。
"""
import re
import sys

from pr_gates import PRIVACY, load_config

DEFAULTS_NOTE = ("警示門檻為保守的起始值，尚未以真實資料校準（待校準）；"
                 "客套用語清單只是代理指標，不能取代 reviewer 判斷「是否聚焦」。")

DEFAULTS = {
    "max_comment_lines": 60,
    "max_code_block_lines": 30,
    "max_duplicate_ratio": 0.5,
    "min_dup_line_chars": 12,
    "filler_phrases": ["感謝", "謝謝", "辛苦了", "希望對你有幫助", "如有任何問題", "請隨時", "總結來說", "綜上所述"],
}

AI_SIG = [
    re.compile(r"^\s*Assisted-by\s*:", re.I | re.M),
    re.compile(r"^\s*Co-Authored-By\s*:", re.I | re.M),
    re.compile(r"\bGenerated (?:with|by)\b", re.I),
    re.compile(r"🤖"),
]
EVIDENCE_HEADING = re.compile(r"^##\s*(?:Red|Green) evidence\b", re.I | re.M)
FENCE = re.compile(r"```[^\n]*\n(.*?)```", re.S)


def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def _res(name, level, status, detail=""):
    return {"name": name, "level": level, "status": status, "detail": detail}


def _norm_lines(text, min_chars):
    out = set()
    for ln in text.splitlines():
        s = re.sub(r"^[\s>*\-\d.#]+", "", ln).strip()
        if len(s) >= min_chars and not s.startswith("```"):
            out.add(s)
    return out


def lint(text, refs=None, cfg=None):
    c = dict(DEFAULTS)
    c.update(cfg or {})
    refs = refs or {}
    res = []

    hits = [n for n, rx in PRIVACY.items() if rx.search(text)]
    res.append(_res("privacy_clean", "gate", "fail" if hits else "pass",
                    ("命中：" + "、".join(hits)) if hits else "沒有個資"))
    sig = any(rx.search(text) for rx in AI_SIG)
    res.append(_res("ai_signature", "gate", "fail" if sig else "pass",
                    "含 AI 工具署名或標記（#24）" if sig else "沒有署名"))

    n = len([ln for ln in text.splitlines() if ln.strip()])
    res.append(_res("max_lines", "warn", "warn" if n > c["max_comment_lines"] else "pass",
                    f"非空行 {n}（門檻 {c['max_comment_lines']}）"))

    found = [p for p in c["filler_phrases"] if p and p in text]
    res.append(_res("filler", "warn", "warn" if found else "pass",
                    ("客套用語：" + "、".join(found)) if found else "沒有客套用語"))

    longest = max((len(m.group(1).splitlines()) for m in FENCE.finditer(text)), default=0)
    res.append(_res("long_code_block", "warn", "warn" if longest > c["max_code_block_lines"] else "pass",
                    f"最長程式碼區塊 {longest} 行（門檻 {c['max_code_block_lines']}）；完整 log 請放證據檔，留言貼關鍵行與連結"))

    mine = _norm_lines(text, c["min_dup_line_chars"])
    worst, where = 0.0, ""
    sources = [("issue 本文", refs.get("issue_body")), ("PR 描述", refs.get("pr_body"))]
    sources += [(f"前則留言 {i}", t) for i, t in enumerate(refs.get("previous_comments") or [])]
    for label, ref in sources:
        if not ref or not mine:
            continue
        ratio = len(mine & _norm_lines(ref, c["min_dup_line_chars"])) / len(mine)
        if ratio > worst:
            worst, where = ratio, label
    res.append(_res("duplicate", "warn", "warn" if worst > c["max_duplicate_ratio"] else "pass",
                    f"與{where or '參照內容'}重複 {worst:.0%}（門檻 {c['max_duplicate_ratio']:.0%}）；改貼連結"))

    ev = bool(EVIDENCE_HEADING.search(text))
    res.append(_res("storage", "warn", "warn" if ev else "pass",
                    "紅綠證據屬於 PR 描述，不要放在留言（#9、#118）" if ev else "存放處正確"))
    return res


def exit_code(results):
    return 1 if any(r["level"] == "gate" and r["status"] == "fail" for r in results) else 0


ICON = {"pass": "✓", "fail": "✗", "warn": "!", "skip": "-"}


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    cfg, refs = {}, {"previous_comments": []}
    path = None
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--config":
            cfg = load_config(argv[i + 1]); i += 2
        elif a == "--issue":
            refs["issue_body"] = _read(argv[i + 1]); i += 2
        elif a == "--pr":
            refs["pr_body"] = _read(argv[i + 1]); i += 2
        elif a == "--prev":
            refs["previous_comments"].append(_read(argv[i + 1])); i += 2
        else:
            path = a; i += 1
    if not path:
        print(__doc__)
        return 2
    res = lint(_read(path), refs, cfg)
    for r in res:
        print(f"{ICON[r['status']]} {r['name']}  {r['detail']}")
    print("\n備註：" + DEFAULTS_NOTE)
    return exit_code(res)


if __name__ == "__main__":
    sys.exit(main())
