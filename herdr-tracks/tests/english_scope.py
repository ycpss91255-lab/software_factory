import os
import re

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

SCOPE_DIRS = ("init",)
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
ALLOW_CJK = ("init/i18n/zh_TW.toml",)
SKIP_DIRS = ("__pycache__",)

CJK = re.compile("[　-ヿ㐀-䶿一-鿿가-힯＀-￯]")


def scope_files(root=ROOT):
    allowed = {os.path.join(root, *p.split("/")) for p in ALLOW_CJK}
    out = []
    for d in SCOPE_DIRS:
        for base, dirs, files in os.walk(os.path.join(root, d)):
            dirs[:] = sorted(x for x in dirs if x not in SKIP_DIRS)
            out += [os.path.join(base, f) for f in sorted(files) if not f.endswith(".pyc")]
    out += [os.path.join(root, *p.split("/")) for p in SCOPE_FILES]
    return [p for p in out if p not in allowed]


def scan_cjk(paths):
    hits = []
    for p in paths:
        with open(p, encoding="utf-8", errors="replace") as f:
            for n, line in enumerate(f, 1):
                if CJK.search(line):
                    hits.append((p, n, line.rstrip("\n")))
    return hits
