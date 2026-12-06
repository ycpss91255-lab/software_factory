#!/usr/bin/env python3
"""init creates the issue and PR templates in the target repo (#228). The template source is .agents/skills/tdd-workflow-init/templates/github/ (three YAML issue forms,
config.yml, pull_request_template.md); the destination is .github/ of the repo at <ws>/src.

Rules:
  - Read-only by default (dry-run): only lists the state of each file, writes nothing. Only --apply writes (equivalent to user consent).
  - Only missing files are written; an existing file is never overwritten, and a differing one is listed as a diff for the user to decide whether to merge.
  - The default branch is not changed: when the target is currently on the default branch, a separate worktree and branch (default chore/herdr-tracks-templates,
    located at <ws>/worktree/init/<slug>/; there is no issue, so the first level uses the purpose name init, #238) is created and written to; when already on a work branch, it writes in place. A --branch pointing at the default branch is always refused.
  - No commit, no push, no PR: after writing it only prints the next step, and the user (or a builder) submits it by PR.
  - Does not touch settings of the org or software_factory; these templates are only a deliverable of the skill.

Usage: init_templates.py --target <repo directory (usually <ws>/src)> [--apply] [--branch NAME]
                         [--templates SOURCE_DIR] [--base DEFAULT_BRANCH] [--json]
Exit codes: 0 success (including dry-run); 2 error (not a git repo, refusing to write to the default branch, branch already exists, ...); errors go to stderr.
"""
import argparse
import difflib
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # python -I does not include the script directory
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shared"))  # shared code (#287)
import wtlayout  # noqa: E402
from init_i18n import tr  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_TEMPLATES = os.path.join(HERE, "..", "..", ".agents", "skills", "tdd-workflow-init", "templates", "github")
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


def classify(src, dest_root):
    """Return the state of each template file: missing, identical, or differs (with a diff). Writes nothing."""
    items = []
    for rel in template_files(src):
        with open(os.path.join(src, rel), encoding="utf-8") as f:
            want = f.read()
        dest = os.path.join(dest_root, ".github", rel)
        if not os.path.exists(dest):
            items.append({"path": rel, "status": "missing"})
            continue
        with open(dest, encoding="utf-8", errors="replace") as f:
            have = f.read()
        if have == want:
            items.append({"path": rel, "status": "identical"})
        else:
            diff = "".join(difflib.unified_diff(have.splitlines(True), want.splitlines(True),
                                                tr("templates.diff_target", path=rel), tr("templates.diff_template", path=rel)))
            items.append({"path": rel, "status": "differs", "diff": diff})
    return items


def _write_missing(src, dest_root, items):
    for it in items:
        if it["status"] != "missing":
            continue
        dest = os.path.join(dest_root, ".github", it["path"])
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(os.path.join(src, it["path"]), encoding="utf-8") as f, open(dest, "x", encoding="utf-8") as out:
            out.write(f.read())   # "x": fails if the file already exists, never overwrites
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
    if current and current != default:   # already on a work branch: write in place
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
