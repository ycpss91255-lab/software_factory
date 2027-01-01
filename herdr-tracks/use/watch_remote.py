import json
import os
from pathlib import Path
import re
import sys
import tempfile

import forge_state
import lead_io


def recent(io, etag):
    url = f"repos/{io.repo}/issues?state=all&sort=updated&direction=desc&per_page=100"
    headers = ["-H", f"If-None-Match: {etag}"] if etag else []
    rc, raw = io._gh("api", "-i", url, *headers, check=False)
    if etag and re.match(r"HTTP/\S+ 304\b", raw):
        return None
    head, _, body = raw.replace("\r\n", "\n").partition("\n\n")
    if rc or not re.match(r"HTTP/\S+ 200\b", head):
        raise ValueError
    tag = re.search(r"(?im)^etag:[ \t]*(.+)$", head)
    page = json.loads(body)
    fields = ("updated_at", "state", "labels", "comments")
    items = {str(item["number"]): {field: item[field] for field in fields} for item in page}
    return tag[1].strip() if tag else None, items, 'rel="next"' in head


def comments(io, n, previous, since=None):
    url = f"repos/{io.repo}/issues/{n}/comments?per_page=100"
    history = dict(previous)
    if since:
        url += "&since=" + since
    raw = io.gh("api", url, "--paginate", "--slurp")
    pages = json.loads(raw)
    if pages and isinstance(pages[0], dict):
        pages = [pages]
    for page in pages:
        for c in page:
            history[str(c["id"])] = dict(author=c["user"], url=c["html_url"], body=c["body"],
                                         createdAt=c["created_at"], updated_at=c["updated_at"])
    return history


def read_issue(io, key, item, old, branch):
    if item is None:
        item = json.loads(io.gh("api", f"repos/{io.repo}/issues/{key}"))
    history = comments(io, key, old.get("history", {}), old.get("updated_at"))
    if len(history) != item["comments"]:
        history = comments(io, key, {})
        if len(history) != item["comments"]:
            raise ValueError
    snapshot = dict(state=item["state"], labels=item["labels"], comments=list(history.values()))
    reader = forge_state.GitHubForge(io.repo, io.gh, {io.gh_user})
    errors = []

    def lookup(fn, pr):
        try:
            return fn(pr)
        except Exception as exc:
            errors.append(exc)
            return None

    report = forge_state.classify(snapshot, int(key), reader.trusted,
                                  lambda pr: lookup(reader.pr_state, pr),
                                  lambda pr: lookup(reader.pr_head, pr), branch)
    if errors:
        raise errors[0]
    report = reader.with_blockers(report, key)
    return dict(history=history, report=report, branch=branch, updated_at=item["updated_at"])


def update(io, numbers, cache, branch_for):
    old = cache.get("issues", {})
    etag = cache.get("etag")
    before = cache.get("page", {})
    branches = {str(n): branch_for(n) for n in numbers}
    missing = {k for k, branch in branches.items() if not old.get(k) or old[k]["branch"] != branch}
    retry = cache.get("retry", {})
    response = recent(io, None if missing or retry else etag)
    full = False
    if response is None:
        page = before
    else:
        tag, page, more = response
        previous_latest = max((item["updated_at"] for item in before.values()), default="")
        page_tail = min((item["updated_at"] for item in page.values()), default="")
        full = not etag or not tag or (more and tag != etag and page_tail >= previous_latest)
        etag = tag
    entries = {}
    failed = {}
    for key, branch in branches.items():
        entry = old.get(key, {})
        item = page.get(key)
        pr = str(entry.get("report", {}).get("pr"))
        changed = any(k in page and page[k] != before.get(k) for k in (key, pr))
        if full or changed or key in missing or key in retry:
            reload_history = full or retry.get(key, False)
            try:
                entry = read_issue(io, key, item, {} if reload_history else entry, branch)
            except Exception as exc:
                print(f"#{key} 遠端狀態過期（{type(exc).__name__}）", file=sys.stderr, flush=True)
                failed[key] = reload_history
        entries[key] = entry
    return dict(etag=etag, page=page, issues=entries, retry=failed)


def poll(state, active, readers, sessions, branch_for):
    groups = {}
    for n, row in active.items():
        reader = readers(row)
        if reader:
            groups.setdefault((reader.repo, next(iter(reader.trusted))), []).append(n)
    path = Path(str(state) + ".watch.json")
    try:
        cache = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cache = {}
    reports = {}
    updated = {}
    for (repo, lead), numbers in groups.items():
        key = f"{repo}:{lead}"
        if key not in sessions:
            sessions[key] = lead_io.LeadIO(repo, lead)
        io = sessions[key]
        try:
            data = io._try_once(update, io, numbers, cache.get(key, {}), branch_for)
        except Exception as exc:
            print(f"遠端狀態過期（{type(exc).__name__}）", file=sys.stderr, flush=True)
            updated[key] = cache.get(key, {})
            continue
        updated[key] = data
        reports.update({int(k): v["report"] for k, v in data["issues"].items() if k not in data["retry"]})
    if updated != cache:
        with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as f:
            json.dump(updated, f)
        os.replace(f.name, path)
    return reports
