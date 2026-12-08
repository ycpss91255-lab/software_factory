import hashlib
import os

FILE = "AGENTS.md"
LINK = "CLAUDE.md"
CODES = {"ok": "done", "none": "done", "absent": "missing", "outside": "missing", "not_file": "missing", "empty": "missing",
         "link_absent": "missing", "link_not_symlink": "missing", "link_wrong_target": "missing",
         "no_src": "conflict", "unreadable": "conflict"}


def _inside(path, root):
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def fingerprint(path):
    with open(path, "rb") as f:
        return "sha256:" + hashlib.sha256(f.read()).hexdigest()


def inspect(src):
    def out(code, fp=""):
        return CODES[code], code, fp
    if not os.path.isdir(src):
        return out("no_src")
    root = os.path.realpath(src)
    path = os.path.join(src, FILE)
    if not os.path.lexists(path):
        return out("absent" if os.path.lexists(os.path.join(src, LINK)) else "none")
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
