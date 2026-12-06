#!/usr/bin/env python3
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
