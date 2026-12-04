"""init item agents-md (#333): the target repo has src/AGENTS.md (principles / contract), with CLAUDE.md as a symbolic link to it.

init never writes into the repo: a missing file is reported as missing with a hint to add it by PR (the item is manual_only).
"""
NAME = "agents-md"


def check(ctx):
    raise NotImplementedError


def agents_md_items():
    raise NotImplementedError
