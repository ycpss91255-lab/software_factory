"""Message catalogs for the init side (#298): user-facing text lives in init/i18n/<lang>.toml, program files hold only keys.

  tr(key, **kw)              the message for key in the current language, formatted with str.format(**kw)
  current_lang(config=None)  language from [init] lang of the config file (default zh_TW; the system locale is never read)
  load_catalog(lang)         flat {key: text} of one catalog (tables are joined with dots: [init] consent_help -> init.consent_help)
  key_problems(base, other)  list of differences between two catalogs (missing keys, extra keys, placeholder mismatches)

Language selection: only [init] lang = "zh_TW" | "en" in the config file named by --config or HERDR_TRACKS_CONFIG; without it the default is zh_TW.
An invalid value warns on stderr and uses the default. A key missing from the chosen catalog falls back to en with a stderr warning (once per key).
The catalogs must have the same keys and placeholders; tests enforce it (tests/test_init_i18n.py).
"""
import os
import string
import sys
import tomllib

CATALOG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "init", "i18n")
LANGS = ("zh_TW", "en")
DEFAULT_LANG = "zh_TW"
FALLBACK_LANG = "en"
CONFIG_ENV = "HERDR_TRACKS_CONFIG"

_catalogs = {}
_config_cache = {}
_warned = set()


def flatten(table, prefix=""):
    out = {}
    for k, v in table.items():
        key = f"{prefix}{k}"
        if isinstance(v, dict):
            out.update(flatten(v, key + "."))
        else:
            out[key] = v
    return out


def load_catalog(lang, catalog_dir=None):
    path = os.path.abspath(os.path.join(catalog_dir or CATALOG_DIR, lang + ".toml"))
    try:
        st = os.stat(path)
    except OSError:
        return {}
    sig = (st.st_mtime_ns, st.st_size)
    hit = _catalogs.get(path)
    if hit and hit[0] == sig:
        return hit[1]
    with open(path, "rb") as f:
        cat = flatten(tomllib.load(f))
    _catalogs[path] = (sig, cat)
    return cat


def placeholders(text):
    if not isinstance(text, str):
        return None
    return sorted({f"{name}!{conv}" if conv else name for _, name, _, conv in string.Formatter().parse(text) if name is not None})


def key_problems(base, other, base_name=FALLBACK_LANG, other_name=DEFAULT_LANG):
    probs = [f"{other_name} lacks key {k}" for k in sorted(set(base) - set(other))]
    probs += [f"{other_name} has extra key {k} (not in {base_name})" for k in sorted(set(other) - set(base))]
    for k in sorted(set(base) & set(other)):
        for name, v in ((base_name, base[k]), (other_name, other[k])):
            if not isinstance(v, str):
                probs.append(f"{name} key {k} is not a string")
        try:
            a, b = placeholders(base[k]), placeholders(other[k])
        except ValueError as e:
            probs.append(f"key {k} has a malformed placeholder: {e}")
            continue
        if a != b:
            probs.append(f"key {k} placeholders differ: {base_name} {a} vs {other_name} {b}")
    return probs


def _warn(err, text):
    if text in _warned:
        return
    _warned.add(text)
    print(text, file=err or sys.stderr)


def config_lang(path, err=None):
    """[init] lang of the config file at path; a missing or unreadable file, or no [init] lang, means the default."""
    try:
        st = os.stat(path)
        sig = (os.path.abspath(path), st.st_mtime_ns, st.st_size)
    except OSError:
        return DEFAULT_LANG
    if sig in _config_cache:
        return _config_cache[sig]
    lang, problem = DEFAULT_LANG, None
    try:
        with open(path, "rb") as f:
            sec = tomllib.load(f).get("init", {})
    except (OSError, ValueError):
        sec = {}
    if not isinstance(sec, dict):
        problem = "[init] is not a table, so [init] lang cannot be read"
    elif "lang" in sec:
        if sec["lang"] in LANGS:
            lang = sec["lang"]
        else:
            problem = f"[init] lang must be one of {', '.join(LANGS)}: {sec['lang']!r}"
    if problem:
        _warned.discard(f"init_i18n: {problem}; using {DEFAULT_LANG}")
        _warn(err, f"init_i18n: {problem}; using {DEFAULT_LANG}")
    _config_cache[sig] = lang
    return lang


def current_lang(config=None, env=None, err=None):
    environ = os.environ if env is None else env
    path = config or environ.get(CONFIG_ENV)
    return config_lang(path, err) if path else DEFAULT_LANG


def tr(msg_key, /, _lang=None, _dir=None, _err=None, **kw):
    """Message msg_key in the current language (or _lang), formatted with kw; the key is positional-only so kw may use any name (key, path, ...)."""
    lang = _lang or current_lang(err=_err)
    cat = load_catalog(lang, _dir)
    if msg_key not in cat:
        if lang != FALLBACK_LANG:
            _warn(_err, f"init_i18n: key {msg_key} is missing from the {lang} catalog; using {FALLBACK_LANG}")
        cat = load_catalog(FALLBACK_LANG, _dir)
    return cat[msg_key].format(**kw)
