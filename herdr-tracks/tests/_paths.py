"""測試用：把 shared、init、use 三個程式目錄加入 sys.path（#287；python -I 不含腳本目錄）。"""
import os
import sys

_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
for _d in ("use", "init", "shared"):
    _p = os.path.abspath(os.path.join(_ROOT, _d))
    if _p not in sys.path:
        sys.path.insert(0, _p)

# init 介面預設中文（#298）；既有測試的斷言是英文，所以測試一律以設定檔 [init] lang = "en" 執行（只走設定檔這一條管道，
# 不加別的語系開關）。在最外層測試程序強制覆寫而不是 setdefault：外部殼層的 HERDR_TRACKS_CONFIG 不得影響測試；
# 測試啟動的子程序（已帶 HERDR_TRACKS_TEST_LANG_CONFIG）不再覆寫，保留測試自己傳入的設定檔。要測預設中文的測試自行改掉或移除。
if not os.environ.get("HERDR_TRACKS_TEST_LANG_CONFIG"):
    import atexit
    import shutil
    import tempfile
    _cfg_dir = tempfile.mkdtemp(prefix="ht-lang-")
    atexit.register(shutil.rmtree, _cfg_dir, True)
    _cfg = os.path.join(_cfg_dir, "config.toml")
    with open(_cfg, "w", encoding="utf-8") as _f:
        _f.write('[init]\nlang = "en"\n')
    os.environ["HERDR_TRACKS_TEST_LANG_CONFIG"] = _cfg
    os.environ["HERDR_TRACKS_CONFIG"] = _cfg
    # 測試隔離檢查（#329）：每個測試前後比對環境變數與 cwd、禁止寫入共用暫存區與 HOME；只裝在最外層測試程序。
    import isolation
    isolation.install()


def code_files():
    """所有程式檔 (檔名, 絕對路徑)，依檔名排序；來源掃描類測試用（跨 init、use、shared）。"""
    out = []
    for d in ("init", "use", "shared"):
        base = os.path.abspath(os.path.join(_ROOT, d))
        out += [(f, os.path.join(base, f)) for f in os.listdir(base) if f.endswith(".py")]
    return sorted(out)


def tmpdir(**kw):
    """Temp dir removed when the running test ends (#385); for helpers too, so no mkdtemp is left behind."""
    import isolation
    return isolation.tmpdir(**kw)
