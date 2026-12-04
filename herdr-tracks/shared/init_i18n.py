"""Message catalogs for the init side (#298): user-facing text lives in init/i18n/<lang>.toml, program files hold only keys.

Interface (implemented in the green commit):
  tr(key, **kw)              the message for key in the current language, formatted with str.format(**kw)
  current_lang(config=None)  language from [init] lang of the config file (default zh_TW; the system locale is never read)
  load_catalog(lang)         flat {key: text} of one catalog
  key_problems(base, other)  list of differences between two catalogs (missing keys, extra keys, placeholder mismatches)
"""
import os

CATALOG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "init", "i18n")
LANGS = ("zh_TW", "en")
DEFAULT_LANG = "zh_TW"
FALLBACK_LANG = "en"


def flatten(table, prefix=""):
    raise NotImplementedError


def load_catalog(lang, catalog_dir=None):
    raise NotImplementedError


def placeholders(text):
    raise NotImplementedError


def key_problems(base, other, base_name=FALLBACK_LANG, other_name=DEFAULT_LANG):
    raise NotImplementedError


def config_lang(path, err=None):
    raise NotImplementedError


def current_lang(config=None, env=None, err=None):
    raise NotImplementedError


def tr(key, _lang=None, _dir=None, _err=None, **kw):
    raise NotImplementedError
