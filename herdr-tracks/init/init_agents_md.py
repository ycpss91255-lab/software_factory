import os
import sys

import init
import init_contract
import init_templates

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shared"))
import agents_md  # noqa: E402
import target  # noqa: E402
from init_i18n import tr  # noqa: E402

NAME = "agents-md"
MESSAGES = {"none": "agents_md.none", "absent": "agents_md.absent", "outside": "agents_md.outside", "not_file": "agents_md.not_file",
            "empty": "agents_md.empty", "link_absent": "agents_md.link_absent", "link_not_symlink": "agents_md.link_not_symlink",
            "link_wrong_target": "agents_md.link_wrong_target", "no_src": "agents_md.no_src", "unreadable": "agents_md.unreadable"}


def _is_repo(path):
    return os.path.isdir(path) and init_templates._git(path, "rev-parse", "--git-dir", check=False)[0] == 0


def check(ctx):
    src = target.path(ctx.ws)
    if not _is_repo(src):
        return init.Status("conflict", tr("agents_md.no_src", src=src))
    state, code, fp = agents_md.inspect(src)
    if state == "done" and code != "ok":
        return init.Status("done", tr(MESSAGES[code], src=src))
    if state == "done":
        return init.Status("done", tr("agents_md.done", fingerprint=fp[:19]), fingerprint=fp)
    return init.Status(state, tr(MESSAGES[code], src=src) + (tr("agents_md.pr_hint") if state == "missing" else ""))


def _no_apply(ctx):
    raise init.InitError(tr("agents_md.no_apply"))


def agents_md_items():
    return [init.Item(NAME, init_contract.REQUIRED_ITEMS[NAME], check, tr("agents_md.question"), _no_apply, manual_only=True)]
