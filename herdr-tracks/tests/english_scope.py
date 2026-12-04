"""Single place that defines which source files must stay English-only (#292).

Directories are scanned (not listed by file name), so a new init-side file is covered automatically.
"""
import os
import re

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

# Every .py file directly under these directories is in scope.
SCOPE_DIRS = ("init",)
# Individual files in scope (init-related files that live in shared/ and use/).
SCOPE_FILES = (
    "shared/init_contract.py",
    "shared/sandbox.py",
    "shared/dockerenv.py",
    "shared/sandbox_image.py",
    "sandbox/Dockerfile.agent",
    "sandbox/versions.toml",
    "use/use_check.py",
)

# CJK ideographs, kana, hangul, CJK symbols and punctuation (U+3000-303F), fullwidth forms (U+FF00-FFEF).
CJK = re.compile("[　-ヿ㐀-䶿一-鿿가-힯＀-￯]")


def scope_files(root=ROOT):
    out = []
    for d in SCOPE_DIRS:
        base = os.path.join(root, d)
        out += [os.path.join(base, f) for f in sorted(os.listdir(base)) if f.endswith(".py")]
    out += [os.path.join(root, *p.split("/")) for p in SCOPE_FILES]
    return out


def scan_cjk(paths):
    """Return [(path, line_no, text)] for every line containing a CJK character."""
    hits = []
    for p in paths:
        with open(p, encoding="utf-8") as f:
            for n, line in enumerate(f, 1):
                if CJK.search(line):
                    hits.append((p, n, line.rstrip("\n")))
    return hits
