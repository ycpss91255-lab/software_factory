import argparse
import hashlib
import json
import math
import os
import re
import selectors
import shlex
import signal
import subprocess
import sys
import tempfile
import time
import tomllib
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import remote_suite as remote_test  # noqa: E402

CONTEXT = "full-suite"
TIMEOUT = 1800
NO_TEST_LIMIT = ("單一測試上限沒有啟用。支援 test-all、python -m unittest 與其短選項組合，"
                 "可加上 env、env -- 或 env 名稱=值 前綴。")
BASE_CHANGED = "驗證期間 repo 或 base 已變更"
REMOTE_RETRY = 75
REMOTE_ERROR = remote_test.RemoteConfigError.exit_code
CI_ACCOUNT = "github-actions[bot]"
QUEUE_QUERY = ("query($owner:String!,$name:String!,$base:String!){repository(owner:$owner,name:$name){"
               "mergeQueue(branch:$base){id}}}")


def statuses(gh, repo, head):
    pages = json.loads(gh("api", "--paginate", "--slurp", f"repos/{repo}/commits/{head}/statuses?per_page=100"))
    if not isinstance(pages, list) or not all(isinstance(page, list) for page in pages):
        raise ValueError("無法解析 commit status 清單")
    return [{"sha": head, **row} for page in pages for row in page]


def latest(rows, head, account, context=CONTEXT):
    if not account:
        return None
    for row in rows:
        if not isinstance(row, dict):
            return None
        creator = row.get("creator") or {}
        if not isinstance(creator, dict):
            return None
        creator = str(creator.get("login") or "")
        if row.get("sha") == head and row.get("context") == context and creator.lower() == account.lower():
            return row
    return None


def passed(row):
    return bool(row and row.get("state") == "success"
                and re.fullmatch(r"test --all \(exit 0\) tests=[1-9]\d*", str(row.get("description") or "")))


def _environment():
    return {k: v for k, v in os.environ.items() if k in {"HOME", "PATH", "LANG", "USER", "TZ", "SYSTEMROOT", "TEMP", "TMP"}}


def _run(cmd, timeout=120, *, authenticated=False):
    env = _environment()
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
        return repo, None, None
    try:
        tip = _gh("api", f"repos/{repo}/branches/{quote(branch, safe='')}", "--jq", ".commit.sha")
    except (ValueError, OSError, subprocess.TimeoutExpired):
        return repo, branch, None
    return repo, branch, tip if re.fullmatch(r"[0-9a-f]{40}", tip) else None


def _queue_retests(config, repo, branch):
    if not config:
        return False
    try:
        with open(config, "rb") as stream:
            merge = tomllib.load(stream).get("merge")
        if not isinstance(merge, dict) or merge.get("queue_runs_tests") is not True:
            return False
        owner, _, name = repo.partition("/")
        data = json.loads(_gh("api", "graphql", "-f", "query=" + QUEUE_QUERY, "-f", f"owner={owner}",
                              "-f", f"name={name}", "-f", f"base={branch}"))
    except (ValueError, OSError, subprocess.TimeoutExpired):
        return False
    for field in ("data", "repository", "mergeQueue"):
        data = data.get(field) if isinstance(data, dict) else None
    return isinstance(data, dict)


def _prediction(pr, repo, account, head, base, command):
    if not re.fullmatch(r"[0-9a-f]{40}", base or ""):
        return None
    trees = _run(["git", "rev-parse", head + "^{tree}", base + "^{tree}"])
    if trees.returncode:
        return None
    return prediction_key(repo, pr, account, command, trees.stdout)


def prediction_key(repo, pr, account, command, trees):
    key = json.dumps([repo, pr, account, command, trees])
    return hashlib.sha256(key.encode()).hexdigest()


def pretest_path(key):
    return Path(_output("git", "rev-parse", "--git-common-dir")) / "merge-pretest" / key


def _pretested(repo, account, key):
    try:
        source = pretest_path(key).read_text().strip()
        if not re.fullmatch(r"[0-9a-f]{40}", source):
            print("本機預測紀錄的來源提交格式錯誤，重新執行完整測試。", file=sys.stderr)
            return None
        rows = statuses(_gh, repo, source)
        prior = latest(rows, source, account)
        row = latest(rows, source, account, "merge-pretest")
        if prior and not passed(prior):
            return None
        if not row or row.get("state") != "success":
            return None
        if not passed(row):
            print("預測成功狀態的測試數或描述無效，重新執行完整測試。", file=sys.stderr)
            return None
        if row.get("target_url") != _source_url(repo, source, key):
            print("預測紀錄的來源網址與本次內容不符，重新執行完整測試。", file=sys.stderr)
            return None
        return source, int(row["description"].split("=")[-1])
    except FileNotFoundError:
        return None
    except (ValueError, OSError, subprocess.TimeoutExpired, TypeError):
        print("無法讀取或解析預測紀錄，重新執行完整測試。", file=sys.stderr)
        return None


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
    log_dir = None
    if config:
        directory = Path(config).resolve().parent
        if (directory / ".box").is_dir():
            directory /= ".box"
        if not directory.is_relative_to(Path.cwd()) and os.access(directory, os.W_OK):
            log_dir = directory
    return shlex.split(command), remote_cfg, forge, log_dir


def _limit(forge, key, default):
    value = forge.get(key, default)
    if type(value) not in (float, int) or not math.isfinite(value) or value <= 0:
        raise ValueError(f"forge.{key} 必須是正秒數")
    return value


def _instrument(cmd):
    index = 0
    while index < len(cmd) and os.path.basename(cmd[index]) == "env":
        index += 1
        if index < len(cmd) and cmd[index] == "--":
            index += 1
        while index < len(cmd) and "=" in cmd[index] and not cmd[index].startswith("-"):
            index += 1
    if index == len(cmd):
        return None
    if re.fullmatch(r"python[\d.]*", os.path.basename(cmd[index])):
        index += 1
        while index < len(cmd):
            option = cmd[index]
            if option == "--":
                index += 1
                break
            if option == "--check-hash-based-pycs":
                index += 2
                continue
            match = re.fullmatch(r"-([bBdEhiIOPqRsSuvVx]*)(?:([WXm])(.*))?", option)
            if not match or option == "-":
                break
            flags, action, value = match.groups()
            next_index = index + (2 if action and not value else 1)
            if action == "m":
                module = value or (cmd[index + 1] if index + 1 < len(cmd) else None)
                if module != "unittest":
                    return None
                runner = os.path.join(os.path.dirname(__file__), "suite_progress.py")
                prefix = cmd[:index] + (["-" + flags] if flags else [])
                return prefix + [runner] + cmd[next_index:]
            index = next_index
    if index < len(cmd) and os.path.basename(cmd[index]) == "test-all":
        return cmd
    return None


def _launchers():
    pid = os.getppid()
    parents = []
    while pid > 1:
        try:
            fields = Path(f"/proc/{pid}/stat").read_bytes().rsplit(b") ", 1)[1].split()
        except OSError:
            break
        if fields[0] == b"Z":
            break
        parents.append(pid)
        pid = int(fields[1])
    return parents


def _stop_group(proc):
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def _monitor(proc, events, log, total, single, interrupted):
    deadline = time.monotonic() + total
    parent = os.getppid()
    launchers = _launchers()
    active = {}
    slowest = []
    stdout, stderr = bytearray(), bytearray()
    with selectors.DefaultSelector() as streams:
        streams.register(proc.stdout, selectors.EVENT_READ, stdout)
        streams.register(proc.stderr, selectors.EVENT_READ, stderr)
        finished = False
        while True:
            if not finished and proc.poll() is not None:
                finished = True
                _stop_group(proc)
            ready = streams.select(0 if finished else 0.05)
            if finished and not ready:
                break
            for key, _ in ready:
                data = os.read(key.fd, 65536)
                if not data:
                    streams.unregister(key.fd)
                    continue
                log.write(data)
                key.data.extend(data)
            overdue = []
            for line in events:
                pid, stamp, name = json.loads(line)
                if name is not None:
                    active[pid] = (stamp, name)
                else:
                    start, name = active.pop(pid)
                    if stamp - start >= single:
                        overdue.append(name)
                    slowest.append((stamp - start, name))
                    slowest = sorted(slowest, reverse=True)[:10]
            now = time.monotonic()
            reason = None
            overdue.extend(name for start, name in active.values() if now - start >= single)
            if interrupted or os.getppid() != parent or _launchers() != launchers:
                reason = "完整測試中斷"
            elif now >= deadline:
                reason = f"完整測試逾時 {total} 秒"
                if single is None:
                    reason += "\n" + NO_TEST_LIMIT
            elif overdue:
                reason = f"單一測試逾時 {single} 秒"
            if reason:
                lines = [reason, *(f"FAIL: {name}" for name in overdue)]
                lines.extend(f"FAIL: {name} (執行中)" for _, name in active.values() if name not in overdue)
                if slowest:
                    lines.append("已完成測試中最慢的項目")
                    lines.extend(f"{name} {duration:.3f}s" for duration, name in slowest)
                report = "\n".join(lines) + "\n"
                log.write(report.encode())
                return subprocess.CompletedProcess(proc.args, 1, "", report)
    return subprocess.CompletedProcess(proc.args, proc.returncode, stdout.decode(errors="replace"),
                                       stderr.decode(errors="replace"))


def _local_suite(cmd, tracked_cmd, forge, log_dir):
    total = _limit(forge, "full_suite_timeout", TIMEOUT)
    single = _limit(forge, "full_suite_test_timeout", 120) if tracked_cmd is not None else None
    path = forge.get("full_suite_log")
    log = open(path, "wb", buffering=0) if path else tempfile.NamedTemporaryFile(
        prefix="full-suite-", suffix=".log", dir=log_dir, delete=False, buffering=0)
    with log, tempfile.TemporaryDirectory(dir=Path(log.name).parent) as tmp, tempfile.NamedTemporaryFile("rb", dir=tmp) as events:
        print(f"完整測試紀錄 {log.name}", flush=True)
        env = _environment()
        if tracked_cmd is None:
            log.write((NO_TEST_LIMIT + "\n").encode())
        else:
            cmd = tracked_cmd
            env["FULL_SUITE_EVENTS"] = events.name
            env["TMPDIR"] = tmp
        interrupted = []

        def stop(signum, frame):
            interrupted.append(signum)

        previous = {sig: signal.signal(sig, stop) for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}
        try:
            with subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  start_new_session=True) as proc:
                try:
                    return _monitor(proc, events, log, total, single, interrupted)
                finally:
                    if proc.returncode is None:
                        _stop_group(proc)
        finally:
            for sig, handler in previous.items():
                signal.signal(sig, handler)


def _run_suite(cmd, *, head, worktree, remote_cfg, forge, log_dir, tracked_cmd):
    if remote_cfg is not None:
        result = remote_test.run_remote(worktree, cmd, remote_cfg, timeout=TIMEOUT)
        print(f"遠端測試機 commit={head} parallel={result['parallel']}", flush=True)
        print(result["stdout"], end="")
        print(result["stderr"], end="", file=sys.stderr)
        count = result["count"]
        return result["returncode"] or (0 if count else 1), count
    print(shlex.join(cmd), flush=True)
    result = _local_suite(cmd, tracked_cmd, forge, log_dir)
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
    repo, branch, base = _verify(args.pr, head)
    account = _gh("api", "user", "--jq", ".login")
    if args.account and account.lower() != args.account.lower():
        raise ValueError("完整測試帳號不符")
    try:
        command, remote_cfg, forge, log_dir = _load_settings(config)
    except remote_test.RemoteConfigError as exc:
        _publish(repo, head, "error", REMOTE_ERROR, 0)
        print(exc, file=sys.stderr)
        return REMOTE_ERROR
    key = _prediction(args.pr, repo, account, head, base, command)
    reuse = _reuse(repo, head, account, key)
    predicted = None
    if key and not reuse:
        predicted = _pretested(repo, account, key)
        if predicted:
            current = latest(statuses(_gh, repo, head), head, account)
            if not current or passed(current):
                reuse = predicted
    source = head
    try:
        if reuse:
            source, count = reuse
            code = 0
        else:
            tracked_cmd = _instrument(command) if remote_cfg is None else None
            if remote_cfg is None and tracked_cmd is None:
                print(NO_TEST_LIMIT, flush=True)
            _publish(repo, head, "pending", "pending", 0)
            code, count = _run_suite(command, head=head, worktree=os.getcwd(), remote_cfg=remote_cfg,
                                     forge=forge, log_dir=log_dir, tracked_cmd=tracked_cmd)
        new_repo, new_branch, new_base = _verify(args.pr, head)
        if (new_repo, new_base) != (repo, base):
            advanced = (new_repo, new_branch) == (repo, branch) and base and new_base
            if not (advanced and _queue_retests(config, repo, branch)):
                raise ValueError(BASE_CHANGED)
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
        if source == head and not predicted:
            print(head, CONTEXT, "success", f"test --all (exit 0) tests={count}")
    if not reuse or source != head or predicted:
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
