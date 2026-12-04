#!/usr/bin/env python3
"""Interface skeleton for init_launch (#292); the behavior arrives in the green commit."""


class LaunchError(Exception):
    pass


def build_command(ws, config=None, clone=None):
    raise NotImplementedError


def main(argv=None, run=None, env=None, out=None, err=None):
    raise NotImplementedError


if __name__ == "__main__":
    raise SystemExit(main())
