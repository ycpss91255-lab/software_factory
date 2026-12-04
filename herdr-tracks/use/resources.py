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
              "disk_free_mb", "gpu_count", "gpu_models", "docker", "cpu_busy_pct", "mem_available_pct",
              "psi_cpu_some_avg10", "psi_mem_some_avg10", "recommended_parallel"}]}
  cpu_busy_pct：/proc/stat 間隔 1 秒兩次讀取的差值；psi_*：/proc/pressure/{cpu,memory} 的 some avg10，檔案不存在時為 null。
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
  每 interval 秒（預設 30）收集一次，整筆結果加上 ts、events、states 附加到 <ws>/.box/resources.jsonl（一行一筆 JSON）。
  判定全由程式規則決定（owner 決定），不靠 agent 判斷。每台狀態：ok、overloaded、unreachable（連不上或探測失敗）。
  過載條件（任一成立）：cpu_busy_pct >= cpu_busy_high(80)、mem_available_pct <= mem_available_low(15)、
    psi_cpu_some_avg10 >= psi_cpu_high(40)、psi_mem_some_avg10 >= psi_mem_high(10)；指標為 null（例如沒有 PSI）就略過該條。
  恢復條件（遲滯，全部成立）：cpu_busy_pct < cpu_busy_recover(65)、mem_available_pct > mem_available_recover(25)、
    psi_cpu < psi_cpu_recover(30)、psi_mem < psi_mem_recover(5)。介於兩組門檻之間維持原狀態。
  連續視窗：候選狀態要連續 sustain_samples(3) 次取樣都相同才真正換狀態（含 unreachable 與恢復），中途不同就重新計數，避免抖動。
  換狀態時通知一次（unreachable、overloaded，或回到 ok 的 recovered）；開始監看時視為 ok。以上門檻都在 [resources] 可改，
  恢復門檻必須在過載門檻的安全側、sustain_samples 為正整數，否則結束碼 2。no_docker 只影響建議平行數，不算過載。
  通知者可注入（watch(notify=…)）：預設寫到標準錯誤；#324 dashboard 可傳自己的函式並讀同一份 JSONL。
  單一主機或單次取樣出錯不會停止迴圈（該台標為 probe_error，或該次記錄 error 後繼續）；通知失敗也不停。

准入規則（#317 expand 使用）：can_admit(host_sample, cfg, running=None) -> (bool, reason)
  host_sample 是 hosts 的一筆（可帶 watch 的 state 與 running_teams）。只有可連、未過載、且
  recommended_parallel > 目前在該台執行的 issue team 數時才准入。過載 = watch 狀態為 overloaded，或這筆取樣本身達到過載條件。
  執行中 team 數由 running= 或 host_sample["running_teams"] 提供；兩者都沒有或不是非負整數就拒絕（running_unknown）。
  reason：ok、unreachable:<原因>、overloaded[:<條件>]、running_unknown、no_capacity。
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
# 監看門檻預設（owner 決定）
MONITOR_DEFAULTS = {"cpu_busy_high": 80, "cpu_busy_recover": 65, "mem_available_low": 15, "mem_available_recover": 25,
                    "psi_cpu_high": 40, "psi_cpu_recover": 30, "psi_mem_high": 10, "psi_mem_recover": 5,
                    "sustain_samples": 3}
# (條件名, 指標, 過載門檻鍵, 恢復門檻鍵, 方向)：high = 數值越高越糟；low = 越低越糟
CONDITIONS = (("cpu_busy", "cpu_busy_pct", "cpu_busy_high", "cpu_busy_recover", "high"),
              ("mem_available", "mem_available_pct", "mem_available_low", "mem_available_recover", "low"),
              ("psi_cpu", "psi_cpu_some_avg10", "psi_cpu_high", "psi_cpu_recover", "high"),
              ("psi_mem", "psi_mem_some_avg10", "psi_mem_high", "psi_mem_recover", "high"))
LOCAL_NAME = "local"
FORMULA = ("recommended_parallel = max(0, min(floor(max(0, cpu_cores - load_1m) / per_job_cores), "
           "floor(mem_available_mb / per_job_mem_mb))); remote without docker -> 0")
METRICS = ("cpu_cores", "load_1m", "mem_total_mb", "mem_available_mb", "disk_free_mb", "gpu_count", "gpu_models", "docker",
           "cpu_busy_pct", "mem_available_pct", "psi_cpu_some_avg10", "psi_mem_some_avg10")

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
            "gpu_count": len(gpus), "gpu_models": gpus, "docker": kv.get("docker") == "1",
            "cpu_busy_pct": num("cpu_busy_pct", float),
            "mem_available_pct": round(avail * 100.0 / total, 1) if total else None,
            "psi_cpu_some_avg10": num("psi_cpu_some_avg10", float), "psi_mem_some_avg10": num("psi_memory_some_avg10", float)}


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


def _is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def monitor_thresholds(cfg):
    """[resources] 的監看門檻（未寫的用 MONITOR_DEFAULTS）；恢復門檻不在安全側、型別錯誤丟 ConfigError。"""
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


def overload_reasons(h, th):
    """這筆取樣達到的過載條件名稱（依 CONDITIONS 順序）；指標為 null 就略過。"""
    out = []
    for name, key, hi, _, direction in CONDITIONS:
        v = h.get(key)
        if v is None:
            continue
        if (direction == "high" and v >= th[hi]) or (direction == "low" and v <= th[hi]):
            out.append(name)
    return out


def _recovered(h, th):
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
    """純函式：prev 為 {名稱: {"state", "pending", "count"}}（新主機視為 ok）；回傳 (新狀態表, 事件清單)。
    候選狀態連續 th["sustain_samples"] 次相同才換狀態，換的那一次產生一個事件。"""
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
    """准入規則（純函式，#317 expand）：可連、未過載、recommended_parallel > 執行中的 issue team 數才准入。"""
    h = host_sample
    if not h.get("reachable"):
        return False, f"unreachable:{h.get('reason') or 'unknown'}"
    reasons = overload_reasons(h, monitor_thresholds(cfg))
    if reasons:
        return False, "overloaded:" + ",".join(reasons)
    if h.get("state") == "overloaded":
        return False, "overloaded"
    n = h.get("running_teams") if running is None else running
    if not isinstance(n, int) or isinstance(n, bool) or n < 0:
        return False, "running_unknown"   # 不知道執行中 team 數就拒絕（fail closed），不當成 0
    rp = h.get("recommended_parallel")
    if not _is_num(rp) or rp <= n:
        return False, "no_capacity"
    return True, "ok"


def stderr_notify(event):
    print(f"[resources] {event['host']}: {event['event']}（{event['from']} → {event['to']}"
          + (f"，{event['reason']}" if event.get("reason") else "") + "）", file=sys.stderr, flush=True)


def watch(cfg, out_path, interval=DEFAULT_INTERVAL, notify=stderr_notify, run=_run, sleep=time.sleep, count=None,
          collect_fn=None, clock=time.time, **collect_kw):
    """每 interval 秒取樣一次並附加到 out_path（JSONL）；狀態改變時呼叫 notify(event) 一次。count=None 表示不停。
    回傳最後的狀態表。collect_fn 預設為 collect（測試可注入）。"""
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
        except Exception as e:  # noqa: BLE001  單次取樣失敗：記錄後繼續，不停迴圈
            res, events = {"error": type(e).__name__, "hosts": []}, []
        else:
            states, events = transitions(states, res, thresholds)
        rec = dict(res, ts=clock(), events=events, states={k: v["state"] for k, v in states.items()})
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
            monitor_thresholds(cfg)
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
