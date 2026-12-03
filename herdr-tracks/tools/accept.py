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
sys.path.insert(0, str(ROOT / "herdr-tracks" / "gates"))
from pr_gates import PRIVACY  # noqa: E402


def run_command(cmd):
    env = os.environ.copy()
    if cmd[0] != "gh":
        env.pop("GH_TOKEN", None)
        env.pop("GITHUB_TOKEN", None)
    return subprocess.run(
        cmd,
        cwd=ROOT,
        env=env,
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


def run_checks(run, base):
    python = [sys.executable, "-I"]
    unittest = [*python, "-m", "unittest", "discover", "-s"]
    tests = [*unittest, "herdr-tracks/tests"]
    commits = f"{base}..HEAD"
    checks = (
        ("全部測試", [tests, [*unittest, "worktree-tools/tests"]], None),
        ("隱私掃描", [[*tests, "-p", "test_privacy.py"]], None),
        ("ghscan", [[*python, "herdr-tracks/tools/ghscan.py"]], None),
        ("提交作者使用 noreply", [["git", "log", "--format=%ae", commits, "--"]],
         lambda output: all(re.fullmatch(r"[^@\s]+@users\.noreply\.github\.com", email)
                            for email in output.splitlines())),
        ("無追蹤的 .pyc", [["git", "ls-files", "--", ":(glob)**/*.pyc"]], lambda output: not output),
        ("提交訊息無個資字串", [["git", "log", "--format=%B", commits, "--"]],
         lambda output: not any(pattern.search(output) for pattern in PRIVACY.values())),
    )
    all_passed = True
    for name, commands, validate in checks:
        passed = True
        for cmd in commands:
            try:
                result = run(cmd)
                passed &= result.returncode == 0 and (validate is None or validate(result.stdout))
            except OSError:
                passed = False
        all_passed &= passed
        print(f"{'通過' if passed else '不通過'}：{name}")
    print("驗收通過" if all_passed else "驗收不通過")
    return 0 if all_passed else 1


def main(argv=None, *, run=run_command):
    parser = argparse.ArgumentParser(description=__doc__)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--pr", type=int, help="origin 的 PR 編號")
    target.add_argument("--branch", help="本機分支名稱")
    parser.add_argument("--base", help="供提交掃描比較的基底 ref")
    args = parser.parse_args(argv)
    try:
        base = checkout(args, run)
    except (ValueError, OSError, KeyError) as exc:
        print(f"驗收不通過：{exc}")
        return 1
    return run_checks(run, base)


if __name__ == "__main__":
    sys.exit(main())
