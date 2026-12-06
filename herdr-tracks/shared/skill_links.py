#!/usr/bin/env python3
"""Skills live in the repo (#388, revised by the owner on #382): the skill files are in .agents/skills/<name>/ (the location shared
across agents), and .claude/skills is one committed relative symlink to ../.agents/skills so Claude Code finds them.
Claude Code loads project skills from .claude/skills at the repo root (worktrees carry the committed files), but personal skills
(~/.claude/skills, or $CLAUDE_CONFIG_DIR/skills) take precedence, so a leftover global copy with the same name hides the branch version.
Read-only; writes nothing."""
import os

SKILLS = ("tdd-workflow", "tdd-workflow-init")
SOURCE_DIR = os.path.join(".agents", "skills")
LINK = os.path.join(".claude", "skills")
LINK_TARGET = os.path.join("..", ".agents", "skills")     # relative to .claude/


def _inside(path, root):
    return os.path.commonpath([path, root]) == root


def check_repo_links(root):
    """Problems with the repo layout under root: each .agents/skills/<name> must be a real directory with a SKILL.md, and
    .claude/skills must be a relative symlink that resolves, inside root, to root/.agents/skills. Returns problem strings (empty = OK)."""
    root = os.path.realpath(root)
    out = []
    for n in SKILLS:
        d = os.path.join(root, SOURCE_DIR, n)
        if os.path.islink(d) or not os.path.isfile(os.path.join(d, "SKILL.md")):
            out.append(f"{SOURCE_DIR}/{n}: " + ("is a symlink; the skill files must live here" if os.path.islink(d)
                                                else "missing or has no SKILL.md"))
    link = os.path.join(root, LINK)
    if not os.path.islink(link):
        out.append(f"{LINK}: " + ("not a symlink (must link to ../.agents/skills)" if os.path.lexists(link) else "missing"))
        return out
    target = os.readlink(link)
    real = os.path.realpath(link)
    if os.path.isabs(target):
        out.append(f"{LINK}: absolute target {target!r}; use the relative link {LINK_TARGET!r}")
    elif not _inside(real, root):
        out.append(f"{LINK}: points outside the repo ({target!r})")
    elif real != os.path.realpath(os.path.join(root, SOURCE_DIR)):
        out.append(f"{LINK}: points to {target!r}, expected {LINK_TARGET!r}")
    return out


def personal_skills_dir(home, env=None):
    """Where Claude Code loads personal skills from: $CLAUDE_CONFIG_DIR/skills when set, otherwise <home>/.claude/skills."""
    env = os.environ if env is None else env
    base = env.get("CLAUDE_CONFIG_DIR") or os.path.join(home, ".claude")
    return os.path.join(base, "skills")


def global_conflicts(home, env=None):
    """Personal skill entries with the same name as a repo skill (broken symlinks count). Returns the paths."""
    d = personal_skills_dir(home, env)
    return [os.path.join(d, n) for n in SKILLS if os.path.lexists(os.path.join(d, n))]
