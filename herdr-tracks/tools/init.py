#!/usr/bin/env python3
"""init 框架（#250）：項目註冊表、dry-run 預設、同意才寫、冪等、<ws>/.herdr-tracks/init.json 標記。

骨架：介面已定，行為尚未實作（由後續 commit 以先紅後綠補上）。
"""
import dataclasses
import os
import sys
from typing import Callable, Optional

HERE = os.path.dirname(os.path.abspath(__file__))
STATES = ("done", "missing", "conflict")


class InitError(Exception):
    pass


class ConsentRequired(InitError):
    pass


class UnsafeLocation(InitError):
    pass


@dataclasses.dataclass
class Status:
    state: str
    detail: str = ""
    diff: str = ""


@dataclasses.dataclass
class Item:
    name: str
    version: int
    check: Callable
    question: str
    apply: Callable
    writes_repo: bool = False


def register(item, registry=None):
    raise NotImplementedError


def items(registry=None):
    raise NotImplementedError


def skill_version():
    raise NotImplementedError


def compare_versions(a, b):
    raise NotImplementedError


def ensure_outside_git(path):
    raise NotImplementedError


def marker_path(ws):
    return os.path.join(ws, ".herdr-tracks", "init.json")


def load_marker(ws):
    raise NotImplementedError


def run(ws, dry_run=True, consent=None, registry=None, home=None, options=None, only=None):
    raise NotImplementedError


def main(argv=None):
    raise NotImplementedError


if __name__ == "__main__":
    sys.exit(main())
