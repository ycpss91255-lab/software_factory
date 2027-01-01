import argparse
from concurrent.futures import Future, ProcessPoolExecutor
from contextlib import redirect_stdout, redirect_stderr
import io
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
from urllib.parse import quote

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "shared")]
import auto_pretest
import final_queue
import full_suite as suite
import lead_io
import resources
import target

WORK = []
STOPPED = threading.Event()


def waiting(ws):
    tickets = []
    snapshots = {}
    for path in (ws / ".box").glob("lead-*.state.json"):
        state = json.loads(path.read_text())
        if final_queue.position(state, snapshots) is not None:
            ticket = state["final_ticket"]
            tickets.append((ticket["number"], ticket["pr"]))
    return [int(pr) for _, pr in sorted(tickets)]


def view(repo, pr):
    fields = "headRefOid,baseRefName,state,closingIssuesReferences"
    info = json.loads(suite._gh("pr", "view", str(pr), "--repo", repo, "--json", fields))
    if not re.fullmatch("[0-9a-f]{40}", info["headRefOid"]):
        raise ValueError("head SHA 無效")
    return info


def tip(repo, branch):
    sha = suite._gh("api", f"repos/{repo}/branches/{quote(branch, safe='')}", "--jq", ".commit.sha")
    if not re.fullmatch("[0-9a-f]{40}", sha):
        raise ValueError("base SHA 無效")
    return sha


def git(path, *args):
    return suite._output("git", "-C", str(path), *args)


def merge(path, parent, head):
    result = suite._run(["git", "-C", str(path), "merge-tree", "--write-tree", parent, head])
    if result.returncode == 1:
        return None
    if result.returncode:
        raise ValueError("無法計算合併內容")
    tree = result.stdout.splitlines()[0]
    commit = git(path, "-c", "user.name=pretest", "-c", "user.email=test@example.invalid",
                 "commit-tree", tree, "-p", parent, "-p", head, "-m", "pretest")
    return commit, tree


def test_copy(path, commit, command, remote, forge):
    output = io.StringIO()
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        work = Path(tmp) / "repo"
        git(path, "clone", "--quiet", "--no-checkout", "--shared", str(path), str(work))
        git(work, "checkout", "--quiet", "--detach", commit)
        previous = Path.cwd()
        os.chdir(work)
        try:
            with redirect_stdout(output), redirect_stderr(output):
                code, count = suite._run_suite(
                    command, head=commit, worktree=str(work), remote_cfg=remote,
                    forge=dict(forge, full_suite_log=str(Path(tmp) / "suite.log")),
                    log_dir=tmp, tracked_cmd=None if remote else suite._instrument(command))
        finally:
            os.chdir(previous)
    if code and re.search(r"^完整測試中斷$", output.getvalue(), re.M):
        raise ValueError("完整測試中斷，沒有結果")
    failed = re.findall(r"^(?:FAIL|ERROR): (.+)$|^FAILED (.+)$", output.getvalue(), re.M)
    return code, count, [a or b for a, b in failed if not b.startswith("(")]


def reused(pr, tree, before, command, forge):
    repo, account = forge["repo"], forge["accounts"]["final_reviewer"]
    found = suite._pretested(repo, account, suite.prediction_key(repo, pr, account, command, f"{tree}\n{before}\n"))
    if not found:
        return None
    future = Future()
    future.set_result((0, found[1], []))
    return future


def fails_alone(pool, path, row, settings):
    merged = merge(path, row["base"], row["head"])
    return not merged or bool(pool.submit(test_copy, path, merged[0], *settings).result()[0])


def predict(path, rows, limit, settings, auto=False):
    base = parent = rows[0]["base"]
    cursor = 0
    with ProcessPoolExecutor(max_workers=min(limit, len(rows))) as pool:
        while cursor < len(rows):
            batch = []
            candidate = parent
            for row in rows[cursor:]:
                if not row["eligible"]:
                    batch.append((None, None))
                    continue
                merged = merge(path, candidate, row["head"])
                if not merged:
                    batch.append((None, None))
                    continue
                before = git(path, "rev-parse", candidate + "^{tree}")
                candidate, tree = merged
                if row["status"] == "assumed":
                    batch.append(((candidate, tree, before), None))
                    continue
                future = auto and reused(row["pr"], tree, before, settings[0], settings[2])
                future = future or pool.submit(test_copy, path, candidate, *settings)
                batch.append(((candidate, tree, before), future))
                if sum(future is not None for _, future in batch) >= limit:
                    break
            for merged, future in batch:
                row = rows[cursor]
                cursor += 1
                if not merged:
                    if row["eligible"]:
                        row["status"] = "conflict"
                        row["alone"] = parent == base or not merge(path, base, row["head"])
                    continue
                commit, row["tree"], row["before"] = merged
                if not future:
                    parent = commit
                    continue
                code, row["count"], row["failed_tests"] = future.result()
                if code:
                    row["status"] = "failed"
                    if auto:
                        row["alone"] = parent == base or fails_alone(pool, path, row, settings)
                        holder = rows[0]
                        if not row["alone"] and holder["status"] == "assumed" and "alone" not in holder:
                            holder["alone"] = fails_alone(pool, path, holder, settings)
                            if holder["alone"]:
                                holder["status"] = "failed"
                                cursor, parent = 1, base
                    break
                row["status"] = "passed"
                parent = commit


def record(repo, account, command, row, issues, notifications=None):
    head, pr = row["head"], row["pr"]
    if row["status"] == "passed":
        trees = row["tree"] + "\n" + row["before"] + "\n"
        key = suite.prediction_key(repo, pr, account, command, trees)
        url = suite._source_url(repo, head, key)
        suite._gh("api", "--method", "POST", f"repos/{repo}/statuses/{head}",
                  "-f", "context=merge-pretest", "-f", "state=success",
                  "-f", f"description=test --all (exit 0) tests={row['count']}", "-f", f"target_url={url}")
        path = suite.pretest_path(key)
        path.parent.mkdir(exist_ok=True)
        path.write_text(head)
    elif row["status"] in ("failed", "conflict"):
        if row["status"] == "failed":
            suite._gh("api", "--method", "POST", f"repos/{repo}/statuses/{head}",
                      "-f", "context=merge-pretest", "-f", "state=failure")
        for issue in issues if notifications else ():
            body = f"結論：PR #{pr} 預合併結果為 {row['status']}，請 lead 核對 {head}。排隊位置不變。"
            lead_io.send_generated(notifications, issue["number"], body)


def stop_with_parent(parent):
    while not STOPPED.wait(0.5) and os.getppid() == parent:
        pass
    STOPPED.set()
    children = auto_pretest.descendants(os.getpid())
    auto_pretest.send(children, signal.SIGTERM)
    time.sleep(0.5)
    for path in WORK:
        shutil.rmtree(path, ignore_errors=True)
    auto_pretest.send([*children, *auto_pretest.descendants(os.getpid()), os.getpid()], signal.SIGKILL)


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--queue")
    parser.add_argument("--max-parallel", type=int)
    parser.add_argument("--auto", action="store_true")
    parser.add_argument("--holder", type=int)
    args = parser.parse_args()
    if args.auto:
        signal.signal(signal.SIGTERM, lambda *_: STOPPED.set())
        threading.Thread(target=stop_with_parent, args=(os.getppid(),), daemon=True).start()
    args.config = args.config.resolve()
    cfg = tomllib.loads(args.config.read_text())
    workspace = cfg.get("workspace", {})
    ws = Path(workspace.get("ws_dir", args.config.parent)).expanduser().resolve()
    queue = waiting(ws) if args.queue is None else list(map(int, args.queue.split(",")))
    if any(n <= 0 for n in queue) or (args.max_parallel is not None and args.max_parallel < 1):
        parser.error("PR 編號與平行數必須是正整數")
    if not queue:
        return 0
    command, remote, forge, _ = suite._load_settings(args.config)
    repo = forge["repo"]
    account = forge["accounts"]["final_reviewer"]
    token = suite._run(["gh", "auth", "token", "--user", account])
    if token.returncode or not token.stdout.strip():
        raise ValueError("取不到完整測試帳號的 token")
    os.environ["GH_TOKEN"] = token.stdout.strip()
    if suite._gh("api", "user", "--jq", ".login").lower() != account.lower():
        raise ValueError("完整測試帳號不符")
    os.chdir(target.path(ws))
    limit = args.max_parallel
    if limit is None:
        limit = (suite.remote_test.probe_remote(remote)[0] if remote else
                 max(int(args.auto), resources.collect(cfg, local_only=True)["hosts"][0]["recommended_parallel"]))
    branch = workspace.get("default_branch") or suite._gh("api", f"repos/{repo}", "--jq", ".default_branch")
    base = tip(repo, branch)
    infos = {pr: view(repo, pr) for pr in dict.fromkeys(queue)}
    rows = [dict(pr=pr, head=info["headRefOid"], base=base, tree=None, status="assumed" if pr == args.holder else "skipped",
                 failed_tests=[], eligible=info["state"] == "OPEN" and info["baseRefName"] == branch)
            for pr, info in infos.items()]
    if limit and any(row["eligible"] for row in rows):
        with tempfile.TemporaryDirectory(dir=ws / ".box") as tmp:
            WORK.append(tmp)
            path = Path(tmp) / "prediction"
            git(ws, "init", "--quiet", str(path))
            origin = git(".", "remote", "get-url", "origin")
            heads = [r["head"] for r in rows if r["eligible"]]
            git(path, "fetch", "--no-tags", "--", origin, base, *heads)
            predict(path, rows, limit, (command, remote, forge), args.auto)
    valid = True
    for row in rows:
        current = view(repo, row["pr"])
        original = infos[row["pr"]]
        valid = valid and all(current[k] == original[k] for k in ("state", "headRefOid", "baseRefName"))
        if not valid:
            row["status"] = "skipped"
    changed = tip(repo, branch) != base
    notifications = None
    if not args.auto:
        notifications = lead_io.LeadIO(repo, forge["accounts"]["lead"], box=ws / ".box")
        notifications.privacy_config = args.config
    fields = ["pr", "head", "base", "tree", "status", "failed_tests"] + ["alone"] * args.auto
    for row in rows:
        if changed:
            row["status"] = "skipped"
        record(repo, account, command, row, infos[row["pr"]]["closingIssuesReferences"], notifications)
        print(json.dumps({k: row.get(k) for k in fields}))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        sys.exit(str(exc))
    finally:
        while STOPPED.is_set():
            time.sleep(1)
