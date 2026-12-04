"""Target repo's AGENTS.md as the source of the repo's principles (#333). Read-only; writes nothing.

Layout convention: a single <ws>/src/AGENTS.md, with <ws>/src/CLAUDE.md as a symbolic link to it.
inspect(src) is shared by the init item agents-md (init/init_agents_md.py) and the use preflight (use/use_check.py),
so both sides judge the file with the same rules and the same fingerprint.
"""


def inspect(src):
    """Returns (state, code, fingerprint); state is done, missing or conflict."""
    raise NotImplementedError


def fingerprint(path):
    raise NotImplementedError
