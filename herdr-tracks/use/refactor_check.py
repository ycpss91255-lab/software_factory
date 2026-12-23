#!/usr/bin/env python3
__doc__ = """檢查 REFACTOR commit 沒有修改測試檔（#120）。唯讀：只呼叫 git log／git show。

三種 commit：
- RED：`test(<scope>): red — ...`
- GREEN：`feat`／`fix` 等讓測試通過的最小實作
- REFACTOR：主旨含「（REFACTOR）」；不得改變行為，也不得新增或修改測試的斷言，
  因此一個 REFACTOR commit 不得動到任何測試檔。

用法：refactor_check.py [--repo <目錄>] <base>..<head>    有違規結束碼 1，否則 0
"""
import argparse
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shared"))
import bounded_run  # noqa: E402

import path_rules  # noqa: E402


def classify(subject):
    if "（REFACTOR）" in subject:
        return "refactor"
    if re.match(r"^test(\([^)]*\))?:\s*red\b", subject):
        return "red"
    if re.match(r"^(feat|fix)(\([^)]*\))?:", subject):
        return "green"
    return None


def is_test_path(path, cfg=None):
    return path_rules.is_test_path(path, cfg, refactor=True)


def _git(repo, *args):
    return bounded_run.run(["git", "-C", repo, *args], capture_output=True, text=True, check=True).stdout


def check_range(repo, rng, cfg=None):
    if cfg is None:
        cfg = path_rules.configured_paths()
    violations = []
    for line in _git(repo, "log", "--format=%H%x1f%s", rng).splitlines():
        sha, _, subject = line.partition("\x1f")
        if classify(subject) != "refactor":
            continue
        files = _git(repo, "show", "--format=", "--name-only", "--no-renames", "-z", sha).split("\0")
        touched = sorted(f for f in files if f and is_test_path(f, cfg))
        if touched:
            violations.append({"sha": sha, "subject": subject, "files": touched})
    return violations


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("range", help="<base>..<head>")
    ap.add_argument("--repo", default=os.getcwd())
    a = ap.parse_args(argv)
    try:
        cfg = path_rules.configured_paths()
    except OSError as exc:
        print(f"無法讀取 HERDR_TRACKS_CONFIG 指定的設定檔：{exc.strerror}", file=sys.stderr)
        return 2
    bad = check_range(a.repo, a.range, cfg)
    for v in bad:
        print(f"✗ {v['sha'][:7]} {v['subject']}\n    REFACTOR commit 不得修改測試：{', '.join(v['files'])}")
    if not bad:
        print("✓ 所有 REFACTOR commit 都沒有修改測試檔")
    return 1 if bad else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except bounded_run.CommandTimeout as e:
        sys.exit(str(e))
