import argparse
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import tomllib
from urllib.parse import quote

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
    info = json.loads(_gh("pr", "view", str(pr), "--json", "url,state,headRefOid,baseRefName"))
    match = re.fullmatch(rf"https://[^/]+/([^/]+/[^/]+)/pull/{pr}", info["url"])
    if not match or info["state"] != "OPEN" or info["headRefOid"] != head:
        raise ValueError("PR 已關閉或 head 不符")
    repo = match.group(1)
    branch = info.get("baseRefName")
    if not branch:
        return repo, None
    try:
        tip = _gh("api", f"repos/{repo}/branches/{quote(branch, safe='')}", "--jq", ".commit.sha")
    except (ValueError, OSError, subprocess.TimeoutExpired):
        return repo, None
    return repo, tip if re.fullmatch(r"[0-9a-f]{40}", tip) else None


def _prediction(pr, repo, account, head, base, command):
    if not re.fullmatch(r"[0-9a-f]{40}", base or ""):
        return None
    trees = _run(["git", "rev-parse", head + "^{tree}", base + "^{tree}"])
    if trees.returncode:
        return None
    key = json.dumps([repo, pr, account, command, trees.stdout])
    return hashlib.sha256(key.encode()).hexdigest()


def _reuse(repo, head, account, key):
    current = latest(statuses(_gh, repo, head), head, account)
    if not key or (current and not passed(current)):
        return None
    source = head
    if not current or current.get("target_url") != _source_url(repo, head, key):
        ref = _run(["git", "rev-parse", "--verify", f"refs/full-suite/{key}"])
        if ref.returncode:
            return None
        source = ref.stdout.strip()
        if source == head or not re.fullmatch(r"[0-9a-f]{40}", source):
            return None
        try:
            current = latest(statuses(_gh, repo, source), source, account)
        except (ValueError, OSError, subprocess.TimeoutExpired, TypeError):
            return None
    if passed(current) and current.get("target_url") == _source_url(repo, source, key):
        return source, int(current["description"].split("=")[-1])
    return None


def _source_url(repo, source, key):
    return f"https://github.com/{repo}/commit/{source}?full-suite={key}"


def _publish(repo, head, state, code, count, target=None):
    description = f"test --all (exit {code}) tests={count}"
    extra = ["-f", f"target_url={target}"] if target else []
    _gh("api", "--method", "POST", f"repos/{repo}/statuses/{head}", "-f", f"context={CONTEXT}",
        "-f", f"state={state}", "-f", f"description={description}", *extra)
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
    repo, base = _verify(args.pr, head)
    account = _gh("api", "user", "--jq", ".login")
    if args.account and account.lower() != args.account.lower():
        raise ValueError("完整測試帳號不符")
    try:
        command, remote_cfg = _load_settings(config)
    except remote_test.RemoteConfigError as exc:
        _publish(repo, head, "error", REMOTE_ERROR, 0)
        print(exc, file=sys.stderr)
        return REMOTE_ERROR
    key = _prediction(args.pr, repo, account, head, base, command)
    reuse = _reuse(repo, head, account, key)
    source = head
    try:
        if reuse:
            source, count = reuse
            code = 0
        else:
            _publish(repo, head, "pending", "pending", 0)
            code, count = _run_suite(command, head=head, worktree=os.getcwd(), remote_cfg=remote_cfg)
        if _verify(args.pr, head) != (repo, base):
            raise ValueError("驗證期間 repo 或 base 已變更")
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
    target = _source_url(repo, source, key) if key and not code else None
    if reuse:
        print(f"沿用來源提交 {source}")
        if source == head:
            print(head, CONTEXT, "success", f"test --all (exit 0) tests={count}")
    if not reuse or source != head:
        _publish(repo, head, "failure" if code else "success", code, count, target)
    if target and not reuse:
        _output("git", "update-ref", f"refs/full-suite/{key}", head)
    return code


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        if isinstance(exc, remote_test.RemoteTestError) and exc.stdout:
            print(exc.stdout, end="")
        sys.exit(str(exc))
