#!/usr/bin/env python3
"""init puts the two skills into the target repo (#388). Skills are no longer installed under ~/.claude/skills: Claude Code loads
project skills from .claude/skills at the repo root, and worktrees carry the committed files, so the repo is the single source.

  - Target is software_factory itself (it contains herdr-tracks/skills): nothing is written; the repo commits .claude/skills/<name>
    as relative symlinks to herdr-tracks/skills/<name>, and this tool only reports problems with those links.
  - Any other target: the skill directories herdr-tracks/skills/<name>/ of this clone are copied to .claude/skills/<name>/ of the target.
    Read-only by default (dry-run); only --apply writes. Only missing files are written (file mode kept); an existing file is never
    overwritten, a differing one is listed for the user to decide. When the target is on its default branch, a separate worktree and
    branch (default chore/herdr-tracks-skills, at <ws>/worktree/init/<slug>/) is created and written to; on a work branch it writes in place.
    A --branch equal to the default branch is refused. No commit, no push, no PR: the next step is printed and the change goes in by PR.

Usage: init_skills.py --target <repo directory (usually <ws>/src)> [--apply] [--branch NAME] [--base DEFAULT_BRANCH] [--json]
Exit codes: 0 success (including dry-run); 1 the target is software_factory and its .claude/skills links are wrong; 2 error (stderr).
"""
import argparse
import json
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # python -I does not include the script directory
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shared"))  # shared code (#287)
import init_templates  # noqa: E402
import skill_links  # noqa: E402
import wtlayout  # noqa: E402
from init_i18n import tr  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
SKILLS_SRC = os.path.abspath(os.path.join(HERE, "..", "skills"))
DEFAULT_BRANCH_NAME = "chore/herdr-tracks-skills"
DEST = os.path.join(".claude", "skills")


class InitError(Exception):
    pass


def _git(repo, *args, check=True):
    try:
        return init_templates._git(repo, *args, check=check)
    except init_templates.InitError as e:
        raise InitError(str(e))


def is_sf(target):
    """software_factory itself: the skill source lives in the repo, so the committed symlinks are used instead of copies."""
    return os.path.isdir(os.path.join(target, skill_links.SOURCE_DIR))


def skill_files(src=SKILLS_SRC):
    out = []
    for n in skill_links.SKILLS:
        out += [f"{n}/{rel}" for rel in init_templates.template_files(os.path.join(src, n))]
    return out


def classify(src, dest_root):
    """State of each skill file under dest_root/.claude/skills: missing, identical or differs. Writes nothing."""
    items = []
    for rel in skill_files(src):
        dest = os.path.join(dest_root, DEST, rel)
        if not os.path.lexists(dest):
            items.append({"path": rel, "status": "missing"})
            continue
        with open(os.path.join(src, rel), "rb") as a:
            want = a.read()
        try:
            with open(dest, "rb") as b:
                have = b.read()
        except OSError:
            have = None
        items.append({"path": rel, "status": "identical" if have == want else "differs"})
    return items


def _write_missing(src, dest_root, items):
    for it in items:
        if it["status"] != "missing":
            continue
        source, dest = os.path.join(src, it["path"]), os.path.join(dest_root, DEST, it["path"])
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(source, "rb") as f, open(dest, "xb") as out:   # "x": never overwrites
            shutil.copyfileobj(f, out)
        shutil.copymode(source, dest)                             # keeps the executable bit (templates/commit-msg.sh)
        it["status"] = "created"


def run(target, apply=False, branch=None, base=None, src=None):
    target = os.path.abspath(target)
    if _git(target, "rev-parse", "--git-dir", check=False)[0] != 0:
        raise InitError(tr("skills_init.not_repo", target=target))
    if is_sf(target):
        return {"applied": False, "sf": True, "target": target, "files": [], "problems": skill_links.check_repo_links(target)}
    src = os.path.abspath(src or SKILLS_SRC)
    if not all(os.path.isfile(os.path.join(src, n, "SKILL.md")) for n in skill_links.SKILLS):
        raise InitError(tr("skills_init.no_source", src=src))
    try:
        default = init_templates.default_branch(target, base)
    except init_templates.InitError as e:
        raise InitError(str(e))
    _, current = _git(target, "symbolic-ref", "--short", "-q", "HEAD", check=False)
    name = branch or DEFAULT_BRANCH_NAME
    if apply and name == default:
        raise InitError(tr("skills_init.default_branch", default=default))
    plan = {"applied": False, "sf": False, "target": target, "default_branch": default, "branch": current or name,
            "worktree": None, "files": classify(src, target), "problems": []}
    if not apply:
        return plan
    if current and current != default:   # already on a work branch: write in place
        plan["branch"], plan["worktree"] = current, target
    else:
        if _git(target, "show-ref", "--verify", "--quiet", f"refs/heads/{name}", check=False)[0] == 0:
            raise InitError(tr("skills_init.branch_exists", name=name))
        try:
            wt = wtlayout.new_path(os.path.dirname(target), name, issue="init")
        except ValueError as e:
            raise InitError(str(e))
        if os.path.exists(wt):
            raise InitError(tr("skills_init.wt_exists", wt=wt))
        os.makedirs(os.path.dirname(wt), exist_ok=True)
        _git(target, "worktree", "add", "-q", "-b", name, wt, default)
        plan["branch"], plan["worktree"] = name, wt
        plan["files"] = classify(src, wt)
    _write_missing(src, plan["worktree"], plan["files"])
    plan["applied"] = True
    plan["next_steps"] = tr("skills_init.next_steps", wt=plan["worktree"], branch=plan["branch"])
    return plan


ICON = {"missing": "+", "created": "+", "identical": "=", "differs": "!"}
LABEL_KEY = {"missing": "skills_init.label_missing", "created": "skills_init.label_created",
             "identical": "skills_init.label_identical", "differs": "skills_init.label_differs"}


def render(plan):
    if plan["sf"]:
        lines = [tr("skills_init.sf", target=plan["target"])]
        lines += [f"! {p}" for p in plan["problems"]] or [tr("skills_init.sf_ok")]
        return "\n".join(lines)
    lines = [tr("skills_init.target", target=plan["target"], default=plan["default_branch"])]
    for it in plan["files"]:
        lines.append(f"{ICON[it['status']]} .claude/skills/{it['path']}  {tr(LABEL_KEY[it['status']])}")
    if plan["applied"]:
        lines.append(tr("skills_init.location", worktree=plan["worktree"], branch=plan["branch"]))
        lines.append(plan["next_steps"])
    else:
        lines.append(tr("skills_init.dry_run"))
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=tr("skills_init.description"))
    ap.add_argument("--target", required=True, help=tr("skills_init.help_target"))
    ap.add_argument("--apply", action="store_true", help=tr("skills_init.help_apply"))
    ap.add_argument("--branch", help=tr("skills_init.help_branch", default=DEFAULT_BRANCH_NAME))
    ap.add_argument("--base", help=tr("skills_init.help_base"))
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    try:
        plan = run(a.target, a.apply, a.branch, a.base)
    except InitError as e:
        print(f"init_skills: {e}", file=sys.stderr)
        return 2
    print(json.dumps(plan, ensure_ascii=False) if a.json else render(plan))
    return 1 if plan["sf"] and plan["problems"] else 0


if __name__ == "__main__":
    sys.exit(main())
