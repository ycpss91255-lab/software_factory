import json
import os
import shlex

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, ".."))
APP_REL = os.path.join(".herdr-tracks", "app")
SOURCE_FILE = "source.json"
WORKTREE_SCRIPTS = os.path.join("worktree-tools", "scripts")
SOURCE_PLACEHOLDER = "<clone>/herdr-tracks"


def _is_source(root):
    return os.path.isfile(os.path.join(root, "init", "init.py"))


def skills_dir(root=None):
    root = root or ROOT
    if _is_source(root):
        return os.path.abspath(os.path.join(root, os.pardir, "skills"))
    return os.path.abspath(os.path.join(root, os.pardir, os.pardir, ".agents", "skills"))


def clone_dir(root=None):
    root = root or ROOT
    return os.path.dirname(root) if _is_source(root) else None


def worktree_scripts(root=None):
    root = root or ROOT
    base = os.path.join(root, os.pardir) if _is_source(root) else root
    return os.path.abspath(os.path.join(base, WORKTREE_SCRIPTS))


def source_root(root=None):
    root = root or ROOT
    if _is_source(root):
        return root
    try:
        with open(os.path.join(root, SOURCE_FILE), encoding="utf-8") as f:
            src = json.load(f).get("herdr_tracks")
    except (OSError, ValueError, AttributeError):
        return None
    return src if isinstance(src, str) and os.path.isabs(src) and _is_source(src) else None


def source_record(root=None):
    return {"herdr_tracks": source_root(root) or ""}


def tool(rel, root=None):
    return shlex.quote(os.path.join(root or ROOT, rel))


def ws_tool(rel):
    return os.path.join(APP_REL, rel)


def init_tool(name, root=None):
    src = source_root(root)
    return shlex.quote(os.path.join(src, "init", name)) if src else f"{SOURCE_PLACEHOLDER}/init/{name}"
