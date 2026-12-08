#!/usr/bin/env python3
import os
import shlex

SKILLS = ("tdd-workflow", "tdd-workflow-init")
SOURCE_DIR = os.path.join(".agents", "skills")
LINK = os.path.join(".claude", "skills")
LINK_TARGET = os.path.join("..", ".agents", "skills")


def _inside(path, root):
    return os.path.commonpath([path, root]) == root


def check_repo_links(root):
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
    env = os.environ if env is None else env
    base = env.get("CLAUDE_CONFIG_DIR") or os.path.join(home, ".claude")
    return os.path.join(base, "skills")


def global_conflicts(home, env=None):
    d = personal_skills_dir(home, env)
    return [os.path.join(d, n) for n in SKILLS if os.path.lexists(os.path.join(d, n))]


def quote_path(path):
    if path.startswith("~/"):
        return "~/" + shlex.quote(path[2:])
    return shlex.quote(path)
