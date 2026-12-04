#!/usr/bin/env python3
"""檢出目標提交並執行驗收。"""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[2]


def run_command(cmd):
    env = os.environ.copy()
    if cmd[0] == "gh":
        if not env.get("GH_TOKEN"):
            raise ValueError("驗收 PR 須透過 GH_TOKEN 指定帳號")
    else:
        env.pop("GH_TOKEN", None)
        env.pop("GITHUB_TOKEN", None)
    return subprocess.run(
        cmd, cwd=ROOT, env=env, capture_output=True, text=True,
        encoding="utf-8", errors="replace", check=False,
    )


def require(run, cmd, error):
    result = run(cmd)
    if result.returncode:
        raise ValueError(error)
    return result.stdout.strip()


def checkout(args, run):
    if require(run, ["git", "status", "--porcelain"], "無法確認工作樹狀態"):
        raise ValueError("工作樹含有未提交或未追蹤檔案")

    if args.pr is None:
        target = require(
            run, ["git", "rev-parse", "--verify", f"refs/heads/{args.branch}^{{commit}}"],
            "無法解析本機分支",
        )
        base = "origin/agent"
    else:
        metadata = json.loads(require(
            run, ["gh", "pr", "view", str(args.pr), "--json", "headRefOid,baseRefName"],  # GH_TOKEN
            "無法讀取 PR",
        ))
        if not isinstance(metadata, dict) or not all(
            isinstance(metadata.get(key), str) and metadata[key]
            for key in ("headRefOid", "baseRefName")
        ):
            raise ValueError("PR 資訊缺少目標提交或基底分支")
        target = metadata["headRefOid"]
        base = f"origin/{metadata['baseRefName']}"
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
    return args.base or base


def main(argv=None, *, run=run_command):
    parser = argparse.ArgumentParser(description=__doc__)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--pr", type=int, help="origin 的 PR 編號")
    target.add_argument("--branch", help="本機分支名稱")
    parser.add_argument("--base", help="提交掃描的基底 ref")
    args = parser.parse_args(argv)
    if args.pr is not None and args.pr <= 0:
        parser.error("PR 編號須為正整數")
    try:
        checkout(args, run)
    except json.JSONDecodeError:
        print("驗收不通過：無法解析 PR 資訊")
        return 1
    except (ValueError, OSError) as exc:
        print(f"驗收不通過：{exc}" if isinstance(exc, ValueError) else "驗收不通過：無法執行檢出指令")
        return 1
    print("已確認檢出的 HEAD 與目標一致")
    return 0


if __name__ == "__main__":
    sys.exit(main())
