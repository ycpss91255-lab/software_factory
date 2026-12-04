"""init item agents-md (#333): the target repo has src/AGENTS.md (principles / contract), with CLAUDE.md as a symbolic link to it.

init never writes into the repo: a missing or invalid file is reported as missing with a hint to add it by PR; the item is manual_only
(init.run and interactive mode never apply it, and apply itself refuses as a second guard).
check is read-only; when done it returns the sha256 fingerprint of AGENTS.md, which init records in init.json,
so the use preflight can warn (not block) when the content changes later.
"""
import os
import sys

import init
import init_contract
import init_templates

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shared"))  # shared code (#287)
import agents_md  # noqa: E402
from init_i18n import tr  # noqa: E402

NAME = "agents-md"
MESSAGES = {"absent": "agents_md.absent", "outside": "agents_md.outside", "not_file": "agents_md.not_file",
            "empty": "agents_md.empty", "link_absent": "agents_md.link_absent", "link_not_symlink": "agents_md.link_not_symlink",
            "link_wrong_target": "agents_md.link_wrong_target", "no_src": "agents_md.no_src", "unreadable": "agents_md.unreadable"}


def _is_repo(path):
    return os.path.isdir(path) and init_templates._git(path, "rev-parse", "--git-dir", check=False)[0] == 0


def check(ctx):
    src = os.path.join(ctx.ws, "src")
    if not _is_repo(src):
        return init.Status("conflict", tr("agents_md.no_src", src=src))
    state, code, fp = agents_md.inspect(src)
    if state == "done":
        return init.Status("done", tr("agents_md.done", fingerprint=fp[:19]), fingerprint=fp)
    return init.Status(state, tr(MESSAGES[code], src=src) + (tr("agents_md.pr_hint") if state == "missing" else ""))


def _no_apply(ctx):
    raise init.InitError(tr("agents_md.no_apply"))


def agents_md_items():
    return [init.Item(NAME, init_contract.REQUIRED_ITEMS[NAME], check, tr("agents_md.question"), _no_apply, manual_only=True)]
