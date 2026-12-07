#!/usr/bin/env python3
__doc__ = """檢出目標提交並執行驗收。"""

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

NOREPLY = re.compile(r"[^@\s]+@users\.noreply\.github\.com")
COMMIT_PRIVACY = (
    *PRIVACY.values(),
    re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{8,}|github_pat_[A-Za-z0-9_]{8,})"),
)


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
    dirs = require(
        run, ["git", "rev-parse", "--path-format=absolute", "--git-dir", "--git-common-dir"],
        "無法辨識 Git 工作樹",
    ).splitlines()
    if len(dirs) != 2 or not all(Path(directory).is_absolute() for directory in dirs):
        raise ValueError("無法辨識 Git 工作樹")
    if Path(dirs[0]).resolve() == Path(dirs[1]).resolve():
        raise ValueError("不得在主工作樹執行驗收")

    if require(run, ["git", "status", "--porcelain"], "無法確認工作樹狀態"):
        raise ValueError("工作樹含有未提交或未追蹤檔案")

    if args.pr is None:
        target = require(
            run, ["git", "rev-parse", "--verify", f"refs/heads/{args.branch}^{{commit}}"],
            "無法解析本機分支",
        )
        base = None
    else:
        payload = require(
            run, ["gh", "pr", "view", str(args.pr), "--json", "headRefOid,baseRefName"],
            "無法讀取 PR",
        )
        try:
            metadata = json.loads(payload)
        except json.JSONDecodeError:
            raise ValueError("PR 資訊無法用於驗收：JSON 格式錯誤") from None
        if not isinstance(metadata, dict) or not all(
            isinstance(metadata.get(key), str) and metadata[key]
            for key in ("headRefOid", "baseRefName")
        ):
            raise ValueError("PR 資訊無法用於驗收：缺少有效的目標提交或基底分支")
        target = metadata["headRefOid"]
        base = f"refs/remotes/origin/{metadata['baseRefName']}"

    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", target):
        raise ValueError("目標提交格式錯誤")
    if args.pr is not None:
        require(run, ["git", "fetch", "origin", f"refs/pull/{args.pr}/head"], "無法取得 PR 提交")
        fetched = require(run, ["git", "rev-parse", "--verify", "FETCH_HEAD"], "無法解析 PR 提交")
        if fetched != target:
            raise ValueError("PR 提交已變更，請重新驗收")

    switched = run(["git", "switch", "--detach", target])
    if switched.returncode:
        raise ValueError(f"無法檢出目標提交（git 退出碼 {switched.returncode}）")
    head = require(run, ["git", "rev-parse", "--verify", "HEAD"], "無法讀取 HEAD")
    if head != target:
        raise ValueError("HEAD 與目標提交不符")
    return args.base or base


def run_checks(run, base):
    python = [sys.executable, "-I"]
    discover = [*python, "-m", "unittest", "discover", "-s"]
    commits = f"{base}..HEAD"
    checks = (
        ("herdr-tracks 測試", [*discover, "herdr-tracks/tests"], None),
        ("worktree-tools 測試", [*discover, "worktree-tools/tests"], None),
        ("隱私掃描", [*python, "herdr-tracks/tests/test_privacy.py"], None),
        ("ghscan", [*python, "herdr-tracks/use/ghscan.py"], None),
        ("提交作者使用 noreply", ["git", "log", "--format=%ae", commits, "--"],
         lambda output: all(NOREPLY.fullmatch(email) for email in output.splitlines())),
        ("無追蹤的 .pyc", ["git", "ls-files", "--", ":(glob)**/*.pyc"], lambda output: not output),
        ("提交訊息無個資字串", ["git", "log", "--format=%B", commits, "--"],
         lambda output: not any(pattern.search(output) for pattern in COMMIT_PRIVACY)),
    )
    all_passed = True
    for label, cmd, validate in checks:
        try:
            result = run(cmd)
            passed = result.returncode == 0 and (validate is None or validate(result.stdout.strip()))
        except OSError:
            passed = False
        all_passed &= passed
        print(f"{'通過' if passed else '不通過'}：{label}")
    print("驗收通過" if all_passed else "驗收不通過")
    return 0 if all_passed else 1


def main(argv=None, *, run=run_command):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--pr", type=int, help="origin 的 PR 編號")
    target.add_argument("--branch", help="本機分支名稱")
    parser.add_argument("--base", help="提交掃描的基底 ref")
    args = parser.parse_args(argv)
    if args.pr is not None and args.pr <= 0:
        parser.error("PR 編號須為正整數")
    if args.base and args.base.startswith("-"):
        parser.error("基底 ref 不得以連字號開頭")
    if args.branch is not None and not args.base:
        parser.error("--branch 須同時指定 --base（PR 的目標分支，例如 origin/agent 或 origin/milestone/vX.Y.0）")
    try:
        base = checkout(args, run)
    except (ValueError, OSError) as exc:
        print(f"驗收不通過：{exc}" if isinstance(exc, ValueError) else "驗收不通過：無法執行檢出指令")
        return 1
    return run_checks(run, base)


if __name__ == "__main__":
    sys.exit(main())
