import argparse
from concurrent.futures import ProcessPoolExecutor
from contextlib import redirect_stdout, redirect_stderr
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import tomllib
from urllib.parse import quote

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "shared")]
import final_queue
import full_suite as suite
import lead_io
import resources
import target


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
    failed = re.findall(r"^(?:FAIL|ERROR): (.+)$|^FAILED (.+)$", output.getvalue(), re.M)
    return code, count, [a or b for a, b in failed if not b.startswith("(")]


def predict(path, rows, limit, settings):
    parent = rows[0]["base"]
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
                future = pool.submit(test_copy, path, candidate, *settings)
                batch.append(((candidate, tree, before), future))
                if len(batch) >= limit:
                    break
            for merged, future in batch:
                row = rows[cursor]
                cursor += 1
                if not merged:
                    if row["eligible"]:
                        row["status"] = "conflict"
                    continue
                commit, row["tree"], row["before"] = merged
                code, row["count"], row["failed_tests"] = future.result()
                if code:
                    row["status"] = "failed"
                    break
                row["status"] = "passed"
                parent = commit


def record(repo, account, command, row, issues, notifications):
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
        for issue in issues:
            body = f"結論：PR #{pr} 預合併結果為 {row['status']}，請 lead 核對 {head}。排隊位置不變。"
            lead_io.send_generated(notifications, issue["number"], body)


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--queue")
    parser.add_argument("--max-parallel", type=int)
    args = parser.parse_args()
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
                 resources.collect(cfg, local_only=True)["hosts"][0]["recommended_parallel"])
    branch = workspace.get("default_branch") or suite._gh("api", f"repos/{repo}", "--jq", ".default_branch")
    base = tip(repo, branch)
    infos = {pr: view(repo, pr) for pr in dict.fromkeys(queue)}
    rows = [dict(pr=pr, head=info["headRefOid"], base=base, tree=None, status="skipped",
                 failed_tests=[], eligible=info["state"] == "OPEN" and info["baseRefName"] == branch)
            for pr, info in infos.items()]
    if limit and any(row["eligible"] for row in rows):
        with tempfile.TemporaryDirectory(dir=ws / ".box") as tmp:
            path = Path(tmp) / "prediction"
            git(ws, "init", "--quiet", str(path))
            origin = git(".", "remote", "get-url", "origin")
            heads = [r["head"] for r in rows if r["eligible"]]
            git(path, "fetch", "--no-tags", "--", origin, base, *heads)
            predict(path, rows, limit, (command, remote, forge))
    valid = True
    for row in rows:
        current = view(repo, row["pr"])
        original = infos[row["pr"]]
        valid = valid and all(current[k] == original[k] for k in ("state", "headRefOid", "baseRefName"))
        if not valid:
            row["status"] = "skipped"
    changed = tip(repo, branch) != base
    notifications = lead_io.LeadIO(repo, forge["accounts"]["lead"], box=ws / ".box")
    notifications.privacy_config = args.config
    for row in rows:
        if changed:
            row["status"] = "skipped"
        record(repo, account, command, row, infos[row["pr"]]["closingIssuesReferences"], notifications)
        print(json.dumps({k: row[k] for k in ("pr", "head", "base", "tree", "status", "failed_tests")}))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        sys.exit(str(exc))
