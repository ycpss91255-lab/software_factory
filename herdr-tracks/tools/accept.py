#!/usr/bin/env python3
"""檢出目標提交並執行驗收。"""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys


def run_command(cmd):
    return subprocess.run(
        cmd,
        cwd=Path(__file__).resolve().parents[2],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def require(run, cmd, error):
    result = run(cmd)
    if result.returncode:
        raise ValueError(error)
    return result.stdout.strip()


def checkout(args, run):
    base = args.base or "origin/agent"
    if args.pr is None:
        target = require(
            run, ["git", "rev-parse", "--verify", f"refs/heads/{args.branch}^{{commit}}"],
            "無法解析本機分支",
        )
    else:
        if not os.environ.get("GH_TOKEN") and run is run_command:
            raise ValueError("驗收 PR 須透過 GH_TOKEN 指定帳號")
        metadata = json.loads(require(
            run, ["gh", "pr", "view", str(args.pr), "--json", "headRefOid,baseRefName"],  # GH_TOKEN
            "無法讀取 PR",
        ))
        target = metadata["headRefOid"]
        base = args.base or f"origin/{metadata['baseRefName']}"
        require(run, ["git", "fetch", "origin", f"refs/pull/{args.pr}/head"], "無法取得 PR 提交")
        fetched = require(run, ["git", "rev-parse", "--verify", "FETCH_HEAD"], "無法解析 PR 提交")
        if fetched != target:
            raise ValueError("PR 提交已變更，請重新驗收")
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", target):
        raise ValueError("目標提交格式錯誤")
    require(run, ["git", "switch", "--detach", target], "無法檢出目標提交")
    head = require(run, ["git", "rev-parse", "--verify", "HEAD"], "無法讀取 HEAD")
    if head != target:
        raise ValueError("HEAD 與目標提交不符")
    if require(run, ["git", "status", "--porcelain"], "無法確認工作樹狀態"):
        raise ValueError("工作樹含有未提交或未追蹤檔案")
    return base


def main(argv=None, *, run=run_command):
    parser = argparse.ArgumentParser(description=__doc__)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--pr", type=int, help="origin 的 PR 編號")
    target.add_argument("--branch", help="本機分支名稱")
    parser.add_argument("--base", help="供提交掃描比較的基底 ref")
    args = parser.parse_args(argv)
    try:
        checkout(args, run)
    except (ValueError, OSError, KeyError) as exc:
        print(f"驗收不通過：{exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
