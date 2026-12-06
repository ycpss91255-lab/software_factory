#!/usr/bin/env python3
"""init puts the two skills into the target repo (#388, revised by the owner on #382). Skills are no longer installed under ~/.claude/skills:
the skill files live in .agents/skills/<name>/ of the repo (the location shared across agents) and .claude/skills is one relative
symlink to ../.agents/skills, so Claude Code loads them from the repo root and every worktree carries its own version.

  - Target is software_factory itself (it contains herdr-tracks/VERSION): nothing is written; this tool only reports problems with
    the committed layout (skill_links.check_repo_links).
  - Any other target: the skill directories .agents/skills/<name>/ of this clone are copied to .agents/skills/<name>/ of the target,
    and .claude/skills -> ../.agents/skills is created when it does not exist (an existing .claude/skills is never touched; it is
    reported as a conflict). Read-only by default (dry-run); only --apply writes. Only missing files are written (file mode kept);
    an existing file is never overwritten, a differing one is listed for the user to decide. When the target is on its default branch,
    a separate worktree and branch (default chore/herdr-tracks-skills, at <ws>/worktree/init/<slug>/) is created and written to;
    on a work branch it writes in place. A --branch equal to the default branch is refused.
    No commit, no push, no PR: the next step is printed and the change goes in by PR.

Usage: init_skills.py --target <repo directory (usually <ws>/src)> [--apply] [--branch NAME] [--base DEFAULT_BRANCH] [--json]
Exit codes: 0 success (including dry-run); 1 the target is software_factory and its skill layout is wrong; 2 error (stderr).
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
SKILLS_SRC = os.path.abspath(os.path.join(HERE, "..", "..", ".agents", "skills"))
DEFAULT_BRANCH_NAME = "chore/herdr-tracks-skills"
DEST = skill_links.SOURCE_DIR


class InitError(Exception):
    pass


def _git(repo, *args, check=True):
    try:
        return init_templates._git(repo, *args, check=check)
    except init_templates.InitError as e:
        raise InitError(str(e))


def is_sf(target):
    """software_factory itself: the skill files are already committed there, so nothing is copied."""
    return os.path.isfile(os.path.join(target, "herdr-tracks", "VERSION"))


def link_state(root):
    """.claude/skills in root: ok (relative link to ../.agents/skills), missing, or conflict (anything else; never touched)."""
    p = os.path.join(root, skill_links.LINK)
    if not os.path.lexists(p):
        return "missing"
    if os.path.islink(p) and os.readlink(p) == skill_links.LINK_TARGET:
        return "ok"
    return "conflict"


def _write_link(root, plan):
    if plan["link"] != "missing":
        return
    p = os.path.join(root, skill_links.LINK)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    os.symlink(skill_links.LINK_TARGET, p)
    plan["link"] = "created"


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
            "worktree": None, "files": classify(src, target), "link": link_state(target), "problems": []}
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
        plan["link"] = link_state(wt)
    _write_missing(src, plan["worktree"], plan["files"])
    _write_link(plan["worktree"], plan)
    plan["applied"] = True
    plan["next_steps"] = tr("skills_init.next_steps", wt=plan["worktree"], branch=plan["branch"])
    return plan


ICON = {"missing": "+", "created": "+", "identical": "=", "differs": "!"}
LABEL_KEY = {"missing": "skills_init.label_missing", "created": "skills_init.label_created",
             "identical": "skills_init.label_identical", "differs": "skills_init.label_differs"}
LINK_ICON = {"missing": "+", "created": "+", "ok": "=", "conflict": "!"}
LINK_KEY = {"missing": "skills_init.link_missing", "created": "skills_init.label_created",
            "ok": "skills_init.link_ok", "conflict": "skills_init.link_conflict"}


def render(plan):
    if plan["sf"]:
        lines = [tr("skills_init.sf", target=plan["target"])]
        lines += [f"! {p}" for p in plan["problems"]] or [tr("skills_init.sf_ok")]
        return "\n".join(lines)
    lines = [tr("skills_init.target", target=plan["target"], default=plan["default_branch"])]
    for it in plan["files"]:
        lines.append(f"{ICON[it['status']]} .agents/skills/{it['path']}  {tr(LABEL_KEY[it['status']])}")
    lines.append(f"{LINK_ICON[plan['link']]} .claude/skills -> ../.agents/skills  {tr(LINK_KEY[plan['link']])}")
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
