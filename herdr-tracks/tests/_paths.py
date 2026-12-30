import os
import sys

_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
for _d in ("use", "init", "shared"):
    _p = os.path.abspath(os.path.join(_ROOT, _d))
    if _p not in sys.path:
        sys.path.insert(0, _p)

if not os.environ.get("HERDR_TRACKS_TEST_LANG_CONFIG"):
    import atexit
    import shutil
    import tempfile
    for _k in [k for k in os.environ if k.startswith("HERDR_")]:
        del os.environ[_k]
    _cfg_dir = tempfile.mkdtemp(prefix="ht-lang-")
    atexit.register(shutil.rmtree, _cfg_dir, True)
    os.environ["CLAUDE_CONFIG_DIR"] = os.path.join(_cfg_dir, ".claude")
    os.environ["CODEX_HOME"] = os.path.join(_cfg_dir, ".codex")
    _cfg = os.path.join(_cfg_dir, "config.toml")
    with open(_cfg, "w", encoding="utf-8") as _f:
        _f.write('[init]\nlang = "en"\n')
    os.environ["HERDR_TRACKS_TEST_LANG_CONFIG"] = _cfg
    os.environ["HERDR_TRACKS_CONFIG"] = _cfg
    import isolation
    isolation.install()

import resources  # noqa: E402

resources.local_sample = lambda cfg: dict(reachable=True, recommended_parallel=2, running_teams=0,
                                          swap_total_mb=0, swap_free_mb=0)

import preflight  # noqa: E402

_collect = preflight.collect
preflight.collect = lambda cfg, *args, **kwargs: (_collect(cfg, *args, **kwargs) if args or kwargs
                                                  else [(True, "preflight", "", "")])


def code_files():
    out = []
    for d in ("init", "use", "shared"):
        base = os.path.abspath(os.path.join(_ROOT, d))
        out += [(f, os.path.join(base, f)) for f in os.listdir(base) if f.endswith(".py")]
    return sorted(out)


def tmpdir(**kw):
    import isolation
    return isolation.tmpdir(**kw)
