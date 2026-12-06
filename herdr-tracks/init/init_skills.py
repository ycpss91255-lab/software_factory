#!/usr/bin/env python3
"""init puts the two skills into the target repo (#388): not implemented yet."""
import sys

DEFAULT_BRANCH_NAME = "chore/herdr-tracks-skills"


class InitError(Exception):
    pass


def run(target, apply=False, branch=None, base=None):
    return {"applied": False, "sf": False, "files": [], "problems": []}


def main(argv=None):
    return 0


if __name__ == "__main__":
    sys.exit(main())
