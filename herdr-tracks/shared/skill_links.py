#!/usr/bin/env python3
"""Skills live in the repo (#388): software_factory commits .claude/skills/<name> as relative symlinks to herdr-tracks/skills/<name>.
Claude Code loads project skills from .claude/skills at the repo root (worktrees carry the committed links), but personal skills
(~/.claude/skills, or $CLAUDE_CONFIG_DIR/skills) take precedence, so a leftover global copy with the same name hides the branch version.
Read-only; writes nothing."""
import os

SKILLS = ("tdd-workflow", "tdd-workflow-init")
LINK_DIR = os.path.join(".claude", "skills")
SOURCE_DIR = os.path.join("herdr-tracks", "skills")


def _inside(path, root):
    return os.path.commonpath([path, root]) == root


def check_repo_links(root):
    """Problems with root/.claude/skills/<name>: each must be a relative symlink that resolves, inside root, to
    root/herdr-tracks/skills/<name> with a SKILL.md. Returns a list of problem strings (empty = OK)."""
    root = os.path.realpath(root)
    out = []
    for n in SKILLS:
        link = os.path.join(root, LINK_DIR, n)
        want = os.path.join(root, SOURCE_DIR, n)
        if not os.path.islink(link):
            out.append(f"{LINK_DIR}/{n}: " + ("not a symlink" if os.path.lexists(link) else "missing"))
            continue
        target = os.readlink(link)
        real = os.path.realpath(link)
        if os.path.isabs(target):
            out.append(f"{LINK_DIR}/{n}: absolute target {target!r}; use a relative link")
        elif not _inside(real, root):
            out.append(f"{LINK_DIR}/{n}: points outside the repo ({target!r})")
        elif real != os.path.realpath(want):
            out.append(f"{LINK_DIR}/{n}: points to {target!r}, expected {SOURCE_DIR}/{n}")
        elif not os.path.isfile(os.path.join(real, "SKILL.md")):
            out.append(f"{LINK_DIR}/{n}: target has no SKILL.md")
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
