#!/usr/bin/env python3
"""資源收集與建議平行數（#80）：本機一律收集，遠端主機逐台以 ssh 查詢，每台輸出一筆 JSON。唯讀，不在任何主機寫入。

用法：resources.py --config <config.toml> [--per-job-cores N] [--per-job-mem-mb N] [--ssh-timeout 秒] [--local-only]
結束碼：0 一律（某台連不上只標在該筆，其他照常回報）；2 設定檔錯誤（例如名稱重複、缺 ssh_target）。

主機來源（設定檔）：
  本機：一律收集，名稱固定 "local"。
  [machine]：herdr 既有的遠端機器（tdd-workflow 的 --machine）；名稱用 label，連線用 ssh_target／ssh_key。
  [[resources.hosts]]：其他遠端主機，name + ssh_target（建議寫 ~/.ssh/config 的 Host 別名）+ 可省略的 ssh_key。
  設定檔只放本機、不 commit；輸出只出現名稱，不出現 ssh_target、帳號、金鑰路徑（ssh 的錯誤訊息不直接輸出，只轉成固定的原因代碼）。

輸出（協定，鍵名固定英文；#317 coordinator expand 讀這份）：
  {"per_job": {"cores": 2, "mem_mb": 4096}, "formula": "...",
   "hosts": [{"name", "local", "reachable", "reason", "cpu_cores", "load_1m", "mem_total_mb", "mem_available_mb",
              "disk_free_mb", "gpu_count", "gpu_models", "docker", "recommended_parallel"}]}
  連不上：reachable=false、reason 為原因代碼、各項數值為 null、recommended_parallel=0。
  reason 代碼：timeout、auth_failed、refused、dns、unreachable、ssh_missing、probe_failed（遠端不是 POSIX shell，
  例如 Windows cmd，或缺 /proc），以及可連但不建議派工時的 no_docker。

建議平行數（每台）：
  available_cores = max(0, cpu_cores - load_1m)
  recommended_parallel = max(0, min(floor(available_cores / per_job_cores), floor(mem_available_mb / per_job_mem_mb)))
  預設 per_job_cores = 2、per_job_mem_mb = 4096；設定檔 [resources] 或命令列可改（命令列優先）。
  遠端主機沒有可用的 docker 時建議 0（reason=no_docker）：#80 規定遠端只能在任務專用容器內工作。
  本機不受 docker 影響（目前流程在本機可不用 docker，沙箱預設關閉）。GPU 只回報，不列入公式。
磁碟可用空間指 $HOME 所在檔案系統。只支援 Linux（讀 /proc）；其他系統標為 probe_failed。

長時間監看（watch）：resources.py --config <c> --watch (--ws <ws> | --out <檔>) [--interval 30] [--count N]
  每 interval 秒（預設 30）收集一次，整筆結果加上 ts 附加到 <ws>/.box/resources.jsonl（一行一筆 JSON）。
  每台主機的狀態：ok、unreachable（連不上或探測失敗）、overloaded（過載）。狀態改變時才通知一次，同一狀態重複取樣不再通知：
    unreachable／overloaded：從其他狀態進入時通知；recovered：從 unreachable 或 overloaded 回到 ok 時通知。
    開始監看時視為 ok，所以一開始就有問題的主機會通知一次。
  過載門檻：load_1m / cpu_cores > overload_load_ratio（預設 1.0），或 mem_available_mb / mem_total_mb < overload_mem_available_ratio
  （預設 0.10）；[resources] 可改。no_docker 只影響建議平行數，不算過載。
  通知者可注入（watch(notify=…)）：預設寫到標準錯誤；#324 dashboard 可傳自己的函式並讀同一份 JSONL。
  單一主機或單次取樣出錯不會停止迴圈（該台標為 probe_error，或該次記錄 error 後繼續）。
"""
import argparse
import json
import math
import os
import subprocess
import sys
import time
import tomllib

DEFAULT_PER_JOB_CORES = 2
DEFAULT_PER_JOB_MEM_MB = 4096
DEFAULT_SSH_TIMEOUT = 10
DEFAULT_INTERVAL = 30
DEFAULT_OVERLOAD_LOAD_RATIO = 1.0
DEFAULT_OVERLOAD_MEM_AVAILABLE_RATIO = 0.10
LOCAL_NAME = "local"
FORMULA = ("recommended_parallel = max(0, min(floor(max(0, cpu_cores - load_1m) / per_job_cores), "
           "floor(mem_available_mb / per_job_mem_mb))); remote without docker -> 0")
METRICS = ("cpu_cores", "load_1m", "mem_total_mb", "mem_available_mb", "disk_free_mb", "gpu_count", "gpu_models", "docker")

# 同一支探測腳本給本機（sh -s）與遠端（ssh … sh -s）用；只讀取，不寫任何檔案
PROBE = r"""
echo "cpu_cores=$(getconf _NPROCESSORS_ONLN 2>/dev/null || nproc 2>/dev/null)"
echo "load_1m=$(cut -d' ' -f1 /proc/loadavg 2>/dev/null)"
awk '/^MemTotal:/{print "mem_total_kb="$2} /^MemAvailable:/{print "mem_available_kb="$2}' /proc/meminfo 2>/dev/null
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
echo probe_ok=1
"""


class ConfigError(ValueError):
    pass


def _run(argv, stdin, timeout):
    """回傳 (rc, stdout, stderr)；逾時 rc=None，找不到程式 rc=127。測試以假的 run 取代。"""
    try:
        r = subprocess.run(argv, input=stdin, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=timeout)
        return r.returncode, r.stdout, r.stderr
    except subprocess.TimeoutExpired:
        return None, "", ""
    except FileNotFoundError:
        return 127, "", ""


def hosts_from_config(cfg):
    """回傳 [{"name", "ssh_target", "ssh_key"}]，第一筆一定是本機（ssh_target=None）。"""
    hosts = [{"name": LOCAL_NAME, "ssh_target": None, "ssh_key": None}]
    m = cfg.get("machine") or {}
    if m.get("ssh_target"):
        hosts.append({"name": str(m.get("label") or "machine"), "ssh_target": m["ssh_target"], "ssh_key": m.get("ssh_key")})
    for i, h in enumerate((cfg.get("resources") or {}).get("hosts") or []):
        if not isinstance(h, dict) or not h.get("name") or not h.get("ssh_target"):
            raise ConfigError(f"[[resources.hosts]] 第 {i + 1} 筆缺 name 或 ssh_target")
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
    for key, v in (("per_job_cores", c), ("per_job_mem_mb", m)):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or v <= 0:
            raise ConfigError(f"{key} 必須是正數")
    return {"cores": c, "mem_mb": m}


def parse_probe(text):
    """探測輸出 → 指標 dict；缺 probe_ok 或核心數、記憶體讀不到時回傳 None。"""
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
    return {"cpu_cores": cores, "load_1m": num("load_1m", float), "mem_total_mb": total // 1024,
            "mem_available_mb": avail // 1024, "disk_free_mb": disk // 1024 if disk is not None else None,
            "gpu_count": len(gpus), "gpu_models": gpus, "docker": kv.get("docker") == "1"}


def recommend(metrics, per_job):
    avail_cores = max(0.0, metrics["cpu_cores"] - (metrics.get("load_1m") or 0.0))
    by_cpu = math.floor(avail_cores / per_job["cores"])
    by_mem = math.floor(metrics["mem_available_mb"] / per_job["mem_mb"])
    return max(0, min(by_cpu, by_mem))


def _reason(rc, stderr):
    """ssh 失敗 → 固定原因代碼；不回傳 stderr 原文（裡面有 host、帳號、IP）。"""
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
        # ssh 本身失敗是 255（或逾時、找不到 ssh）；其他結束碼或輸出缺欄位 = 連上了但跑不了探測腳本（如 Windows cmd）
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


def collect(cfg, run=_run, per_job_cores=None, per_job_mem_mb=None, ssh_timeout=None, local_only=False):
    """收集所有主機；回傳輸出 dict。設定檔錯誤丟 ConfigError。#317 的 expand 直接呼叫這個函式。"""
    per_job = per_job_from_config(cfg, per_job_cores, per_job_mem_mb)
    timeout = ssh_timeout or (cfg.get("resources") or {}).get("ssh_timeout", DEFAULT_SSH_TIMEOUT)
    hosts = hosts_from_config(cfg)
    if local_only:
        hosts = hosts[:1]
    return {"per_job": per_job, "formula": FORMULA,
            "hosts": [_safe_probe(h, per_job, run, timeout) for h in hosts]}


def _safe_probe(host, per_job, run, timeout):
    """單台主機出錯（例如假 run 丟例外）只標在該筆，不影響其他主機。"""
    try:
        return probe_host(host, per_job, run=run, timeout=timeout)
    except Exception:  # noqa: BLE001
        out = {"name": host["name"], "local": not host.get("ssh_target"), "reachable": False, "reason": "probe_error"}
        out.update({k: None for k in METRICS})
        out["recommended_parallel"] = 0
        return out


def thresholds_from_config(cfg):
    r = cfg.get("resources") or {}
    return {"load_ratio": r.get("overload_load_ratio", DEFAULT_OVERLOAD_LOAD_RATIO),
            "mem_available_ratio": r.get("overload_mem_available_ratio", DEFAULT_OVERLOAD_MEM_AVAILABLE_RATIO)}


def host_state(h, thresholds):
    """ok、unreachable 或 overloaded。"""
    if not h.get("reachable"):
        return "unreachable"
    if h.get("cpu_cores") and h.get("load_1m") is not None and h["load_1m"] / h["cpu_cores"] > thresholds["load_ratio"]:
        return "overloaded"
    if h.get("mem_total_mb") and h.get("mem_available_mb") is not None \
            and h["mem_available_mb"] / h["mem_total_mb"] < thresholds["mem_available_ratio"]:
        return "overloaded"
    return "ok"


def transitions(prev, result, thresholds):
    """純函式：prev 為 {名稱: 狀態}（新主機視為 ok）；回傳 (新狀態表, 事件清單)。只有狀態改變才產生事件。"""
    states, events = dict(prev), []
    for h in result.get("hosts", []):
        name, old, new = h["name"], prev.get(h["name"], "ok"), host_state(h, thresholds)
        states[name] = new
        if new == old:
            continue
        event = "recovered" if new == "ok" else new
        events.append({"host": name, "event": event, "from": old, "to": new, "reason": h.get("reason"),
                       "load_1m": h.get("load_1m"), "mem_available_mb": h.get("mem_available_mb")})
    return states, events


def monitor_thresholds(cfg):
    return {}


def overload_reasons(h, th):
    return []


def can_admit(host_sample, cfg):
    return True, "ok"


def stderr_notify(event):
    print(f"[resources] {event['host']}: {event['event']}（{event['from']} → {event['to']}"
          + (f"，{event['reason']}" if event.get("reason") else "") + "）", file=sys.stderr, flush=True)


def watch(cfg, out_path, interval=DEFAULT_INTERVAL, notify=stderr_notify, run=_run, sleep=time.sleep, count=None,
          collect_fn=None, clock=time.time, **collect_kw):
    """每 interval 秒取樣一次並附加到 out_path（JSONL）；狀態改變時呼叫 notify(event) 一次。count=None 表示不停。
    回傳最後的狀態表。collect_fn 預設為 collect（測試可注入）。"""
    collect_fn = collect_fn or (lambda: collect(cfg, run=run, **collect_kw))
    thresholds = thresholds_from_config(cfg)
    states, n = {}, 0
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    while count is None or n < count:
        if n:
            sleep(interval)
        n += 1
        try:
            res = collect_fn()
        except Exception as e:  # noqa: BLE001  單次取樣失敗：記錄後繼續，不停迴圈
            res, events = {"error": type(e).__name__, "hosts": []}, []
        else:
            states, events = transitions(states, res, thresholds)
        rec = dict(res, ts=clock(), events=events)
        with open(out_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        for ev in events:
            try:
                notify(ev)
            except Exception:  # noqa: BLE001  通知失敗不停迴圈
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
