"""測試用：把 shared、init、use 三個程式目錄加入 sys.path（#287；python -I 不含腳本目錄）。"""
import os
import sys

_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
for _d in ("use", "init", "shared"):
    _p = os.path.abspath(os.path.join(_ROOT, _d))
    if _p not in sys.path:
        sys.path.insert(0, _p)


def code_files():
    """所有程式檔 (檔名, 絕對路徑)，依檔名排序；來源掃描類測試用（跨 init、use、shared）。"""
    out = []
    for d in ("init", "use", "shared"):
        base = os.path.abspath(os.path.join(_ROOT, d))
        out += [(f, os.path.join(base, f)) for f in os.listdir(base) if f.endswith(".py")]
    return sorted(out)
