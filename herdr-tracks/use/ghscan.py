#!/usr/bin/env python3
"""唯讀靜態掃描：工具與 skill 內所有 gh 呼叫都要帶明確帳號（GH_TOKEN 或 --user），
不依賴 gh 的 active 帳號，這樣使用者手動切換帳號不會影響工作中的 agent。
用法：ghscan.py [根目錄]    有違規時結束碼 1。

只檢查「看起來是呼叫」的地方：Python 的 ["gh", ...] 清單、Markdown 圍欄程式碼區塊、
JS 以 gh 開頭的行。行內說明文字（反引號、散文）不檢查。`gh auth …`、`gh --version` 不在檢查範圍。"""
import os
import re
import sys

SUBS = ("api|pr|issue|repo|release|run|workflow|label|gist|project|ruleset|search|secret|variable|cache|"
        "codespace|org|status|browse|alias|extension|ssh-key|gpg-key")
PY_CALL = re.compile(r'\[\s*"gh"\s*,\s*(?:\*|"(?P<sub>[a-z-]+)")')
MD_CALL = re.compile(rf"(?:^|[\s(;&|])gh\s+(?:{SUBS})\b")
JS_CALL = re.compile(rf"^\s*(?:\$\s+)?(?:GH_TOKEN=\S+\s+)?gh\s+(?:{SUBS})\b")
SKIP_DIRS = {"tests", "__pycache__", ".git", "node_modules"}
KIND = {".py": "py", ".md": "md", ".js": "js"}


def _explicit(line):
    return "GH_TOKEN" in line or "--user" in line or "env=" in line


def scan_text(text, kind):
    """回傳 [(行文字, 行號)]：沒有帶明確帳號的 gh 呼叫。"""
    out, fenced = [], False
    for n, line in enumerate(text.splitlines(), 1):
        if kind == "md":
            if line.lstrip().startswith("```"):
                fenced = not fenced
                continue
            hit = fenced and MD_CALL.search(line)
        elif kind == "js":
            hit = JS_CALL.search(line)
        else:
            m = PY_CALL.search(line)
            hit = m and (m.group("sub") is None or re.fullmatch(SUBS, m.group("sub")))
        if hit and not _explicit(line):
            out.append((line, n))
    return out


def scan_tree(root):
    """回傳 [(路徑, 行號, 行文字)]；略過 tests、__pycache__、.git。"""
    res = []
    for d, dirs, files in os.walk(root):
        dirs[:] = sorted(x for x in dirs if x not in SKIP_DIRS)
        for f in sorted(files):
            kind = KIND.get(os.path.splitext(f)[1])
            if not kind or f == "ghscan.py":
                continue
            p = os.path.join(d, f)
            with open(p, encoding="utf-8", errors="replace") as fh:
                res += [(p, n, t) for t, n in scan_text(fh.read(), kind)]
    return res


def default_roots():
    """預設掃描範圍：herdr-tracks 本身，以及搬到 repo 的 .agents/skills 的 skill 文件（#388）。"""
    ht = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
    return [ht, os.path.join(os.path.dirname(ht), ".agents", "skills")]


def scan_default():
    return [x for r in default_roots() for x in scan_tree(r)]


def main():
    root = sys.argv[1] if len(sys.argv) > 1 else default_roots()[0]
    res = scan_tree(root) if len(sys.argv) > 1 else scan_default()
    for p, n, t in res:
        print(f"{os.path.relpath(p, root)}:{n}: {t.strip()}")
    print(f"{len(res)} 處沒帶明確帳號" if res else "0 處違規")
    sys.exit(1 if res else 0)


if __name__ == "__main__":
    main()
