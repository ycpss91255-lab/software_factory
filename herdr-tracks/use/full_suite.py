import argparse
import json
import os
import re
import subprocess
import sys

CONTEXT = "full-suite"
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


def _run(cmd, timeout=120):
    env = {k: v for k, v in os.environ.items() if k in {"HOME", "PATH", "LANG", "USER", "TZ", "SYSTEMROOT", "TEMP", "TMP"}}
    if cmd[0] == "gh":
        if not os.environ.get("GH_TOKEN"):
            raise ValueError("需要最終驗證者的 GH_TOKEN")
        env.update(GH_TOKEN=os.environ["GH_TOKEN"], GH_PROMPT_DISABLED="1")
    return subprocess.run(cmd, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)


def _output(*cmd):
    result = _run(cmd)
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


def _discover():
    roots = set()
    for path in _output("git", "ls-files", "-z").split("\0"):
        parts = path.split("/")
        if "tests" in parts and parts[-1].startswith("test") and path.endswith(".py"):
            roots.add("/".join(parts[:parts.index("tests") + 1]))
    if not roots:
        raise ValueError("沒有可執行的 unittest 測試目錄")
    count = code = 0
    for root in sorted(roots):
        cmd = [sys.executable, "-I", "-m", "unittest", "discover", "-s", root, "-q"]
        print(" ".join(cmd), flush=True)
        result = _run(cmd, timeout=1800)
        print(result.stdout, end="")
        print(result.stderr, end="", file=sys.stderr)
        totals = re.findall(r"^Ran (\d+) tests? in ", result.stderr, re.M)
        ran = int(totals[-1]) if totals else 0
        count += ran
        code = code or result.returncode or (0 if ran else 1)
    return code, count


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--pr", type=int, required=True)
    parser.add_argument("--head", required=True)
    parser.add_argument("--worktree", required=True)
    args = parser.parse_args()
    head = args.head
    if args.pr < 1 or not re.fullmatch(r"[0-9a-f]{40}", head):
        parser.error("需要正整數 PR 編號與完整 head SHA")
    os.chdir(args.worktree)
    repo = _verify(args.pr, head)
    account = _gh("api", "user", "--jq", ".login")
    previous = latest(statuses(_gh, repo, head), head, account)
    if passed(previous):
        print(head, CONTEXT, "success", previous["description"])
        return 0
    _publish(repo, head, "pending", "pending", 0)
    try:
        code, count = _discover()
        if _verify(args.pr, head) != repo:
            raise ValueError("驗證期間 repo 已變更")
    except (ValueError, OSError, subprocess.TimeoutExpired):
        _publish(repo, head, "error", 1, 0)
        raise
    _publish(repo, head, "failure" if code else "success", code, count)
    return code


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        sys.exit(str(exc))
