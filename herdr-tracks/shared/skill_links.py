#!/usr/bin/env python3
"""Skills live in the repo (#388): software_factory commits .claude/skills/<name> as relative symlinks to herdr-tracks/skills/<name>.
Read-only; writes nothing."""

SKILLS = ("tdd-workflow", "tdd-workflow-init")


def check_repo_links(root):
    return []
