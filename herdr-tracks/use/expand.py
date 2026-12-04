"""以 token 換時間（#317）：決定哪些排隊中的 issue 現在就能開工，由 coordinator 一次全部派出。

能開工的條件全部由程式判斷，不靠 agent 記憶或提示：
1. 相依（GraphQL 唯讀查詢）：未關閉的 `Blocked by`，取 GitHub 關係與內文「Blocked by」行（issue 模板的相關段落）的聯集；
   自己底下未關閉的 sub-issue（parent 等子 issue）。同一 parent 下的順序不算相依（owner 決定，#317）。
   讀不到關係或內文列出的 issue 查不到狀態就延後，不猜成「沒有相依」。
2. 循環相依（排隊中的 issue 互相 Blocked by）一個都不派，原因標成 cycle，由 owner 解除其中一條。
3. 預估改動檔案：取 issue 標題與內文中的路徑字樣（只做字面比對，不解讀內文）；與進行中或本次已選的 issue 重疊就延後；
   抓不到任何路徑視為不衝突（之後以 merge 解衝突）。
4. 資源：見 capacity()（#80 的 resources.collect＋can_admit；只算派工主機，不再減進行中數）；名額用完的延後。

佇列存在狀態表旁的 `<state 去副檔名>.queue.json`：派工共用選項與每個 issue 的 slug、狀態（queued／dispatched／failed）、
預估檔案。只含編號、slug、路徑與選項，不含 token 與內文。
"""
import json
import os
import re
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))

QUERY = ("query($owner:String!,$name:String!,$number:Int!){repository(owner:$owner,name:$name){issue(number:$number){"
         "number state title body blockedBy(first:100){nodes{number state}} subIssues(first:100){nodes{number state}}}}}")

HINTS = {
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
}

PATH_RE = re.compile(r"(?<![\w/.:-])((?:[\w.-]+/)*[\w-][\w.-]*\.(?:py|md|toml|sh|json|txt|ya?ml|cfg|ini))(?![\w/-])", re.A)


# ---- issue 規格與佇列 ----
def parse_specs(text):
    """`12:slug-a,13,14:slug-c` → [(12, "slug-a"), (13, "issue"), (14, "slug-c")]；格式錯誤丟 ValueError。"""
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


def save_queue(state, q):
    path = queue_path(state)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".queue-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"options": q["options"], "issues": {str(k): v for k, v in q["issues"].items()}}, f, ensure_ascii=False)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def enqueue(q, specs, options):
    """加入（或重新排入）issue；共用選項以最新一次為準。先前啟動失敗（failed）的記下 retry：
    狀態表雖是「被擋」（整組保留），重新排入時仍可重試。"""
    q["options"] = dict(options)
    for n, slug in specs:
        prev = q["issues"].get(n) or {}
        q["issues"][n] = {"slug": slug, "status": "queued", "files": prev.get("files"), "retry": prev.get("status") == "failed"}
    return q


# ---- GitHub 關係 ----
def relations(gh, repo, n):
    """以 gh（唯讀 GraphQL）取一個 issue 的狀態、標題、內文與相依關係；失敗丟例外。"""
    owner, name = repo.split("/", 1)
    out = gh("api", "graphql", "-f", f"query={QUERY}", "-f", f"owner={owner}", "-f", f"name={name}", "-F", f"number={n}")
    issue = json.loads(out)["data"]["repository"]["issue"]
    if not issue:
        raise ValueError(f"找不到 issue #{n}")
    return issue


def _open(nodes):
    return [x["number"] for x in ((nodes or {}).get("nodes") or []) if str(x.get("state", "")).upper() == "OPEN"]


BLOCKED_LINE = re.compile(r"blocked\s*by\s*[:：]?(.*)", re.I)


def body_blockers(issue):
    """內文「Blocked by」行（issue 模板的相關段落，例如「Blocked by：#280（…）、#236／#250」）列出的 issue 編號。"""
    out = set()
    for line in (issue.get("body") or "").splitlines():
        m = BLOCKED_LINE.search(line)
        if m:
            out.update(int(x) for x in re.findall(r"#(\d+)", m.group(1)))
    out.discard(issue["number"])
    return sorted(out)


def blockers(issue, state_of=None):
    """回傳 (原因, 未完成的阻擋 issue)；沒有相依回傳 (None, [])。Blocked by 取 GitHub 關係與內文 Blocked by 行的聯集；
    內文列出的 issue 以 state_of(m) 查狀態（失敗丟例外，由 plan 延後）。同一 parent 下的順序不算相依。"""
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


def find_cycles(edges):
    """edges: {n: [阻擋 n 的 issue]}（只含排隊中的 issue）。回傳落在循環上的 issue 集合。"""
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


# ---- 預估改動檔案 ----
def predicted_files(issue):
    text = f"{issue.get('title') or ''}\n{issue.get('body') or ''}"
    return sorted({p[2:] if p.startswith("./") else p for p in PATH_RE.findall(text)})


def _same(a, b):
    return a == b or a.endswith("/" + b) or b.endswith("/" + a)


def overlaps(a, b):
    return bool(a) and bool(b) and any(_same(x, y) for x in a for y in b)


# ---- 資源（#80：use/resources.py）----
_AUTO = object()
GIB = 1024 ** 3
CORES_PER_ISSUE = 2     # 退回估算用：一個 issue team（lead＋builder＋reviewer／tester）的用量，與 resources 的預設 per_job 相同
MEM_PER_ISSUE = 4 * GIB


def _resources_module():
    try:
        import resources
        return resources
    except Exception:  # noqa: BLE001  匯入失敗才退回估算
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
    """退回估算（resources 匯入或 collect 失敗時）：min(總核心數 // 2, 總記憶體 // 4 GiB)，至少 1，再減進行中數。"""
    cores = (os.cpu_count() or 1) if cores is _AUTO else cores
    mem = _mem_total() if mem_total is _AUTO else mem_total
    by_cores = max(1, cores // CORES_PER_ISSUE)
    total = max(1, by_cores if mem is None else min(by_cores, mem // MEM_PER_ISSUE))
    return {"slots": max(0, total - running), "recommended_parallel": total, "source": "estimate"}


def capacity(cfg=None, running=0, machine=None, collect=None, admit=None, mod=_AUTO, cores=_AUTO, mem_total=_AUTO):
    """現在還能再開幾個 issue（slots）。直接呼叫 #80 的 resources.collect(cfg)（本機加設定檔中的主機）：
    - 名額只算派工所在的主機（有 machine 就是該 label，否則本機）；其他主機只列出、名額 0，直到 dispatch 能指定主機。
    - recommended_parallel 以目前可用資源計算，已反映執行中的團隊：can_admit(host, cfg, running=0) 只當過載閘門，
      准入時名額 = recommended_parallel，不再減去進行中數（避免扣兩次）。
    resources 匯入失敗或 collect 失敗才退回本機總量估算（總量估算才減進行中數）。"""
    cfg = cfg or {}
    mod = _resources_module() if mod is _AUTO else mod
    collect = collect or (mod.collect if mod else None)
    admit = admit or (mod.can_admit if mod else None)
    if not collect or not admit:
        return _estimate(running, cores, mem_total)
    try:
        hosts = collect(cfg)["hosts"]
    except Exception:  # noqa: BLE001  設定錯誤或收集失敗：退回估算
        return _estimate(running, cores, mem_total)
    out, total = [], 0
    for h in hosts:
        here = (h.get("name") == machine) if machine else bool(h.get("local"))
        ok, why = admit(h, cfg, running=0)
        n = max(0, int(h.get("recommended_parallel") or 0)) if (ok and here) else 0
        total += n
        out.append({"name": h.get("name"), "dispatch_host": here, "admit": bool(ok), "reason": why, "slots": n})
    return {"slots": total, "source": "resources", "hosts": out}


# ---- 計畫 ----
def plan(q, live, fetch, cap, held=None):
    """q：佇列；live：進行中的 issue 編號集合；fetch(n)→issue 關係（失敗丟例外）；cap：capacity() 的結果；
    held：狀態表中不得再啟動的 issue {n: "in_progress"|"kept"|"done"}（kept 在 retry 時放行）。
    回傳 {"ready": [(n, slug, files)], "deferred": [...], "skipped": [{"issue","reason","hint"}], "capacity": cap}。"""
    queued = sorted(n for n, e in q["issues"].items() if e.get("status") == "queued")
    deferred, skipped, info, edges = [], [], {}, {}
    held = held or {}

    def defer(n, reason, blk=()):
        deferred.append({"issue": n, "reason": reason, "blockers": list(blk), "hint": HINTS[reason]})

    def skip(n, reason):
        skipped.append({"issue": n, "reason": reason, "hint": SKIP_HINTS[reason]})
    for n in queued:
        h = held.get(n)
        if h and not (h == "kept" and q["issues"][n].get("retry")):
            skip(n, h)
            continue
        try:
            info[n] = fetch(n)
        except Exception:  # noqa: BLE001  讀不到就延後，不猜
            defer(n, "relations_unavailable")
            continue
        if str(info[n].get("state", "")).upper() == "CLOSED":
            skip(n, "closed")
            continue
        try:
            edges[n] = blockers(info[n], lambda m: (info[m] if m in info else info.setdefault(m, fetch(m)))["state"])
        except Exception:  # noqa: BLE001  內文列出的 issue 查不到狀態：延後，不猜
            defer(n, "relations_unavailable")
    cyc = find_cycles({n: b for n, (_, b) in edges.items()})
    busy = [(m, (q["issues"].get(m) or {}).get("files") or []) for m in sorted(live)]
    slots = int(cap["slots"]) if "slots" in cap else max(0, int(cap.get("recommended_parallel") or 0) - len(live))
    ready = []
    for n in sorted(edges):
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
            continue
        ready.append((n, q["issues"][n]["slug"], files))
        busy.append((n, files))
    deferred.sort(key=lambda d: d["issue"])
    return {"ready": ready, "deferred": deferred, "skipped": skipped, "capacity": cap}
