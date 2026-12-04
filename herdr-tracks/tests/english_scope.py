"""Single place that defines which source files must stay free of Chinese (#292, #298).

Directories are scanned recursively (not listed by file name), so a new init-side file is covered automatically.
Since #298 the user-facing Chinese text lives only in the zh_TW message catalog (ALLOW_CJK); every other file in scope,
including the en catalog, must contain no CJK character.
"""
import os
import re

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

# Every file under these directories (recursively, skipping __pycache__) is in scope.
SCOPE_DIRS = ("init",)
# Individual files in scope (init-related files that live in shared/ and use/).
SCOPE_FILES = (
    "shared/init_contract.py",
    "shared/init_i18n.py",
    "shared/sandbox.py",
    "shared/dockerenv.py",
    "shared/sandbox_image.py",
    "sandbox/Dockerfile.agent",
    "sandbox/versions.toml",
    "use/use_check.py",
)
# The only files in scope that may contain Chinese: the zh_TW message catalog (#298).
ALLOW_CJK = ("init/i18n/zh_TW.toml",)
SKIP_DIRS = ("__pycache__",)

# CJK ideographs, kana, hangul, CJK symbols and punctuation (U+3000-303F), fullwidth forms (U+FF00-FFEF).
CJK = re.compile("[　-ヿ㐀-䶿一-鿿가-힯＀-￯]")


def scope_files(root=ROOT):
    """Every file in scope except the ALLOW_CJK catalogs, sorted within each directory."""
    allowed = {os.path.join(root, *p.split("/")) for p in ALLOW_CJK}
    out = []
    for d in SCOPE_DIRS:
        for base, dirs, files in os.walk(os.path.join(root, d)):
            dirs[:] = sorted(x for x in dirs if x not in SKIP_DIRS)
            out += [os.path.join(base, f) for f in sorted(files) if not f.endswith(".pyc")]
    out += [os.path.join(root, *p.split("/")) for p in SCOPE_FILES]
    return [p for p in out if p not in allowed]


def scan_cjk(paths):
    """Return [(path, line_no, text)] for every line containing a CJK character."""
    hits = []
    for p in paths:
        with open(p, encoding="utf-8", errors="replace") as f:
            for n, line in enumerate(f, 1):
                if CJK.search(line):
                    hits.append((p, n, line.rstrip("\n")))
    return hits
