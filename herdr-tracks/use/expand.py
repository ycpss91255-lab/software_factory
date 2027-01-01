import json
import os
import re
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))

QUERY = ("query($owner:String!,$name:String!,$number:Int!){repository(owner:$owner,name:$name){issue(number:$number){"
         "number state title body blockedBy(first:100){nodes{number state}} subIssues(first:100){nodes{number state}}}}}")

HINTS = {
    "pids": "程序名額不足，等程序結束後再執行 expand",
    "api_quota": "lead 的 GraphQL 剩餘額度低於門檻，請在額度重置後再執行 expand",
    "blocked_by": "等 Blocked by 的 issue 關閉後再執行 expand",
    "sub_issues_open": "這是 parent issue，底下的 sub-issue 還沒全部完成",
    "cycle": "循環相依：這幾個 issue 互相 Blocked by，程式不會猜先後；請 owner 在 GitHub 解除其中一條關係後再執行 expand",
    "relations_unavailable": "讀不到 GitHub 的相依關係，不猜成沒有相依；確認 gh 與帳號可用後再執行 expand",
    "file_overlap": "預估改動檔案與進行中的 issue 重疊；那個 issue 完成後再執行 expand",
    "capacity": "資源名額已滿（resources.can_admit 不准入或建議平行數已用完）；有 issue 完成後再執行 expand",
}
SKIP_HINTS = {
    "closed": "issue 已關閉，不派工",
    "in_progress": "已在進行中，不重複啟動 lead",
    "kept": "issue team 整組保留中（被擋、需要決定、疑似卡住或異常）；處理後再重新排入",
    "done": "狀態表已記為完成，不再派工",
    "waiting_activation": "PR 已合併，等待部署後實測；請先處理阻擋啟用的 issue，實測並留言後關閉",
}

PATH_RE = re.compile(r"(?<![\w/.:-])((?:[\w.-]+/)*[\w-][\w.-]*\.(?:py|md|toml|sh|json|txt|ya?ml|cfg|ini))(?![\w/-])", re.A)


def parse_specs(text):
    out = []
    for part in (text or "").split(","):
        part = part.strip()
        if not part:
            continue
        n, _, slug = part.partition(":")
        if not n.strip().lstrip("#").isdigit():
            raise ValueError(f"--issues 項目格式應為 <編號>[:<slug>]：{part!r}")
        out.append((int(n.strip().lstrip("#")), slug.strip() or "issue"))
    if not out:
        raise ValueError("--issues 沒有任何 issue")
    return out


def queue_path(state):
    return os.path.splitext(os.path.abspath(state))[0] + ".queue.json"


def load_queue(state):
    try:
        with open(queue_path(state), encoding="utf-8") as f:
            q = json.load(f)
        q["issues"] = {int(k): v for k, v in q.get("issues", {}).items()}
        q.setdefault("options", {})
        return q
    except (OSError, ValueError, AttributeError, TypeError):
        return {"options": {}, "issues": {}}


def paused(entry, *, queue=False):
    pause = entry.get("pause")
    fields = ("reason", "basis") if queue else ("reason",)
    return isinstance(pause, dict) and all(isinstance(pause.get(k), str) and pause[k].strip() for k in fields)


def save_queue(state, q):
    path = queue_path(state)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".queue-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(q, f, ensure_ascii=False)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def enqueue(q, specs, options):
    q["options"] = dict(options)
    for n, slug in specs:
        prev = q["issues"].get(n) or {}
        q["issues"][n] = {"slug": slug, "status": "queued", "files": prev.get("files"), "retry": prev.get("status") == "failed"}
        q["issues"][n].update({k: prev[k] for k in ("pause", "launch") if k in prev})
    return q


def relations(gh, repo, n, query=QUERY):
    owner, name = repo.split("/", 1)
    out = gh("api", "graphql", "-f", f"query={query}", "-f", f"owner={owner}", "-f", f"name={name}", "-F", f"number={n}")
    issue = json.loads(out)["data"]["repository"]["issue"]
    if not issue:
        raise ValueError(f"找不到 issue #{n}")
    return issue


def _open(nodes):
    return [x["number"] for x in ((nodes or {}).get("nodes") or []) if str(x.get("state", "")).upper() == "OPEN"]


BLOCKED_LINE = re.compile(r"blocked\s*by\s*[:：]?(.*)", re.I)


def body_blockers(issue):
    out = set()
    for line in (issue.get("body") or "").splitlines():
        m = BLOCKED_LINE.search(line)
        if m:
            out.update(int(x) for x in re.findall(r"#(\d+)", m.group(1)))
    out.discard(issue["number"])
    return sorted(out)


def blockers(issue, state_of=None):
    nodes = (issue.get("blockedBy") or {}).get("nodes") or []
    known = {x["number"] for x in nodes}
    b = set(_open(issue.get("blockedBy")))
    for m in body_blockers(issue):
        if m not in known and str((state_of or (lambda _: "OPEN"))(m)).upper() == "OPEN":
            b.add(m)
    if b:
        return "blocked_by", sorted(b)
    subs = _open(issue.get("subIssues"))
    if subs:
        return "sub_issues_open", sorted(subs)
    return None, []


def open_blockers(gh, repo, n):
    def read(number, fields):
        return json.loads(gh("issue", "view", str(number), "-R", repo, "--json", fields))

    data = read(n, "body,blockedBy")
    return blockers({"number": n, "body": data.get("body"), "blockedBy": data.get("blockedBy")},
                    lambda m: read(m, "state")["state"])[1]


def find_cycles(edges):
    on_cycle, color = set(), {}

    def visit(n, stack):
        color[n] = 1
        stack.append(n)
        for m in edges.get(n, ()):
            if m not in edges:
                continue
            if color.get(m) == 1:
                on_cycle.update(stack[stack.index(m):])
            elif not color.get(m):
                visit(m, stack)
        stack.pop()
        color[n] = 2
    for n in sorted(edges):
        if not color.get(n):
            visit(n, [])
    return on_cycle


def predicted_files(issue):
    text = f"{issue.get('title') or ''}\n{issue.get('body') or ''}"
    return sorted({p[2:] if p.startswith("./") else p for p in PATH_RE.findall(text)})


def _same(a, b):
    return a == b or a.endswith("/" + b) or b.endswith("/" + a)


def overlaps(a, b):
    return bool(a) and bool(b) and any(_same(x, y) for x in a for y in b)


_AUTO = object()
GIB = 1024 ** 3
CORES_PER_ISSUE = 2
MEM_PER_ISSUE = 4 * GIB


def _resources_module():
    try:
        import resources
        return resources
    except Exception:  # noqa: BLE001
        return None


def _mem_total():
    try:
        with open("/proc/meminfo", encoding="utf-8") as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    return None


def _estimate(running, cores, mem_total):
    cores = (os.cpu_count() or 1) if cores is _AUTO else cores
    mem = _mem_total() if mem_total is _AUTO else mem_total
    by_cores = max(1, cores // CORES_PER_ISSUE)
    total = max(1, by_cores if mem is None else min(by_cores, mem // MEM_PER_ISSUE))
    return {"slots": max(0, total - running), "recommended_parallel": total, "source": "estimate"}


def test_hosts(cfg):
    options = cfg.get("resources") or {}
    hosts = options.get("hosts") or []
    if any("test_host" in h for h in hosts) or "per_agent_cores" in options or "per_agent_mem_mb" in options:
        import resources
        resources.hosts_from_config(cfg)
        resources.per_job_from_config(cfg)
    return {str(h["name"]): 0 for h in hosts if h.get("test_host")}


def capacity(cfg=None, running=0, machine=None, collect=None, admit=None, mod=_AUTO, cores=_AUTO, mem_total=_AUTO):
    cfg = cfg or {}
    mod = _resources_module() if mod is _AUTO else mod
    collect = collect or (mod.collect if mod else None)
    admit = admit or (mod.can_admit if mod else None)
    tests = test_hosts(cfg)
    if tests and (not collect or not admit):
        return {"slots": 0, "source": "resources", "hosts": [], "test_slots": tests}
    if not collect or not admit:
        return _estimate(running, cores, mem_total)
    try:
        hosts = collect(cfg)["hosts"]
    except Exception as exc:  # noqa: BLE001
        if tests or isinstance(exc, getattr(mod, "ConfigError", ())):
            raise
        return _estimate(running, cores, mem_total)
    out, total = [], 0
    for h in hosts:
        here = (h.get("name") == machine) if machine else bool(h.get("local"))
        ok, why = admit(h, cfg, running=0)
        n = max(0, int(h.get("recommended_parallel") or 0)) if ok and (here or h.get("name") in tests) else 0
        if here:
            total += n
        elif h.get("name") in tests:
            tests[h["name"]] = n
        out.append({"name": h.get("name"), "dispatch_host": here, "admit": bool(ok), "reason": why, "slots": n})
        if here and h.get("swap_warning"):
            out[-1]["swap_warning"] = h["swap_warning"]
    if tests:
        return {"slots": min(total, sum(tests.values())), "source": "resources", "hosts": out, "test_slots": tests}
    return {"slots": total, "source": "resources", "hosts": out}


def activation_blockers(waiting, fetch):
    out = set()
    for n, recorded in waiting.items():
        out.update(recorded)
        try:
            issue = fetch(n)
            reason, ids = blockers(issue, lambda m: fetch(m)["state"])
        except Exception as exc:  # noqa: BLE001
            print(f"警告：讀不到 #{n} 目前的阻擋項，沿用狀態表記錄（{type(exc).__name__}）", file=sys.stderr)
            continue
        if reason == "blocked_by":
            out.update(ids)
    return out


def plan(q, live, fetch, cap, held=None, waiting=None):
    queued = sorted(n for n, e in q["issues"].items() if e.get("status") == "queued" and not paused(e))
    deferred, skipped, info, edges = [], [], {}, {}
    held = held or {}
    blocked = next((h["reason"] for h in cap.get("hosts", [])
                    if h.get("dispatch_host") and h.get("reason") in ("api_quota", "pids")), None)

    def defer(n, reason, blk=()):
        deferred.append({"issue": n, "reason": reason, "blockers": list(blk), "hint": HINTS[reason]})

    def skip(n, reason):
        skipped.append({"issue": n, "reason": reason, "hint": SKIP_HINTS[reason]})
    for n in queued:
        h = held.get(n)
        if h and not (h == "kept" and q["issues"][n].get("retry")):
            skip(n, h)
            continue
        if blocked:
            defer(n, blocked)
            continue
        try:
            info[n] = fetch(n)
        except Exception:  # noqa: BLE001
            defer(n, "relations_unavailable")
            continue
        if str(info[n].get("state", "")).upper() == "CLOSED":
            skip(n, "closed")
            continue
        try:
            edges[n] = blockers(info[n], lambda m: (info[m] if m in info else info.setdefault(m, fetch(m)))["state"])
        except Exception:  # noqa: BLE001
            defer(n, "relations_unavailable")
    cyc = find_cycles({n: b for n, (_, b) in edges.items()})
    busy = [(m, (q["issues"].get(m) or {}).get("files") or []) for m in sorted(live)]
    slots = int(cap["slots"]) if "slots" in cap else max(0, int(cap.get("recommended_parallel") or 0) - len(live))
    ready = []
    first = activation_blockers(waiting or {}, fetch) if edges else set()
    for n in sorted(edges, key=lambda n: (n not in first, n)):
        reason, blk = edges[n]
        if n in cyc:
            defer(n, "cycle", sorted(m for m in blk if m in cyc))
            continue
        if reason:
            defer(n, reason, blk)
            continue
        files = predicted_files(info[n])
        hit = [m for m, f in busy if overlaps(files, f)]
        if hit:
            defer(n, "file_overlap", hit)
            continue
        if len(ready) >= slots:
            defer(n, "capacity")
            tests = cap.get("test_slots")
            if tests and len(ready) >= sum(tests.values()):
                deferred[-1]["reason"] += ":" + ",".join(tests)
            continue
        ready.append((n, q["issues"][n]["slug"], files))
        busy.append((n, files))
    deferred.sort(key=lambda d: d["issue"])
    return {"ready": ready, "deferred": deferred, "skipped": skipped, "capacity": cap}
