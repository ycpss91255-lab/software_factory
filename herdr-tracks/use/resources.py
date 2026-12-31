#!/usr/bin/env python3
import argparse
import json
import math
import os
import subprocess
import sys
import time
import tomllib
from datetime import datetime

DEFAULT_PER_JOB_CORES = 2
DEFAULT_PER_JOB_MEM_MB = 4096
DEFAULT_SSH_TIMEOUT = 10
DEFAULT_INTERVAL = 30
PIDS_PER_TEAM = 400
MONITOR_DEFAULTS = {"cpu_busy_high": 80, "cpu_busy_recover": 65, "mem_available_low": 15, "mem_available_recover": 25,
                    "psi_cpu_high": 40, "psi_cpu_recover": 30, "psi_mem_high": 10, "psi_mem_recover": 5,
                    "sustain_samples": 3}
CONDITIONS = (("cpu_busy", "cpu_busy_pct", "cpu_busy_high", "cpu_busy_recover", "high"),
              ("mem_available", "mem_available_pct", "mem_available_low", "mem_available_recover", "low"),
              ("psi_cpu", "psi_cpu_some_avg10", "psi_cpu_high", "psi_cpu_recover", "high"),
              ("psi_mem", "psi_mem_some_avg10", "psi_mem_high", "psi_mem_recover", "high"))
LOCAL_NAME = "local"
FORMULA = ("recommended_parallel = max(0, min(floor(max(0, cpu_cores - load_1m) / per_job_cores), "
           "floor(mem_available_mb / per_job_mem_mb))); remote without docker -> 0; "
           f"when limited, cap at floor(pids_remaining / {PIDS_PER_TEAM})")
METRICS = ("cpu_cores", "load_1m", "mem_total_mb", "mem_available_mb", "disk_free_mb", "gpu_count", "gpu_models", "docker",
           "swap_total_mb", "swap_free_mb",
           "cpu_busy_pct", "mem_available_pct", "psi_cpu_some_avg10", "psi_mem_some_avg10",
           "pids_remaining", "pids_status")

PROBE = r"""
echo "cpu_cores=$(getconf _NPROCESSORS_ONLN 2>/dev/null || nproc 2>/dev/null)"
echo "load_1m=$(cut -d' ' -f1 /proc/loadavg 2>/dev/null)"
awk '/^MemTotal:/{print "mem_total_kb="$2} /^MemAvailable:/{print "mem_available_kb="$2}' /proc/meminfo 2>/dev/null
awk '/^SwapTotal:/{print "swap_total_kb="$2} /^SwapFree:/{print "swap_free_kb="$2}' /proc/meminfo 2>/dev/null
echo "disk_free_kb=$(df -Pk "$HOME" 2>/dev/null | awk 'NR==2{print $4}')"
if command -v nvidia-smi >/dev/null 2>&1; then
  nvidia-smi --query-gpu=name --format=csv,noheader 2>/dev/null | sed 's/^/gpu=/'
fi
if command -v docker >/dev/null 2>&1; then
  if command -v timeout >/dev/null 2>&1; then T="timeout 10"; else T=""; fi
  if $T docker info >/dev/null 2>&1; then echo docker=1; else echo docker=0; fi
else
  echo docker=0
fi
# CPU 統計讀不到時 T1、T2 為空，dt=0，不輸出 cpu_busy_pct
set -- $(awk '/^cpu /{t=0; for(i=2;i<=9&&i<=NF;i++) t+=$i; print t, $5+$6}' /proc/stat 2>/dev/null); T1=$1; I1=$2
sleep 1
set -- $(awk '/^cpu /{t=0; for(i=2;i<=9&&i<=NF;i++) t+=$i; print t, $5+$6}' /proc/stat 2>/dev/null); T2=$1; I2=$2
awk -v a="$T1" -v b="$I1" -v c="$T2" -v d="$I2" 'BEGIN{dt=c-a; if (dt>0) printf "cpu_busy_pct=%.1f\n", 100*(1-(d-b)/dt)}'
for R in cpu memory; do
  if [ -r "/proc/pressure/$R" ]; then
    awk -v r="$R" '/^some/{for(i=2;i<=NF;i++) if ($i ~ /^avg10=/) {sub(/^avg10=/, "", $i); print "psi_" r "_some_avg10=" $i}}' "/proc/pressure/$R"
  fi
done
"""
PIDS_PROBE = r"""
while IFS= read -r line; do
  case "$line" in
    0::/*)
      group="/sys/fs/cgroup${line#0::}"
      for field in max current; do
        if IFS= read -r value 2>/dev/null < "$group/pids.$field"; then
          printf 'pids_%s=%s\n' "$field" "$value"
        fi
      done
      break ;;
  esac
done 2>/dev/null < /proc/self/cgroup
"""
PROBE += PIDS_PROBE + "echo probe_ok=1\n"


class ConfigError(ValueError):
    pass


def _run(argv, stdin, timeout):
    try:
        r = subprocess.run(argv, input=stdin, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=timeout)
        return r.returncode, r.stdout, r.stderr
    except subprocess.TimeoutExpired:
        return None, "", ""
    except FileNotFoundError:
        return 127, "", ""


def hosts_from_config(cfg):
    hosts = [{"name": LOCAL_NAME, "ssh_target": None, "ssh_key": None}]
    m = cfg.get("machine") or {}
    if m.get("ssh_target"):
        hosts.append({"name": str(m.get("label") or "machine"), "ssh_target": m["ssh_target"], "ssh_key": m.get("ssh_key")})
    for i, h in enumerate((cfg.get("resources") or {}).get("hosts") or []):
        if not isinstance(h, dict) or not h.get("name") or not h.get("ssh_target"):
            raise ConfigError(f"[[resources.hosts]] 第 {i + 1} 筆缺 name 或 ssh_target")
        if not isinstance(h.get("test_host", False), bool):
            raise ConfigError(f"[[resources.hosts]] 第 {i + 1} 筆 test_host 必須是布林值")
        hosts.append({"name": str(h["name"]), "ssh_target": h["ssh_target"], "ssh_key": h.get("ssh_key")})
    seen = set()
    for h in hosts:
        if h["name"] in seen:
            raise ConfigError(f"主機名稱重複：{h['name']}（本機固定為 {LOCAL_NAME}）")
        seen.add(h["name"])
    return hosts


def per_job_from_config(cfg, cores=None, mem_mb=None):
    r = cfg.get("resources") or {}
    c = cores if cores is not None else r.get("per_job_cores", DEFAULT_PER_JOB_CORES)
    m = mem_mb if mem_mb is not None else r.get("per_job_mem_mb", DEFAULT_PER_JOB_MEM_MB)
    for key, v in (("per_job_cores", c), ("per_job_mem_mb", m),
                   ("per_agent_cores", r.get("per_agent_cores", c)), ("per_agent_mem_mb", r.get("per_agent_mem_mb", m))):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0:
            raise ConfigError(f"{key} 必須是正數")
    return {"cores": c, "mem_mb": m}


def _pids(kv):
    if kv.get("pids_max") == "max":
        return None, "unlimited"
    try:
        limit, current = int(kv["pids_max"]), int(kv["pids_current"])
    except (KeyError, ValueError):
        return None, "unavailable"
    if min(limit, current) < 0:
        return None, "unavailable"
    return max(0, limit - current), "limited"


def dispatch_pids_low(cfg, machine):
    for host in hosts_from_config(cfg):
        if host["name"] == (machine or LOCAL_NAME):
            timeout = (cfg.get("resources") or {}).get("ssh_timeout", DEFAULT_SSH_TIMEOUT)
            argv = _ssh_argv(host, timeout) if host["ssh_target"] else ["sh", "-s"]
            rc, output, _ = _run(argv, PIDS_PROBE, timeout)
            if rc == 0:
                remaining, _ = _pids(dict(line.split("=", 1) for line in output.splitlines() if "=" in line))
                return remaining is not None and remaining < PIDS_PER_TEAM
    return False


def parse_probe(text):
    kv, gpus = {}, []
    for line in text.splitlines():
        k, sep, v = line.strip().partition("=")
        if not sep:
            continue
        if k == "gpu":
            if v.strip():
                gpus.append(v.strip())
        else:
            kv[k] = v.strip()
    if kv.get("probe_ok") != "1":
        return None

    def num(key, conv):
        try:
            return conv(kv[key])
        except (KeyError, ValueError):
            return None

    cores, total, avail = num("cpu_cores", int), num("mem_total_kb", int), num("mem_available_kb", int)
    if not cores or total is None or avail is None:
        return None
    disk = num("disk_free_kb", int)
    swap_total, swap_free = num("swap_total_kb", int), num("swap_free_kb", int)
    remaining, status = _pids(kv)
    return {"cpu_cores": cores, "load_1m": num("load_1m", float), "mem_total_mb": total // 1024,
            "swap_total_mb": swap_total // 1024 if swap_total is not None else None,
            "swap_free_mb": swap_free // 1024 if swap_free is not None else None,
            "pids_remaining": remaining, "pids_status": status,
            "mem_available_mb": avail // 1024, "disk_free_mb": disk // 1024 if disk is not None else None,
            "gpu_count": len(gpus), "gpu_models": gpus, "docker": kv.get("docker") == "1",
            "cpu_busy_pct": num("cpu_busy_pct", float),
            "mem_available_pct": round(avail * 100.0 / total, 1) if total else None,
            "psi_cpu_some_avg10": num("psi_cpu_some_avg10", float), "psi_mem_some_avg10": num("psi_memory_some_avg10", float)}


def recommend(metrics, per_job):
    avail_cores = max(0.0, metrics["cpu_cores"] - (metrics.get("load_1m") or 0.0))
    by_cpu = math.floor(avail_cores / per_job["cores"])
    by_mem = math.floor(metrics["mem_available_mb"] / per_job["mem_mb"])
    slots = max(0, min(by_cpu, by_mem))
    remaining = metrics.get("pids_remaining")
    return slots if remaining is None else min(slots, remaining // PIDS_PER_TEAM)


def _reason(rc, stderr):
    if rc is None:
        return "timeout"
    if rc == 127:
        return "ssh_missing"
    e = (stderr or "").lower()
    if "permission denied" in e or "host key verification failed" in e or "too many authentication" in e:
        return "auth_failed"
    if "connection refused" in e:
        return "refused"
    if "could not resolve" in e or "name or service not known" in e:
        return "dns"
    if "timed out" in e:
        return "timeout"
    return "unreachable"


def _ssh_argv(host, timeout):
    argv = ["ssh", "-o", "BatchMode=yes", "-o", f"ConnectTimeout={timeout}"]
    if host.get("ssh_key"):
        argv += ["-i", host["ssh_key"]]
    return argv + [host["ssh_target"], "sh -s"]


def probe_host(host, per_job, run=_run, timeout=DEFAULT_SSH_TIMEOUT):
    remote = bool(host.get("ssh_target"))
    out = {"name": host["name"], "local": not remote, "reachable": False, "reason": None}
    out.update({k: None for k in METRICS})
    out["recommended_parallel"] = 0
    argv = _ssh_argv(host, timeout) if remote else ["sh", "-s"]
    rc, stdout, stderr = run(argv, PROBE, timeout + 20)
    metrics = parse_probe(stdout or "") if rc == 0 else None
    if metrics is None:
        if rc is None or (remote and rc in (127, 255)):
            out["reason"] = _reason(rc, stderr)
        else:
            out["reason"] = "probe_failed"
        return out
    out.update(metrics, reachable=True)
    if remote and not metrics["docker"]:
        out["reason"] = "no_docker"
        return out
    out["recommended_parallel"] = recommend(metrics, per_job)
    return out


def read_quota(fetch, *, env):
    buckets = {}
    for _ in range(6):
        try:
            raw = fetch(["gh", "api", "graphql", "-f", "query={rateLimit{remaining resetAt}}"], env=env)
            rate = json.loads(raw)["data"]["rateLimit"]
            remaining, reset = rate["remaining"], rate["resetAt"]
            if type(remaining) is not int or remaining < 0 or not isinstance(reset, str):
                continue
            instant = datetime.fromisoformat(reset.replace("Z", "+00:00"))
            if instant.tzinfo is None:
                continue
            buckets[instant] = min((remaining, reset), buckets.get(instant, (remaining, reset)))
        except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError, OverflowError):
            continue
    if not buckets:
        return {"remaining": None, "reset_at": None, "error": "quota_unavailable"}
    now = time.time()
    chosen = min(buckets, key=lambda t: (buckets[t][0], t.timestamp() <= now, t))
    remaining, reset = buckets[chosen]
    return {"remaining": remaining, "reset_at": reset, "error": None}


def _api_quota(lead):
    unavailable = {"remaining": None, "reset_at": None, "error": "quota_unavailable"}
    try:
        auth = subprocess.run(["gh", "auth", "token", "--user", lead],
                              capture_output=True, text=True, timeout=5)
        if auth.returncode or not auth.stdout.strip():
            return unavailable
        env = {**os.environ, "GH_TOKEN": auth.stdout.strip()}
    except (OSError, subprocess.TimeoutExpired):
        return unavailable

    def fetch(cmd, *, env):
        result = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=10)
        return result.stdout

    return read_quota(fetch, env=env)


def collect(cfg, run=_run, per_job_cores=None, per_job_mem_mb=None, ssh_timeout=None, local_only=False):
    per_job = per_job_from_config(cfg, per_job_cores, per_job_mem_mb)
    timeout = ssh_timeout or (cfg.get("resources") or {}).get("ssh_timeout", DEFAULT_SSH_TIMEOUT)
    hosts = hosts_from_config(cfg)
    if local_only:
        hosts = hosts[:1]
    r = cfg.get("resources") or {}
    local_cost = per_job
    if any(h.get("test_host") for h in r.get("hosts") or []):
        local_cost = {"cores": r.get("per_agent_cores", per_job["cores"]),
                      "mem_mb": r.get("per_agent_mem_mb", per_job["mem_mb"])}
    samples = [_safe_probe(h, local_cost if h["name"] == LOCAL_NAME else per_job, run, timeout) for h in hosts]
    for host in samples:
        decision = swap_decision(host, cfg)
        host["swap_block"] = decision.get("swap_block")
        host["swap_warning"] = decision.get("swap_warning")
    lead = cfg.get("forge", {}).get("accounts", {}).get("lead")
    if lead:
        quota = _api_quota(lead)
        for sample in samples:
            sample["api_quota"] = quota
    return {"per_job": per_job, "formula": FORMULA, "hosts": samples}


def _safe_probe(host, per_job, run, timeout):
    try:
        return probe_host(host, per_job, run=run, timeout=timeout)
    except Exception:  # noqa: BLE001
        out = {"name": host["name"], "local": not host.get("ssh_target"), "reachable": False, "reason": "probe_error"}
        out.update({k: None for k in METRICS})
        out["recommended_parallel"] = 0
        return out


def _is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def monitor_thresholds(cfg):
    r = cfg.get("resources") or {}
    th = {k: r.get(k, v) for k, v in MONITOR_DEFAULTS.items()}
    for k, v in th.items():
        if not _is_num(v):
            raise ConfigError(f"{k} 必須是數字")
    if not isinstance(th["sustain_samples"], int) or th["sustain_samples"] < 1:
        raise ConfigError("sustain_samples 必須是正整數")
    for _, _, hi, rec, direction in CONDITIONS:
        if (direction == "high" and not th[rec] < th[hi]) or (direction == "low" and not th[rec] > th[hi]):
            raise ConfigError(f"{rec} 必須在 {hi} 的安全側（遲滯）")
    return th


def pids_low(h):
    return h.get("pids_remaining") is not None and h["pids_remaining"] < PIDS_PER_TEAM


def swap_threshold(cfg):
    low = (cfg.get("resources") or {}).get("swap_free_low_mb", 512)
    if not _is_num(low) or not math.isfinite(low) or low < 0:
        raise ConfigError("swap_free_low_mb 必須是非負有限數字")
    return low


def swap_decision(h, cfg):
    low = swap_threshold(cfg)
    total, free = h.get("swap_total_mb"), h.get("swap_free_mb")
    if not _is_num(total) or not _is_num(free) or not 0 <= free <= total:
        return {"swap_block": "swap_unknown"}
    if not total or free >= low:
        return {}
    reason = f"swap_free={free}MB<{low}MB"
    th = monitor_thresholds(cfg)
    pct = h.get("mem_available_pct")
    available, memory = h.get("mem_available_mb"), h.get("mem_total_mb")
    if pct is None and _is_num(available) and _is_num(memory) and memory > 0:
        pct = available * 100 / memory
    psi = h.get("psi_mem_some_avg10", 0)
    if (_is_num(pct) and th["mem_available_low"] < pct <= 100
            and _is_num(psi) and 0 <= psi < th["psi_mem_high"]):
        return {"swap_warning": reason}
    return {"swap_block": reason}


def swap_reason(h, cfg):
    return swap_decision(h, cfg).get("swap_block")


def overload_reasons(h, th):
    out = []
    if pids_low(h):
        out.append("pids")
    for name, key, hi, _, direction in CONDITIONS:
        v = h.get(key)
        if v is None:
            continue
        if (direction == "high" and v >= th[hi]) or (direction == "low" and v <= th[hi]):
            out.append(name)
    return out


def _recovered(h, th):
    if pids_low(h):
        return False
    for _, key, _, rec, direction in CONDITIONS:
        v = h.get(key)
        if v is None:
            continue
        if (direction == "high" and not v < th[rec]) or (direction == "low" and not v > th[rec]):
            return False
    return True


def _candidate(h, current, th):
    if not h.get("reachable"):
        return "unreachable"
    if current == "overloaded":
        return "ok" if _recovered(h, th) else "overloaded"
    return "overloaded" if overload_reasons(h, th) else "ok"


def transitions(prev, result, th):
    states, events = {k: dict(v) for k, v in prev.items()}, []
    for h in result.get("hosts", []):
        name = h["name"]
        cur = states.get(name) or {"state": "ok", "pending": None, "count": 0}
        cand = _candidate(h, cur["state"], th)
        if cand == cur["state"]:
            cur = {"state": cur["state"], "pending": None, "count": 0}
        else:
            count = cur["count"] + 1 if cur["pending"] == cand else 1
            if count >= th["sustain_samples"]:
                events.append({"host": name, "event": "recovered" if cand == "ok" else cand, "from": cur["state"],
                               "to": cand, "reason": h.get("reason"), "conditions": overload_reasons(h, th),
                               "cpu_busy_pct": h.get("cpu_busy_pct"), "mem_available_pct": h.get("mem_available_pct")})
                cur = {"state": cand, "pending": None, "count": 0}
            else:
                cur = {"state": cur["state"], "pending": cand, "count": count}
        states[name] = cur
    return states, events


def can_admit(host_sample, cfg, running=None):
    h = host_sample
    remaining = h.get("api_quota", {}).get("remaining")
    minimum = (cfg.get("resources") or {}).get("api_quota_min", 100)
    if remaining is not None and remaining < minimum:
        return False, "api_quota"
    if not h.get("reachable"):
        return False, f"unreachable:{h.get('reason') or 'unknown'}"
    reasons = overload_reasons(h, monitor_thresholds(cfg))
    if reason := swap_reason(h, cfg):
        reasons.append(reason)
    if "pids" in reasons:
        return False, "pids"
    if reasons:
        return False, "overloaded:" + ",".join(reasons)
    if h.get("state") == "overloaded":
        return False, "overloaded"
    n = h.get("running_teams") if running is None else running
    if not isinstance(n, int) or isinstance(n, bool) or n < 0:
        return False, "running_unknown"
    rp = h.get("recommended_parallel")
    if not _is_num(rp) or rp <= n:
        return False, "no_capacity"
    return True, "ok"


def local_sample(cfg):
    host = probe_host(hosts_from_config(cfg)[0], per_job_from_config(cfg))
    return dict(host, running_teams=0)


def wait_until_admit(sample_fn, cfg, timeout=300, interval=DEFAULT_INTERVAL, sleep=time.sleep, clock=time.monotonic):
    deadline = clock() + timeout
    while True:
        reason = swap_reason(sample_fn(), cfg)
        if reason is None:
            return True, "ok"
        left = deadline - clock()
        if left <= 0:
            return False, reason
        print(f"等待資源恢復，剩餘 {left:.0f} 秒，原因 {reason}", file=sys.stderr)
        sleep(min(interval, left))


def stderr_notify(event):
    print(f"[resources] {event['host']}: {event['event']}（{event['from']} → {event['to']}"
          + (f"，{event['reason']}" if event.get("reason") else "") + "）", file=sys.stderr, flush=True)


def watch(cfg, out_path, interval=DEFAULT_INTERVAL, notify=stderr_notify, run=_run, sleep=time.sleep, count=None,
          collect_fn=None, clock=time.time, **collect_kw):
    collect_fn = collect_fn or (lambda: collect(cfg, run=run, **collect_kw))
    thresholds = monitor_thresholds(cfg)
    states, n = {}, 0
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    while count is None or n < count:
        if n:
            sleep(interval)
        n += 1
        try:
            res = collect_fn()
        except Exception as e:  # noqa: BLE001
            res, events = {"error": type(e).__name__, "hosts": []}, []
        else:
            states, events = transitions(states, res, thresholds)
        rec = dict(res, ts=clock(), events=events, states={k: v["state"] for k, v in states.items()})
        with open(out_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        for ev in events:
            try:
                notify(ev)
            except Exception:  # noqa: BLE001
                pass
    return states


def main(argv=None, run=_run, stdout=None):
    stdout = stdout or sys.stdout
    ap = argparse.ArgumentParser(description="收集主機資源與建議平行數（#80），輸出 JSON")
    ap.add_argument("--config", required=True)
    ap.add_argument("--per-job-cores", type=float)
    ap.add_argument("--per-job-mem-mb", type=int)
    ap.add_argument("--ssh-timeout", type=int)
    ap.add_argument("--local-only", action="store_true")
    ap.add_argument("--watch", action="store_true", help="長時間監看：定期取樣、附加到 JSONL、狀態改變時通知")
    ap.add_argument("--interval", type=float, default=DEFAULT_INTERVAL, help="watch 取樣間隔秒數（預設 30）")
    ap.add_argument("--count", type=int, help="watch 取樣次數（預設不停）")
    ap.add_argument("--ws", help="工作區；watch 預設寫 <ws>/.box/resources.jsonl")
    ap.add_argument("--out", help="watch 的 JSONL 路徑（優先於 --ws）")
    a = ap.parse_args(argv)
    kw = dict(per_job_cores=a.per_job_cores, per_job_mem_mb=a.per_job_mem_mb, ssh_timeout=a.ssh_timeout,
              local_only=a.local_only)
    if a.watch:
        out = a.out or (os.path.join(a.ws, ".box", "resources.jsonl") if a.ws else None)
        if not out:
            print("--watch 需要 --ws 或 --out", file=sys.stderr)
            return 2
        try:
            with open(a.config, "rb") as f:
                cfg = tomllib.load(f)
            per_job_from_config(cfg, a.per_job_cores, a.per_job_mem_mb)
            monitor_thresholds(cfg)
            swap_threshold(cfg)
            hosts_from_config(cfg)
        except (OSError, tomllib.TOMLDecodeError, ConfigError) as e:
            print(f"設定檔錯誤：{e}", file=sys.stderr)
            return 2
        try:
            watch(cfg, out, interval=a.interval, run=run, count=a.count, **kw)
        except KeyboardInterrupt:
            pass
        return 0
    try:
        with open(a.config, "rb") as f:
            cfg = tomllib.load(f)
        res = collect(cfg, run=run, **kw)
    except (OSError, tomllib.TOMLDecodeError, ConfigError) as e:
        print(f"設定檔錯誤：{e}", file=sys.stderr)
        return 2
    json.dump(res, stdout, ensure_ascii=False, indent=2)
    stdout.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
