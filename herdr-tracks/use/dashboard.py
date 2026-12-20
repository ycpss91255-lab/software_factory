import glob
import hashlib
import importlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import coordinator  # noqa: E402
import stuck  # noqa: E402
import herdr_space  # noqa: E402

DEFAULT_INTERVAL = 30
RESOURCE_INTERVAL = 60
ADAPTER_TIMEOUT = 10
READ_ONLY = {("agent", "list"), ("agent", "read"), ("pane", "read")}
FORGE_TTL = 120
DASH_NOTIFY = ("疑似卡住", coordinator.STUCK_APPROVAL, "疑似異常")
PHASE_ORDER = {"default": 0, "lead": 0, "builder": 1, "tester": 2, "review": 2}
CLEAR = "\x1b[H\x1b[2J"
NA = "n/a"


class ReadOnlyViolation(Exception):
    pass


def guard(run):
    def g(argv):
        argv = list(argv)
        remote = argv[:1] == ["--machine"]
        core = argv[2:] if remote else argv
        verb = tuple(core[:2])
        ok = verb in READ_ONLY
        if not remote and verb == ("notification", "show"):
            ok = True
        if not ok:
            raise ReadOnlyViolation(f"看板只讀，拒絕 herdr {' '.join(core[:2])}")
        return run(argv)
    return g


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def load_dstate(path):
    st = _read_json(path)
    if not st or not isinstance(st.get("notified"), dict):
        return {}
    if not isinstance(st.get("probes"), dict):
        st["probes"] = {}
    return st


def _write_json(path, data):
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".dashboard-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def message(row):
    return f"#{row['issue']} {row['state']}" + (f" {row['handoff_url']}" if row.get("handoff_url") else "")


def new_events(st, rows):
    first = not st.get("baselined")
    notified = st.setdefault("notified", {})
    out = []
    for r in rows:
        k, s = str(r["issue"]), r.get("state")
        if s is None or (not r.get("observed", True) and s not in coordinator.NOTIFY_STATES):
            continue
        if s in DASH_NOTIFY and notified.get(k) != s and not first:
            out.append(message(r))
        notified[k] = s
    st["baselined"] = True
    return out


def desktop_notify(msg, run, which=shutil.which, spawn=subprocess.run):
    try:
        rc, _ = run(["notification", "show", "herdr-tracks", "--body", msg])
        if rc == 0:
            return True
    except Exception:  # noqa: BLE001
        pass
    try:
        if which("notify-send"):
            spawn(["notify-send", "herdr-tracks", msg], capture_output=True, timeout=5)
            return True
    except Exception:  # noqa: BLE001
        pass
    return False


def notify(events, run, box, desktop=True, which=shutil.which):
    for m in events:
        if desktop:
            desktop_notify(m, run, which)


def list_agents(run, machine=None, code=None):
    try:
        rc, out = run((["--machine", machine] if machine else []) + ["agent", "list"])
        listed = json.loads(out)["result"]["agents"] if rc == 0 else None
    except Exception:  # noqa: BLE001
        return None
    if listed is None:
        return None
    by = {}
    for a in listed:
        name = a.get("name") or ""
        if code and not name.startswith(code + "-"):
            continue
        head = (name[len(code) + 1:] if code else name).split("-", 1)[0]
        if head[:1] == "i" and head[1:].isdigit() and "-" in name:
            by.setdefault(int(head[1:]), []).append((stuck.role_of(name), a.get("agent_status") or "unknown"))
    return by


def lead_rounds(box, n):
    st = _read_json(os.path.join(box, f"lead-{n}.state.json")) if box else None
    if not st:
        return 0, 0
    rounds = st.get("rounds") if isinstance(st.get("rounds"), dict) else {}
    review = max([int(k) for k in rounds if str(k).isdigit()] or [0])
    try:
        fix = max(0, int(st.get("fix_rounds", 0)))
    except (TypeError, ValueError):
        fix = 0
    return review, fix


def result_files(box, n):
    out = []
    for p in glob.glob(os.path.join(box, herdr_space.prefix(herdr_space.box_code(box), n) + "*.result.json")) if box else []:
        try:
            s = os.stat(p)
        except OSError:
            continue
        out.append((os.path.basename(p), s.st_mtime, s.st_mtime_ns))
    return sorted(out, key=lambda x: (x[2], x[0]))


def phase_of(agents, state):
    if state == "完成":
        return "回報"
    if not agents:
        return "-"
    others = [(r, s) for r, s in agents if r != "lead"] or agents
    working = [r for r, s in others if s == "working"] or [r for r, _ in others]
    return max(working, key=lambda r: PHASE_ORDER.get(r, 0))


def pr_state(state, review, has_build, pr=None, forge_pr_state=None):
    if state == "完成":
        return (f"PR #{pr} " if pr else "") + (forge_pr_state or "已結束（合併或關閉）")
    if review:
        return f"審查中 r{review}"
    return "已實作" if has_build else "-"


def _elapsed(now, since):
    try:
        s = int(float(now) - float(since))
    except (TypeError, ValueError):
        return "-"
    if s < 0:
        return "-"
    h, m = divmod(s // 60, 60)
    return f"{h}h{m:02d}m" if h else f"{m}m"


def _key(*parts):
    return hashlib.sha256(":".join(str(p) for p in parts).encode("utf-8")).hexdigest()[:16]


def seen_metric_keys(path):
    keys = set()
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    k = json.loads(line).get("key")
                except (ValueError, AttributeError):
                    continue
                if k:
                    keys.add(k)
    except OSError:
        pass
    return keys


def metric_records(rows, box, state_path, seen):
    out = []
    for r in rows:
        n, dispatched = r["issue"], r.get("dispatched_at")
        prev = dispatched
        for name, mt, ns in r["results"]:
            k = _key("stage", name, ns)
            if k not in seen:
                dur = int(round(mt - prev)) if isinstance(prev, (int, float)) else None
                out.append({"type": "stage", "key": k, "issue": n, "role": stuck.role_of(name.split(".", 1)[0]),
                            "start": prev, "end": mt, "duration_s": dur,
                            "review_round": r["review_round"], "fix_rounds": r["fix_rounds"]})
            prev = mt
        if r["state"] == "完成":
            end = r.get("updated")
            k = _key("total", n, dispatched)
            if k not in seen and isinstance(end, (int, float)):
                total = int(round(end - dispatched)) if isinstance(dispatched, (int, float)) else None
                out.append({"type": "total", "key": k, "issue": n, "dispatched_at": dispatched, "end": end,
                            "total_s": total, "review_rounds": r["review_round"], "fix_rounds": r["fix_rounds"],
                            "stages": len(r["results"])})
    return out


def append_metrics(path, recs):
    if not recs:
        return
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        for x in recs:
            f.write(json.dumps(x, ensure_ascii=False) + "\n")


def _call_timeout(fn, timeout):
    box = {}

    def call():
        try:
            box["v"] = fn()
        except Exception:  # noqa: BLE001
            pass
    th = threading.Thread(target=call, daemon=True)
    th.start()
    th.join(timeout)
    return box.get("v")


def resources_sample(cfg, module="resources", timeout=ADAPTER_TIMEOUT):
    try:
        collect = importlib.import_module(module).collect
    except Exception:  # noqa: BLE001
        return None
    v = _call_timeout(lambda: collect(cfg), timeout)
    return v if isinstance(v, dict) and isinstance(v.get("hosts"), list) else None


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def total_parallel(sample):
    return sum(int(h.get("recommended_parallel")) for h in sample["hosts"]
               if isinstance(h, dict) and h.get("reachable") and _num(h.get("recommended_parallel")))


def resources_summary(sample, states=None):
    if not sample:
        return NA
    hosts = [h for h in sample["hosts"] if isinstance(h, dict)]
    up = [h for h in hosts if h.get("reachable")]
    parts = []
    for h in hosts:
        name = str(h.get("name"))
        state = (states or {}).get(name) or ("ok" if h.get("reachable") else "unreachable")
        parts.append(f"{name}:{state}")
    return f"建議平行 {total_parallel(sample)}（可連 {len(up)}/{len(hosts)} 台；{' '.join(parts)}）"


def expand_summary(state_path, sample, live, module="expand", cfg=None, machine=None):
    try:
        m = importlib.import_module(module)
        if not callable(getattr(m, "plan", None)):
            return NA
        q = m.load_queue(state_path)
        queued = sum(1 for e in q["issues"].values() if isinstance(e, dict) and e.get("status") == "queued")
    except Exception:  # noqa: BLE001
        return NA
    if not sample:
        return f"排隊 {queued}、名額 {NA}"
    try:
        if callable(getattr(m, "capacity", None)):
            slots = int(m.capacity(cfg or {}, running=live, machine=machine, collect=lambda _cfg: sample)["slots"])
        else:
            slots = max(0, total_parallel(sample) - live)
    except Exception:  # noqa: BLE001
        return f"排隊 {queued}、名額 {NA}"
    return f"排隊 {queued}、名額 {slots}、可展開 {min(queued, slots)}"


def _seed_state(h, th, rs):
    if not h.get("reachable"):
        return "unreachable"
    return "overloaded" if rs.overload_reasons(h, th) else "ok"


def resource_events(st, sample, cfg, first):
    if not sample:
        return []
    stamp = sample.get("_sampled_at")
    if stamp is not None and stamp == st.get("resource_sampled_at"):
        return []
    try:
        import resources as rs
        th = rs.monitor_thresholds(cfg or {})
    except Exception:  # noqa: BLE001
        return []
    st["resource_sampled_at"] = stamp
    prev = st.get("resources") if isinstance(st.get("resources"), dict) else None
    if first or prev is None:
        st["resources"] = {str(h.get("name")): {"state": _seed_state(h, th, rs), "pending": None, "count": 0}
                           for h in sample["hosts"] if isinstance(h, dict)}
        return []
    try:
        states, evs = rs.transitions(prev, sample, th)
    except Exception:  # noqa: BLE001
        return []
    st["resources"] = states
    out = []
    for e in evs:
        detail = e.get("reason") if e["event"] == "unreachable" else ",".join(e.get("conditions") or [])
        out.append(f"資源 {e['host']} {e['event']}" + (f"（{detail}）" if detail and e["event"] != "recovered" else ""))
    return out


def default_providers(cfg=None, state_path=None, machine=None):
    return {"resources": lambda: resources_sample(cfg or {}),
            "expand": lambda sample, live: expand_summary(state_path, sample, live, cfg=cfg, machine=machine)}


def stamped(fn, clock):
    def g():
        v = fn()
        return dict(v, _sampled_at=clock()) if isinstance(v, dict) else v
    return g


def cached(fn, ttl, clock):
    memo = {}

    def g():
        t = clock()
        if "v" not in memo or t - memo["t"] >= ttl:
            memo["v"], memo["t"] = fn(), t
        return memo["v"]
    return g


def box_for(state_path, box=None, ws=None):
    if box:
        return box
    if ws:
        return os.path.join(ws, ".box")
    return os.path.dirname(os.path.abspath(state_path))


def render(rows, now, resources, expand, herdr_ok, events, warnings=(), interval=None):
    head = f"herdr-tracks 看板  {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(now))}  只讀"
    if interval is not None:
        head += f"，每 {interval} 秒刷新"
    lines = [head, f"資源與建議平行數：{resources}　可展開數（未含相依判斷）：{expand}　herdr：{'可用' if herdr_ok else '不可用'}", "",
             "| issue | 狀態 | 階段 | 輪次 | 卡住 | PR／合併 | agents | 已耗時 | 最後交接留言 |",
             "|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        agents = " ".join(f"{role}:{s}" for role, s in r["agents"]) or "-"
        lines.append(f"| #{r['issue']} | {r['state']} | {r['phase']} | r{r['review_round']} 修正 {r['fix_rounds']} | "
                     f"{r['stuck'] or '-'} | {r['pr']} | {agents} | {_elapsed(now, r.get('dispatched_at'))} | "
                     f"{r.get('handoff_url') or '-'} |")
    if not rows:
        lines.append("| - | 沒有 issue（狀態表不存在、損毀或尚未派工） | | | | | | | |")
    for m in events:
        lines.append(f"通知：{m}")
    for w in warnings:
        lines.append(f"警告：{w}")
    return "\n".join(lines) + "\n"


def forge_cached(readers, state_path, ttl, clock):
    import coordinator as co
    memo = {}

    def fg(n):
        t = clock()
        if n in memo and t - memo[n][0] < ttl:
            return memo[n][1]
        r = readers(co.StatusTable.load(state_path).rows.get(n))
        v = r(n) if r is not None else None
        memo[n] = (t, v)
        return v
    return fg


def tick(state_path, run, now, box=None, ws=None, machine=None, lim=None, desktop=True,
         which=shutil.which, providers=None, git=None, interval=None, cfg=None, forge=None):
    import coordinator as co
    g = guard(run)
    box = box_for(state_path, box, ws)
    dpath, mpath = os.path.join(box, "dashboard.json"), os.path.join(box, "metrics.jsonl")
    st = load_dstate(dpath)
    probes = st.setdefault("probes", {})
    t = co.StatusTable.load(state_path)
    lim = lim or stuck.limits()
    verdicts, unobserved = {}, set()
    for n in sorted(t.rows):
        row = t.rows[n]
        if isinstance(probes.get(str(n)), dict):
            row["probe"] = probes[str(n)]
        try:
            if co.refresh(n, g, machine, t, now, forge=forge, box=box) == "unknown":
                unobserved.add(n)
        except Exception:  # noqa: BLE001
            unobserved.add(n)
        if row.get("state") in co.LIVE_STATES:
            try:
                obs = stuck.observe(n, g, machine, ws=ws, box=box, git=git)
                if obs.get("agents") is None:
                    unobserved.add(n)
                verdicts[n] = t.check_stuck(n, obs, now, lim)
            except Exception:  # noqa: BLE001
                unobserved.add(n)
        if isinstance(row.get("probe"), dict):
            probes[str(n)] = row["probe"]
    by = list_agents(g, machine, herdr_space.code_for(ws) or herdr_space.box_code(box))
    rows = []
    for n in sorted(t.rows):
        row = t.rows[n]
        review, fix = lead_rounds(box, n)
        res = result_files(box, n)
        ag = (by or {}).get(n, [])
        rows.append({"issue": n, "state": row.get("state"), "handoff_url": row.get("handoff_url"),
                     "updated": row.get("updated"), "dispatched_at": row.get("dispatched_at"),
                     "phase": phase_of(ag, row.get("state")), "review_round": review, "fix_rounds": fix,
                     "stuck": verdicts.get(n), "agents": ag, "results": res, "observed": n not in unobserved,
                     "pr": pr_state(row.get("state"), review, any(stuck.role_of(x[0].split(".", 1)[0]) == "builder" for x in res),
                                    row.get("pr"), row.get("pr_state"))})
    providers = default_providers(cfg, state_path) if providers is None else providers
    try:
        sample = providers["resources"]() if "resources" in providers else None
    except Exception:  # noqa: BLE001
        sample = None
    first = not st.get("baselined")
    events = new_events(st, rows) + resource_events(st, sample, cfg, first)
    notify(events, g, box, desktop, which)
    warnings = []
    try:
        append_metrics(mpath, metric_records(rows, box, state_path, seen_metric_keys(mpath)))
    except OSError as e:
        warnings.append(f"指標寫入失敗（{type(e).__name__}）")
    try:
        _write_json(dpath, st)
    except OSError as e:
        warnings.append(f"看板狀態寫入失敗（{type(e).__name__}）；下次啟動只建立基準")
    live = sum(1 for r in rows if r["state"] in co.LIVE_STATES)
    try:
        expand = str(providers["expand"](sample, live)) if "expand" in providers else NA
    except Exception:  # noqa: BLE001
        expand = NA
    states = {k: v.get("state") for k, v in (st.get("resources") or {}).items() if isinstance(v, dict)}
    text = render(rows, now, resources_summary(sample, states), expand, by is not None, events, warnings, interval)
    return text, events


def add_args(p):
    p.add_argument("--state", required=True, help="coordinator 狀態表存檔路徑（只讀，不寫回）")
    p.add_argument("--ws", help="工作區根：推 box（<ws>/.box）與 worktree 最後 commit")
    p.add_argument("--box", help="box 位置（預設 <ws>/.box；沒有 --ws 時為狀態表所在資料夾）")
    p.add_argument("--machine", help="lead 所在的機器（讀取用；通知一律送本機）")
    p.add_argument("--coordinator", help="已不使用（#368、#371）：看板不通知 coordinator；保留旗標只為相容既有指令")
    p.add_argument("--interval", type=int, default=DEFAULT_INTERVAL, help="刷新間隔秒數（預設 30）")
    p.add_argument("--once", action="store_true", help="只刷新一次就結束")
    p.add_argument("--iterations", type=int, help="刷新幾次後結束（預設不結束）")
    p.add_argument("--stuck-after", action="append", default=[], metavar="ROLE=SEC", help="覆寫角色的卡住時限（同 status --stuck-after）")
    p.add_argument("--no-desktop", action="store_true", help="不送桌面通知")
    p.add_argument("--resource-interval", type=int, default=RESOURCE_INTERVAL,
                   help="資源取樣間隔秒數（預設 60；連續 3 次取樣相同才通知資源轉換）")
    p.add_argument("--config", help="設定檔（資源主機清單與門檻，交給 resources.collect；也用來讀 forge，沒給就用派工時記在狀態表的設定檔）")


def main(a, run=None, now=None, git=None, sleep=time.sleep, forge=None):
    if a.interval < 0 or a.resource_interval < 0 or (a.iterations is not None and a.iterations < 1):
        print(json.dumps({"error": "--interval、--resource-interval 不得為負，--iterations 至少 1"}, ensure_ascii=False))
        return 1
    try:
        lim = stuck.limits(dict(stuck.parse_limit(x) for x in a.stuck_after))
    except ValueError as e:
        print(json.dumps({"error": str(e)}, ensure_ascii=False))
        return 1
    cfg = {}
    if a.config:
        try:
            import tomllib
            with open(a.config, "rb") as f:
                cfg = tomllib.load(f)
        except (OSError, ValueError) as e:
            print(json.dumps({"error": f"設定檔有誤：{type(e).__name__}"}, ensure_ascii=False))
            return 1
    import coordinator as co
    run = run or co._herdr_run
    clock = (lambda: now) if now is not None else time.time
    providers = default_providers(cfg, a.state, a.machine)
    providers["resources"] = cached(stamped(providers["resources"], clock), a.resource_interval, clock)
    if forge is None:
        co.warn_missing_config(co.StatusTable.load(a.state).rows, a.config)
        forge = forge_cached(co.forge_readers(a.config), a.state, FORGE_TTL, clock)
    total = 1 if a.once else a.iterations
    i = 0
    try:
        while total is None or i < total:
            try:
                text, _ = tick(a.state, run, clock(), box=a.box, ws=a.ws, machine=a.machine,
                               lim=lim, desktop=not a.no_desktop, providers=providers, git=git, interval=a.interval, cfg=cfg,
                               forge=forge)
            except Exception as e:  # noqa: BLE001
                text = f"看板刷新失敗（{type(e).__name__}），{a.interval} 秒後重試\n"
            print((CLEAR if sys.stdout.isatty() else "") + text, end="", flush=True)
            i += 1
            if total is None or i < total:
                sleep(a.interval)
    except KeyboardInterrupt:
        return 0
    return 0
