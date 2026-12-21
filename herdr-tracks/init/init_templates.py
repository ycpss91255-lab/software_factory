#!/usr/bin/env python3
import argparse
import difflib
import hashlib
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shared"))
import wtlayout  # noqa: E402
from init_i18n import tr  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_TEMPLATES = os.path.join(HERE, "..", "..", "skills", "tdd-workflow-init", "templates", "github")
DEFAULT_BRANCH_NAME = "chore/herdr-tracks-templates"


class InitError(Exception):
    pass


def _git(repo, *args, check=True):
    p = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True)
    if check and p.returncode != 0:
        raise InitError(tr("templates.git_failed", cmd=' '.join(args[:2]), error=(p.stderr or p.stdout).strip()[:200]))
    return p.returncode, p.stdout.strip()


def default_branch(repo, base=None):
    if base:
        return base
    rc, out = _git(repo, "symbolic-ref", "--short", "refs/remotes/origin/HEAD", check=False)
    if rc != 0 or not out:
        raise InitError(tr("templates.no_default_branch"))
    return out.split("/", 1)[1] if "/" in out else out


def template_files(src):
    out = []
    for root, _, names in os.walk(src):
        for n in names:
            out.append(os.path.relpath(os.path.join(root, n), src).replace(os.sep, "/"))
    return sorted(out)


RELEASE_HASHES = {
    "ISSUE_TEMPLATE/01-feature.yml": [
        "1b562d7da648a06634a6241033bbf8ddeac62b67b90c664fe80681702c03ac2d",
        "835a68cf660f12c3deb2cebb2222bc9331e6b35c0ef07d809c0931ede854ab99"
    ],
    "ISSUE_TEMPLATE/02-bug.yml": [
        "1dc6ff64d29f5c95c3bfe3d364a7f7a342320294fd919d2c3b7efeadb9566d27",
        "0109577fb061722b72235e596094598e0357e11b4c4d3bbec215d667a26418ff",
        "2df6171a61c8946b3e4e58c4f6c11d57aff5ff46492af791b3345d852b33e5aa"
    ],
    "ISSUE_TEMPLATE/03-research.yml": [
        "875df44b2054fa1574e2a370c08644f5a0177abee803fe59507aa6fa408d475a",
        "e813bdb34ea7bbc61958cfd509bfe9151130ac160e17b2ff36507fec24e10d30"
    ],
    "ISSUE_TEMPLATE/config.yml": [
        "2edd0ffececc01863e2ca3b4c86e9b45a0d7e68963397ab7d9e2c9b345253532",
        "b07ff5696886124a13d36a1c388e87006d59de2ddb685a335196b310557d2206",
        "db72a97d377570da67fa810aa43cd5009beeb40e13d92aef84251a8663c4f6c7"
    ],
    "pull_request_template.md": [
        "6021239738531c6c61627642f9a2d4e17c6ef944516ff7a848ef46e315086250"
    ]
}


def digest(text):
    return hashlib.sha256(text.encode("utf-8", "surrogateescape")).hexdigest()


def classify(src, dest_root, installed=None):
    items = []
    for rel in template_files(src):
        with open(os.path.join(src, rel), encoding="utf-8") as f:
            want = f.read()
        item = {"path": rel}
        if installed is not None:
            item["content"] = want
        items.append(item)
        dest = os.path.join(dest_root, ".github", rel)
        if not os.path.exists(dest):
            item["status"] = "missing"
            continue
        with open(dest, encoding="utf-8", errors="surrogateescape",
                  newline=None if installed is None else "") as f:
            have = f.read()
        if have == want:
            item["status"] = "identical"
        elif installed is not None and digest(have) in (
                [installed[rel]] if rel in installed else RELEASE_HASHES.get(rel, ())):
            item["status"] = "upgrade"
        else:
            have = have.encode("utf-8", "surrogateescape").decode("utf-8", "replace")
            diff = "".join(difflib.unified_diff(have.splitlines(True), want.splitlines(True),
                                                tr("templates.diff_target", path=rel), tr("templates.diff_template", path=rel)))
            item.update(status="differs", diff=diff)
    return items


def _write_missing(src, dest_root, items):
    for it in items:
        if it["status"] != "missing":
            continue
        dest = os.path.join(dest_root, ".github", it["path"])
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(os.path.join(src, it["path"]), encoding="utf-8") as f, open(dest, "x", encoding="utf-8") as out:
            out.write(f.read())
        it["status"] = "created"


def next_steps(wt, branch):
    return tr("templates.next_steps", wt=wt, branch=branch)


def run(target, apply=False, branch=None, templates=None, base=None):
    target = os.path.abspath(target)
    rc, _ = _git(target, "rev-parse", "--git-dir", check=False)
    if rc != 0:
        raise InitError(tr("templates.not_repo", target=target))
    src = os.path.abspath(templates or DEFAULT_TEMPLATES)
    if not os.path.isdir(src):
        raise InitError(tr("templates.no_source", src=src))
    default = default_branch(target, base)
    _, current = _git(target, "symbolic-ref", "--short", "-q", "HEAD", check=False)
    name = branch or DEFAULT_BRANCH_NAME
    if apply and name == default:
        raise InitError(tr("templates.default_branch", default=default))
    plan = {"applied": False, "target": target, "default_branch": default, "branch": current or name,
            "worktree": None, "files": classify(src, target)}
    if not apply:
        return plan
    if current and current != default:
        plan["branch"], plan["worktree"] = current, target
    else:
        if _git(target, "show-ref", "--verify", "--quiet", f"refs/heads/{name}", check=False)[0] == 0:
            raise InitError(tr("templates.branch_exists", name=name))
        try:
            wt = wtlayout.new_path(os.path.abspath(os.path.dirname(target)), name, issue="init")
        except ValueError as e:
            raise InitError(str(e))
        if os.path.exists(wt):
            raise InitError(tr("templates.wt_exists", wt=wt))
        os.makedirs(os.path.dirname(wt), exist_ok=True)
        _git(target, "worktree", "add", "-q", "-b", name, wt, default)
        plan["branch"], plan["worktree"] = name, wt
        plan["files"] = classify(src, wt)
    _write_missing(src, plan["worktree"], plan["files"])
    plan["applied"] = True
    plan["next_steps"] = next_steps(plan["worktree"], plan["branch"])
    return plan


ICON = {"missing": "+", "created": "+", "identical": "=", "differs": "!"}
LABEL_KEY = {"missing": "templates.label_missing", "created": "templates.label_created", "identical": "templates.label_identical",
             "differs": "templates.label_differs"}


def render(plan):
    lines = [tr("templates.target", target=plan['target'], default=plan['default_branch'])]
    for it in plan["files"]:
        lines.append(f"{ICON[it['status']]} .github/{it['path']}  {tr(LABEL_KEY[it['status']])}")
        if it.get("diff"):
            lines.append(it["diff"].rstrip("\n"))
    if plan["applied"]:
        lines.append(tr("templates.location", worktree=plan['worktree'], branch=plan['branch']))
        lines.append(plan["next_steps"])
    else:
        lines.append(tr("templates.dry_run"))
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=tr("templates.description"))
    ap.add_argument("--target", required=True, help=tr("templates.help_target"))
    ap.add_argument("--apply", action="store_true", help=tr("templates.help_apply"))
    ap.add_argument("--branch", help=tr("templates.help_branch", default=DEFAULT_BRANCH_NAME))
    ap.add_argument("--templates", help=tr("templates.help_templates"))
    ap.add_argument("--base", help=tr("templates.help_base"))
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    try:
        plan = run(a.target, a.apply, a.branch, a.templates, a.base)
    except InitError as e:
        print(f"init_templates: {e}", file=sys.stderr)
        return 2
    print(json.dumps(plan, ensure_ascii=False) if a.json else render(plan))
    return 0


if __name__ == "__main__":
    sys.exit(main())
