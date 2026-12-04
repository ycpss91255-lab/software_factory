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
    raise NotImplementedError


def hosts_from_config(cfg):
    return []


def per_job_from_config(cfg, cores=None, mem_mb=None):
    return {}


def parse_probe(text):
    return None


def recommend(metrics, per_job):
    return 0


def probe_host(host, per_job, run=_run, timeout=DEFAULT_SSH_TIMEOUT):
    return {}


def collect(cfg, run=_run, per_job_cores=None, per_job_mem_mb=None, ssh_timeout=None, local_only=False):
    return {"hosts": []}


def thresholds_from_config(cfg):
    return {}


def host_state(h, thresholds):
    return "ok"


def transitions(prev, result, thresholds):
    return dict(prev), []


def stderr_notify(event):
    pass


def watch(cfg, out_path, interval=DEFAULT_INTERVAL, notify=stderr_notify, run=_run, sleep=time.sleep, count=None,
          collect_fn=None, clock=time.time, **collect_kw):
    return {}


def main(argv=None, run=_run, stdout=None):
    return 0


if __name__ == "__main__":
    sys.exit(main())
