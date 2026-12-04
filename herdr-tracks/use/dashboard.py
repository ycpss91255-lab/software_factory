"""coordinator 長時間運行的看板（#324）：`coordinator.py dashboard`。

在 herdr pane 內定期刷新（預設 30 秒），彙整所有 issue team 的狀態（#164 狀態表）、階段與輪次、卡住判定（#309）、
PR／合併（由 lead 的回報檔與 box 內的狀態檔推得，不用 gh）、各角色 agent 狀態、資源與建議平行數（#80）、可展開數（#317）。

只讀：
  - herdr 只經 guard 呼叫 agent list、agent read、pane read；通知另外只允許本機的 `agent prompt <coordinator>`
    與 `notification show`；其他呼叫（關閉、送字、啟動）一律丟 ReadOnlyViolation，不會送出。
  - 不寫回 coordinator 的狀態表（每輪重新讀取，只在記憶體內推導）；不關閉任何 agent 或 tab。
  - 自己的資料只寫 `<box>/dashboard.json`（通知去重、卡住基準）與 `<box>/metrics.jsonl`（只追加）。
通知：狀態變成完成、被擋、需要決定、疑似卡住、疑似異常時，以 `herdr agent prompt <coordinator>` 與桌面通知各送一次；
同一事件不重複（送出失敗也算送過，不每輪重試）。看板第一次啟動、或 dashboard.json 遺失或損毀時只建立基準、不補發。
效能指標：每個交接結果檔（`<box>/i<n>-*.result.json`，agent 階段結束時寫）追加一筆 stage，完成時追加一筆 total；
以檔名與修改時間的雜湊去重，去重鍵也從 metrics.jsonl 本身讀回，dashboard.json 遺失也不重複追加。
不含 token、issue 內文與 agent CLI 名稱（只記角色）。
#80、#317 以轉接層取得：模組或掛鉤不存在、丟例外或逾時都顯示 n/a，不影響看板。
"""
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

DEFAULT_INTERVAL = 30
RESOURCE_TTL = 300          # 資源資訊（可能要連別台電腦）最多每 5 分鐘取一次
ADAPTER_TIMEOUT = 10
READ_ONLY = {("agent", "list"), ("agent", "read"), ("pane", "read")}
TERMINAL = ("完成", "被擋", "需要決定", "疑似異常")
PHASE_ORDER = {"default": 0, "lead": 0, "builder": 1, "tester": 2, "review": 2}
CLEAR = "\x1b[H\x1b[2J"
NA = "n/a"


class ReadOnlyViolation(Exception):
    """看板只讀：guard 擋下的 herdr 呼叫。"""


def guard(run, coordinator_name=None):
    """包住 run(argv)：只放行讀取類呼叫；`agent prompt` 只能送給本機的 coordinator，`notification show` 只在本機。"""
    def g(argv):
        argv = list(argv)
        remote = argv[:1] == ["--machine"]
        core = argv[2:] if remote else argv
        verb = tuple(core[:2])
        ok = verb in READ_ONLY
        if not remote and verb == ("notification", "show"):
            ok = True
        if not remote and verb == ("agent", "prompt") and coordinator_name and len(core) >= 3 and core[2] == coordinator_name:
            ok = True
        if not ok:
            raise ReadOnlyViolation(f"看板只讀，拒絕 herdr {' '.join(core[:2])}")
        return run(argv)
    return g


# ---- 看板自己的狀態：通知去重與卡住基準 ----
def _read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def load_dstate(path):
    """讀 dashboard.json；不存在或損毀回空的（下一輪只建立基準，不補發通知）。"""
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
    """狀態轉換去重：每個 issue 記最後通知過的狀態；狀態進入通知類且與記錄不同才產生事件，回到進行中則重設。
    還沒建立基準（第一次、dashboard.json 遺失或損毀）只記錄不產生事件。
    這輪讀不到 herdr 的 issue（observed=False）不以非通知狀態覆蓋記錄：疑似卡住、疑似異常只在看板記憶體內推導，
    狀態檔仍寫進行中，讀不到時若重設，恢復後同一事件會再通知一次。"""
    first = not st.get("baselined")
    notified = st.setdefault("notified", {})
    out = []
    for r in rows:
        k, s = str(r["issue"]), r.get("state")
        if s is None or (not r.get("observed", True) and s not in coordinator.NOTIFY_STATES):
            continue
        if s in coordinator.NOTIFY_STATES and notified.get(k) != s and not first:
            out.append(message(r))
        notified[k] = s
    st["baselined"] = True
    return out


def desktop_notify(msg, run, which=shutil.which, spawn=subprocess.run):
    """桌面通知：先 herdr notification show，失敗再 notify-send；都沒有就安靜略過。"""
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


def notify(events, run, coordinator_name=None, desktop=True, which=shutil.which):
    for m in events:
        if coordinator_name:
            try:
                run(["agent", "prompt", coordinator_name, m])
            except Exception:  # noqa: BLE001  herdr 不可用：送過就算，不重試
                pass
        if desktop:
            desktop_notify(m, run, which)


# ---- 資料彙整 ----
def list_agents(run, machine=None):
    """唯讀：{issue: [(角色, agent_status)]}；herdr 讀不到回 None。只留角色，不留 agent CLI 名稱。"""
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
        head = name.split("-", 1)[0]
        if head[:1] == "i" and head[1:].isdigit() and "-" in name:
            by.setdefault(int(head[1:]), []).append((stuck.role_of(name), a.get("agent_status") or "unknown"))
    return by


def lead_rounds(box, n):
    """`<box>/lead-<n>.state.json`：(審查輪次, 修正輪數)；讀不到為 (0, 0)。"""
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
    """`<box>/i<n>-*.result.json`：[(檔名, 修改時間, mtime_ns)]，依時間排序；不讀內容。"""
    out = []
    for p in glob.glob(os.path.join(box, f"i{n}-*.result.json")) if box else []:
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


def pr_state(state, review, has_build):
    """不用 gh：完成回報代表 PR 已關閉（合併或關閉未合併）；有審查輪次為審查中；有 builder 結果為已實作。"""
    if state == "完成":
        return "已結束（合併或關閉）"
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
    """新的指標紀錄：每個交接結果檔一筆 stage（距上一個階段結束或派工的秒數）、完成時一筆 total（派工到完成回報）。"""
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
            try:
                end = os.stat(coordinator.report_file_for(state_path, n)).st_mtime
            except OSError:
                end = r.get("updated")
            k = _key("total", n, end)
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
    with open(path, "a", encoding="utf-8") as f:   # 只追加，不改寫既有內容
        for x in recs:
            f.write(json.dumps(x, ensure_ascii=False) + "\n")


# ---- #80、#317 轉接層 ----
def adapter(module, hook, timeout=ADAPTER_TIMEOUT):
    """呼叫 <module>.<hook>() 取一行摘要；模組或掛鉤不存在、丟例外、逾時或回傳空值都回 n/a。"""
    try:
        fn = getattr(importlib.import_module(module), hook)
    except Exception:  # noqa: BLE001  半成品模組可能丟任何例外
        return NA
    box = {}

    def call():
        try:
            box["v"] = fn()
        except Exception:  # noqa: BLE001
            pass
    th = threading.Thread(target=call, daemon=True)
    th.start()
    th.join(timeout)
    v = box.get("v")
    text = " ".join(str(v).split())[:200] if v is not None else ""
    return text or NA


def default_providers():
    return {"resources": lambda: adapter("resources", "dashboard_summary"),
            "expand": lambda: adapter("expand", "dashboard_summary")}


def _provide(providers, name):
    fn = providers.get(name)
    if fn is None:
        return NA
    try:
        return str(fn()) or NA
    except Exception:  # noqa: BLE001
        return NA


def cached(fn, ttl, clock):
    memo = {}

    def g():
        t = clock()
        if "v" not in memo or t - memo["t"] >= ttl:
            memo["v"], memo["t"] = fn(), t
        return memo["v"]
    return g


# ---- 一輪刷新 ----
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
    lines = [head, f"資源與建議平行數：{resources}　可展開數：{expand}　herdr：{'可用' if herdr_ok else '不可用'}", "",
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


def tick(state_path, run, now, box=None, ws=None, machine=None, coordinator=None, lim=None, desktop=True,
         which=shutil.which, providers=None, git=None, interval=None):
    """刷新一次：回傳 (看板文字, 這次送出的通知)。不寫回狀態表、不關閉任何東西。"""
    import coordinator as co
    g = guard(run, coordinator)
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
            if co.refresh(n, g, machine, t, now, report_file=co.report_file_for(state_path, n)) == "unknown":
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
    by = list_agents(g, machine)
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
                     "pr": pr_state(row.get("state"), review, any(stuck.role_of(x[0].split(".", 1)[0]) == "builder" for x in res))})
    events = new_events(st, rows)
    notify(events, g, coordinator, desktop, which)
    warnings = []
    try:
        append_metrics(mpath, metric_records(rows, box, state_path, seen_metric_keys(mpath)))
    except OSError as e:
        warnings.append(f"指標寫入失敗（{type(e).__name__}）")
    try:
        _write_json(dpath, st)
    except OSError as e:
        warnings.append(f"看板狀態寫入失敗（{type(e).__name__}）；下次啟動只建立基準")
    providers = default_providers() if providers is None else providers
    text = render(rows, now, _provide(providers, "resources"), _provide(providers, "expand"), by is not None,
                  events, warnings, interval)
    return text, events


# ---- 命令列 ----
def add_args(p):
    p.add_argument("--state", required=True, help="coordinator 狀態表存檔路徑（只讀，不寫回）")
    p.add_argument("--ws", help="工作區根：推 box（<ws>/.box）與 worktree 最後 commit")
    p.add_argument("--box", help="box 位置（預設 <ws>/.box；沒有 --ws 時為狀態表所在資料夾）")
    p.add_argument("--machine", help="lead 所在的機器（讀取用；通知一律送本機）")
    p.add_argument("--coordinator", help="本 coordinator 的 agent 名稱；狀態變化以 herdr agent prompt 通知它")
    p.add_argument("--interval", type=int, default=DEFAULT_INTERVAL, help="刷新間隔秒數（預設 30）")
    p.add_argument("--once", action="store_true", help="只刷新一次就結束")
    p.add_argument("--iterations", type=int, help="刷新幾次後結束（預設不結束）")
    p.add_argument("--stuck-after", action="append", default=[], metavar="ROLE=SEC", help="覆寫角色的卡住時限（同 status --stuck-after）")
    p.add_argument("--no-desktop", action="store_true", help="不送桌面通知")


def main(a, run=None, now=None, git=None, sleep=time.sleep):
    if a.interval < 0 or (a.iterations is not None and a.iterations < 1):
        print(json.dumps({"error": "--interval 不得為負、--iterations 至少 1"}, ensure_ascii=False))
        return 1
    try:
        lim = stuck.limits(dict(stuck.parse_limit(x) for x in a.stuck_after))
    except ValueError as e:
        print(json.dumps({"error": str(e)}, ensure_ascii=False))
        return 1
    import coordinator as co
    run = run or co._herdr_run
    clock = (lambda: now) if now is not None else time.time
    providers = default_providers()
    providers["resources"] = cached(providers["resources"], RESOURCE_TTL, clock)
    total = 1 if a.once else a.iterations
    i = 0
    try:
        while total is None or i < total:
            try:
                text, _ = tick(a.state, run, clock(), box=a.box, ws=a.ws, machine=a.machine, coordinator=a.coordinator,
                               lim=lim, desktop=not a.no_desktop, providers=providers, git=git, interval=a.interval)
            except Exception as e:  # noqa: BLE001  一輪失敗不中斷看板
                text = f"看板刷新失敗（{type(e).__name__}），{a.interval} 秒後重試\n"
            print((CLEAR if sys.stdout.isatty() else "") + text, end="", flush=True)
            i += 1
            if total is None or i < total:
                sleep(a.interval)
    except KeyboardInterrupt:
        return 0
    return 0
