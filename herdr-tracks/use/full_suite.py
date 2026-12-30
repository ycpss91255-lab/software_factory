import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import tomllib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import remote_suite as remote_test  # noqa: E402

CONTEXT = "full-suite"
TIMEOUT = 1800
REMOTE_RETRY = 75
REMOTE_ERROR = remote_test.RemoteConfigError.exit_code
CI_ACCOUNT = "github-actions[bot]"


def statuses(gh, repo, head):
    pages = json.loads(gh("api", "--paginate", "--slurp", f"repos/{repo}/commits/{head}/statuses?per_page=100"))
    if not isinstance(pages, list) or not all(isinstance(page, list) for page in pages):
        raise ValueError("無法解析 commit status 清單")
    return [{"sha": head, **row} for page in pages for row in page]


def latest(rows, head, account):
    if not account:
        return None
    for row in rows:
        if not isinstance(row, dict):
            return None
        creator = row.get("creator") or {}
        if not isinstance(creator, dict):
            return None
        creator = str(creator.get("login") or "")
        if row.get("sha") == head and row.get("context") == CONTEXT and creator.lower() == account.lower():
            return row
    return None


def passed(row):
    return bool(row and row.get("state") == "success"
                and re.fullmatch(r"test --all \(exit 0\) tests=[1-9]\d*", str(row.get("description") or "")))


def _run(cmd, timeout=120, *, authenticated=False):
    env = {k: v for k, v in os.environ.items() if k in {"HOME", "PATH", "LANG", "USER", "TZ", "SYSTEMROOT", "TEMP", "TMP"}}
    if authenticated:
        if not os.environ.get("GH_TOKEN"):
            raise ValueError("需要最終驗證者的 GH_TOKEN")
        env.update(GH_TOKEN=os.environ["GH_TOKEN"], GH_PROMPT_DISABLED="1")
    return subprocess.run(cmd, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)


def _output(*cmd):
    result = _run(cmd, authenticated=cmd[0] == "gh")
    if result.returncode:
        raise ValueError(f"{cmd[0]} {cmd[1]} 失敗，退出碼 {result.returncode}")
    return result.stdout.strip()


def _gh(*args):
    return _output("gh", *args)


def _verify(pr, head):
    if _output("git", "rev-parse", "--show-prefix") or _output("git", "rev-parse", "HEAD") != head:
        raise ValueError("請在指定 head 的工作樹根目錄執行")
    if _output("git", "status", "--porcelain", "--untracked-files=all"):
        raise ValueError("工作樹有未提交的修改")
    info = json.loads(_gh("pr", "view", str(pr), "--json", "url,state,headRefOid"))
    match = re.fullmatch(rf"https://[^/]+/([^/]+/[^/]+)/pull/{pr}", info["url"])
    if not match or info["state"] != "OPEN" or info["headRefOid"] != head:
        raise ValueError("PR 已關閉或 head 不符")
    return match.group(1)


def _publish(repo, head, state, code, count):
    description = f"test --all (exit {code}) tests={count}"
    _gh("api", "--method", "POST", f"repos/{repo}/statuses/{head}", "-f", f"context={CONTEXT}",
        "-f", f"state={state}", "-f", f"description={description}")
    print(head, CONTEXT, state, description)


def _load_settings(config):
    data = {}
    if config:
        with open(config, "rb") as stream:
            data = tomllib.load(stream)
    forge = data.get("forge", {})
    command = forge.get("full_suite_command", "python3 -I -m unittest discover -s tests")
    if not isinstance(command, str) or not command.strip() or len(command.splitlines()) != 1:
        raise ValueError("forge.full_suite_command 必須是非空的單行指令")
    remote_cfg, errors = remote_test.parse_config(data)
    if errors:
        raise remote_test.RemoteConfigError("；".join(msg for _, msg in errors))
    return shlex.split(command), remote_cfg


def _run_suite(cmd, *, head=None, worktree=None, remote_cfg=None):
    if remote_cfg is not None:
        result = remote_test.run_remote(worktree, cmd, remote_cfg, timeout=TIMEOUT)
        print(f"遠端測試機 commit={head} parallel={result['parallel']}", flush=True)
        print(result["stdout"], end="")
        print(result["stderr"], end="", file=sys.stderr)
        count = result["count"]
        return result["returncode"] or (0 if count else 1), count
    print(shlex.join(cmd), flush=True)
    result = _run(cmd, timeout=TIMEOUT)
    print(result.stdout, end="")
    print(result.stderr, end="", file=sys.stderr)
    count = remote_test.parse_count(result.stdout, result.stderr)
    return result.returncode or (0 if count else 1), count


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--pr", type=int, required=True)
    parser.add_argument("--account")
    parser.add_argument("--head", required=True)
    parser.add_argument("--worktree", required=True)
    parser.add_argument("--config", default=os.environ.get("HERDR_TRACKS_CONFIG"))
    args = parser.parse_args()
    head = args.head
    if args.pr < 1 or not re.fullmatch(r"[0-9a-f]{40}", head):
        parser.error("需要正整數 PR 編號與完整 head SHA")
    config = os.path.abspath(args.config) if args.config else None
    if args.account:
        token = _run(["gh", "auth", "token", "--user", args.account])
        if token.returncode or not token.stdout.strip():
            raise ValueError("取不到完整測試帳號的 token")
        os.environ["GH_TOKEN"] = token.stdout.strip()
    os.chdir(args.worktree)
    repo = _verify(args.pr, head)
    account = _gh("api", "user", "--jq", ".login")
    if args.account and account.lower() != args.account.lower():
        raise ValueError("完整測試帳號不符")
    try:
        command, remote_cfg = _load_settings(config)
    except remote_test.RemoteConfigError as exc:
        _publish(repo, head, "error", REMOTE_ERROR, 0)
        print(exc, file=sys.stderr)
        return REMOTE_ERROR
    previous = latest(statuses(_gh, repo, head), head, account)
    if passed(previous):
        print(head, CONTEXT, "success", previous["description"])
        return 0
    _publish(repo, head, "pending", "pending", 0)
    try:
        code, count = _run_suite(command, head=head, worktree=os.getcwd(), remote_cfg=remote_cfg)
        if _verify(args.pr, head) != repo:
            raise ValueError("驗證期間 repo 已變更")
    except remote_test.RemoteTestError as exc:
        code = REMOTE_RETRY if isinstance(exc, remote_test.RemoteUnavailableError) else REMOTE_ERROR
        _publish(repo, head, "error", code, 0)
        print(exc.stdout, end="")
        print(exc.stderr, end="", file=sys.stderr)
        print(exc, file=sys.stderr)
        return code
    except (ValueError, OSError, subprocess.TimeoutExpired):
        _publish(repo, head, "error", 1, 0)
        raise
    _publish(repo, head, "failure" if code else "success", code, count)
    return code


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        if isinstance(exc, remote_test.RemoteTestError) and exc.stdout:
            print(exc.stdout, end="")
        sys.exit(str(exc))
