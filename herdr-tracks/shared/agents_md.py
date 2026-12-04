"""Target repo's AGENTS.md as the source of the repo's principles (#333). Read-only; writes nothing.

Layout convention: a single <ws>/src/AGENTS.md, with <ws>/src/CLAUDE.md as a symbolic link to it.
inspect(src) is shared by the init item agents-md (init/init_agents_md.py) and the use preflight (use/use_check.py),
so both sides judge the file with the same rules and the same fingerprint.

Rules (any failure is missing, never done):
  - AGENTS.md resolves (symbolic links followed) to a regular file inside the repo (realpath under realpath(src))
  - its content is not empty or whitespace only
  - CLAUDE.md is a symbolic link that resolves to the same file as AGENTS.md
src itself not existing is reported as no_src (the caller decides the state); an unreadable file is unreadable (conflict).
"""
import hashlib
import os

FILE = "AGENTS.md"
LINK = "CLAUDE.md"
# code -> state; the code is what callers map to messages
CODES = {"ok": "done", "absent": "missing", "outside": "missing", "not_file": "missing", "empty": "missing",
         "link_absent": "missing", "link_not_symlink": "missing", "link_wrong_target": "missing",
         "no_src": "conflict", "unreadable": "conflict"}


def _inside(path, root):
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def fingerprint(path):
    """sha256 of the file's bytes, as "sha256:<hex>"."""
    with open(path, "rb") as f:
        return "sha256:" + hashlib.sha256(f.read()).hexdigest()


def inspect(src):
    """Returns (state, code, fingerprint); state is done, missing or conflict; fingerprint is "" unless done."""
    def out(code, fp=""):
        return CODES[code], code, fp
    if not os.path.isdir(src):
        return out("no_src")
    root = os.path.realpath(src)
    path = os.path.join(src, FILE)
    if not os.path.lexists(path):
        return out("absent")
    real = os.path.realpath(path)
    if not _inside(real, root):
        return out("outside")
    if not os.path.isfile(real):
        return out("not_file")
    try:
        with open(real, "rb") as f:
            data = f.read()
    except OSError:
        return out("unreadable")
    if not data.strip():
        return out("empty")
    link = os.path.join(src, LINK)
    if not os.path.lexists(link):
        return out("link_absent")
    if not os.path.islink(link):
        return out("link_not_symlink")
    if os.path.realpath(link) != real:
        return out("link_wrong_target")
    return out("ok", "sha256:" + hashlib.sha256(data).hexdigest())
