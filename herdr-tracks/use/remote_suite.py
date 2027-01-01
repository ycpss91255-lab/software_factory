#!/usr/bin/env python3
import argparse
from contextlib import contextmanager
import io
import json
import math
import os
import re
from pathlib import PurePosixPath
import shlex
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import tomllib
import uuid
from urllib.parse import urlsplit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import resources  # noqa: E402

REQUIRED_KEYS = ("ssh_target", "tmp_dir", "max_parallel", "tmpfs_mb", "memory_mb")
POSITIVE_INT_KEYS = ("min_parallel", "max_parallel", "tmpfs_mb", "memory_mb", "max_connections", "max_prepare")
REQUIRED_TOOLS = ("sh", "unshare", "mount", "tar", "timeout", "python3", "git", "cat",
                  "mkdir", "rmdir", "sleep", "id", "awk", "cut", "nice")
RUN_PREFIX = "ht-remote-"
RECONNECT_DELAY = 1
CONFIRM_ATTEMPTS = 3
SAFE_ENV_KEYS = {"HOME", "PATH", "LANG", "USER", "TZ", "SYSTEMROOT", "TEMP", "TMP", "SSH_AUTH_SOCK"}

SHARED_LINK_SCRIPT = r"""
exec 3<&0
"$@" </dev/null 3<&- &
p=$!
( cat <&3; kill "$p" ) >/dev/null 2>&1 &
exec 3<&-
wait "$p"
"""

STALE_CLEANUP_PY = r"""
import os, re, sys, time
base, prefix, age = sys.argv[1], sys.argv[2], float(sys.argv[3])
if not os.path.isdir(base):
    sys.exit(0)
cutoff = time.time() - age
candidates = {}
run_name = re.compile(re.escape(prefix) + r"[0-9a-f]{12}")
for entry in os.scandir(base):
    if not run_name.fullmatch(entry.name) or not entry.is_dir(follow_symlinks=False):
        continue
    try:
        info = entry.stat(follow_symlinks=False)
        if info.st_uid == os.getuid() and info.st_mtime < cutoff:
            candidates[os.fsencode(entry.path)] = info
    except OSError:
        continue
if not candidates:
    sys.exit(0)
try:
    os.stat("/proc/self/cmdline")
    for proc in os.scandir("/proc"):
        if not proc.name.isdigit():
            continue
        try:
            if proc.stat().st_uid != os.getuid():
                continue
            with open(proc.path + "/cmdline", "rb") as stream:
                cmd = stream.read()
        except (FileNotFoundError, ProcessLookupError):
            continue
        for path in list(candidates):
            if b"/" + os.path.basename(path) in cmd:
                del candidates[path]
        if not candidates:
            sys.exit(0)
except OSError:
    sys.exit(0)
for path, info in candidates.items():
    try:
        current = os.stat(path, follow_symlinks=False)
        if os.path.samestat(info, current) and current.st_mtime < cutoff:
            os.rmdir(path)
    except OSError:
        pass
"""

INNER_USER_SCRIPT = r"""
mem_kb=$1
shift
if ! ulimit -v "$mem_kb" 2>&1; then
  printf 'remote_test: ulimit -v %s failed\n' "$mem_kb" >&2
  exit 125
fi
printf '1' >&5 2>/dev/null || true
exec 5>&-
exec "$@"
"""

INNER_NS_SCRIPT = r"""
run=$1
tmpfs_mb=$2
mem_kb=$3
parallel=$4
uid=$5
gid=$6
user_script=$7
shift 7
mount -t tmpfs -o "size=${tmpfs_mb}m,mode=0700,nosuid,nodev" tmpfs "$run" || {
  printf 'remote_test: mount tmpfs failed\n' >&2
  exit 125
}
export HOME="$run/profile"
mkdir -p "$run/repo" "$run/tmp" "$HOME/.cache" "$HOME/.config" "$HOME/.local/share" || {
  printf 'remote_test: mkdir workspace failed\n' >&2
  exit 125
}
tar -xf - --no-same-owner -C "$run/repo" <&3 || {
  printf 'remote_test: tar extract failed\n' >&2
  exit 125
}
export TMPDIR="$run/tmp"
export TEMP="$run/tmp"
export TMP="$run/tmp"
export XDG_CACHE_HOME="$HOME/.cache"
export XDG_CONFIG_HOME="$HOME/.config"
export XDG_DATA_HOME="$HOME/.local/share"
export HERDR_REMOTE_PARALLEL="$parallel"
export HERDR_REMOTE_MEMORY_MB="$((mem_kb / 1024))"
export MALLOC_ARENA_MAX=2
export GIT_CONFIG_NOSYSTEM=1
unset GH_TOKEN GITHUB_TOKEN GIT_ASKPASS SSH_ASKPASS
git -c init.defaultBranch=main -c pack.threads=1 -C "$run/repo" init -q || {
  printf 'remote_test: git init failed\n' >&2
  exit 125
}
git -C "$run/repo" config user.name test || exit 125
git -C "$run/repo" config user.email test@example.invalid || exit 125
git -C "$run/repo" add -A || {
  printf 'remote_test: git add failed\n' >&2
  exit 125
}
git -C "$run/repo" commit -q --allow-empty -m snapshot || {
  printf 'remote_test: git commit failed\n' >&2
  exit 125
}
cd "$run/repo" || exit 125
unshare -U --map-user="$uid" --map-group="$gid" sh -c "$user_script" _ "$mem_kb" "$@" </dev/null 3<&- 4>&- &
t=$!
exec 4>&- 5>&-
( cat <&3 >/dev/null; kill -KILL "$t" ) 2>/dev/null &
wait "$t"
exit $?
"""

REMOTE_EXEC_SCRIPT = r"""
set -u
base=$1
run=$2
limit=$3
tmpfs_mb=$4
mem_kb=$5
parallel=$6
ns_script=$7
user_script=$8
shift 8
had=1
if [ ! -d "$base" ]; then
  if mkdir "$base" 2>/dev/null; then
    had=0
  elif [ ! -d "$base" ]; then
    printf 'remote_test: cannot create tmp_dir, check that its parent exists and is writable\n' >&2
    exit 125
  fi
fi
mkdir "$run" || {
  [ "$had" = 1 ] || rmdir "$base" 2>/dev/null || true
  printf 'remote_test: mkdir run failed\n' >&2
  exit 125
}
if [ "$had" = 1 ] && python3 -I -c '
import os, sys
base = sys.argv[1]
if not any(entry.path != sys.argv[2] and entry.name.startswith("ht-remote-") for entry in os.scandir(base)):
    sys.exit(1)
with open("/proc/%d/cmdline" % os.getppid(), "rb") as stream:
    parent = stream.read().split(b"\0")
for proc in os.scandir("/proc"):
    if not proc.name.isdigit():
        continue
    try:
        if proc.stat().st_uid != os.getuid() or not os.path.samefile(proc.path + "/fd/6", base):
            continue
        with open(proc.path + "/cmdline", "rb") as stream:
            args = stream.read().split(b"\0")
        if len(args) > 5 and args[1:4] == parent[1:4] and args[5] != os.fsencode(sys.argv[2]):
            sys.exit(0)
    except OSError:
        continue
sys.exit(1)
' "$base" "$run"; then
  had=0
fi
if [ "$had" = 0 ]; then
  exec 6<"$base"
  base=$(cd -P "$base" && pwd -P) || had=1
fi
cleanup() {
  for _ in 1 2 3 4 5; do
    [ ! -e "$run" ] && break
    rmdir "$run" 2>/dev/null && break
    sleep 0.1
  done
  [ "$had" = 1 ] || rmdir "$base" 2>/dev/null || true
}
trap cleanup EXIT
trap '' HUP PIPE
trap 'exit 143' TERM
trap 'exit 130' INT
exec 3<&0
exec 4>&1
started=$(
  nice -n 10 timeout -k 3 "$limit" unshare -rm --pid --fork --kill-child --mount-proc \
    sh -c "$ns_script" _ "$run" "$tmpfs_mb" "$mem_kb" "$parallel" "$(id -u)" "$(id -g)" "$user_script" "$@" \
    5>&1 1>&4 6<&-
)
rc=$?
exec 4>&-
if [ -z "$started" ] && [ "$rc" -ne 0 ]; then
  printf 'remote_test: setup failed (exit %s)\n' "$rc" >&2
  exit 125
fi
exit "$rc"
"""

BATCH_PY = r"""
import json, os, subprocess, sys, threading
from concurrent.futures import ThreadPoolExecutor
lock = threading.Lock()
def run(item):
    index, command = item
    try:
        proc = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                              encoding="utf-8", errors="replace")
        code, output = proc.returncode, proc.stdout + proc.stderr
    except OSError as exc:
        code, output = 127, str(exc)
    with lock:
        print(json.dumps([index, code, output]), flush=True)
threading.stack_size(1 << 20)
with ThreadPoolExecutor(int(os.environ["HERDR_REMOTE_PARALLEL"])) as pool:
    list(pool.map(run, enumerate(json.loads(sys.argv[1]))))
"""

VERIFY_CLEAN_SCRIPT = r"""
run=$1
for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20; do
  [ ! -e "$run" ] && exit 0
  sleep 0.1
done
[ ! -e "$run" ] && exit 0
printf 'RESIDUE_DIR=%s\n' "$run"
exit 1
"""


class RemoteTestError(ValueError):
    exit_code = 78

    def __init__(self, message, *, stdout="", stderr="", signum=None):
        super().__init__(message)
        self.stdout = stdout
        self.stderr = stderr
        self.signum = signum


class RemoteConfigError(RemoteTestError):
    pass


class RemoteUnavailableError(RemoteTestError):
    exit_code = 75


class RemoteDisconnectError(RemoteTestError):
    exit_code = 75


class RemoteCleanupError(RemoteTestError):
    pass


class RemoteCleanupDisconnectError(RemoteCleanupError):
    exit_code = 75


def _local_ssh_config(cmd):
    proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=5, env=ssh_env())
    return proc.returncode, proc.stdout, proc.stderr


def _ssh_identity(output):
    identity = {}
    for line in output.splitlines():
        fields = line.split(None, 1)
        if len(fields) == 2 and fields[0] in ("user", "hostname"):
            identity[fields[0]] = fields[1]
    return identity


def parse_config(cfg, run=_local_ssh_config):
    if "remote_test" not in cfg or cfg["remote_test"] is None:
        return None, []
    raw = cfg["remote_test"]
    if not isinstance(raw, dict):
        return None, [("remote_test", "必須是設定區塊")]
    errors = []
    for key in REQUIRED_KEYS:
        if key not in raw:
            errors.append((key, f"缺少必要欄位 {key}"))
    ssh_target = raw.get("ssh_target")
    if "ssh_target" in raw:
        if (not isinstance(ssh_target, str) or not ssh_target.strip()
                or "\n" in ssh_target or "\r" in ssh_target
                or len(ssh_target.split()) != 1 or ssh_target.strip().startswith("-")):
            errors.append(("ssh_target", "ssh_target 必須是單一非空主機名稱且不得以 - 開頭"))
        else:
            ssh_target = ssh_target.strip()
            try:
                rc, output, _ = run(["ssh", "-F", os.devnull, "-G", "--", ssh_target])
                resolved = _ssh_identity(output)
                if rc or not resolved.get("hostname"):
                    raise ValueError
                if ssh_target.lower().startswith("ssh://"):
                    uri = urlsplit(ssh_target)
                    if uri.path not in ("", "/") or uri.query or uri.fragment:
                        raise ValueError
            except FileNotFoundError:
                errors.append(("ssh_target", "本機找不到 ssh，請安裝 OpenSSH 用戶端"))
            except subprocess.TimeoutExpired:
                errors.append(("ssh_target", "本機 ssh 解析逾時"))
            except (ValueError, OSError, subprocess.SubprocessError):
                errors.append(("ssh_target", "ssh_target 無法解析為本機 SSH 目標，請檢查主機名稱與連接埠"))
    tmp_dir = raw.get("tmp_dir")
    if "tmp_dir" in raw:
        if (not isinstance(tmp_dir, str) or not tmp_dir.strip()
                or "\n" in tmp_dir or "\r" in tmp_dir
                or not tmp_dir.startswith("/") or ".." in PurePosixPath(tmp_dir).parts):
            errors.append(("tmp_dir", "tmp_dir 必須是不含 .. 的單行絕對路徑"))
        elif PurePosixPath(tmp_dir.strip()).parent == PurePosixPath(tmp_dir.strip()):
            errors.append(("tmp_dir", "tmp_dir 不得指向根目錄"))
    for key in POSITIVE_INT_KEYS:
        if key in raw:
            value = raw[key]
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                errors.append((key, f"{key} 必須是正整數"))
    ssh_key = raw.get("ssh_key")
    if ssh_key is not None and (not isinstance(ssh_key, str) or "\n" in ssh_key or "\r" in ssh_key):
        errors.append(("ssh_key", "ssh_key 必須是單行路徑字串"))
    if errors:
        return None, errors
    minimum = raw.get("min_parallel", min(8, raw["max_parallel"]))
    if minimum > raw["max_parallel"]:
        return None, [("min_parallel", "min_parallel 不得大於 max_parallel")]
    try:
        rc, output, _ = run(["ssh", "-G", "--", ssh_target])
        effective = _ssh_identity(output) if rc == 0 else {}
    except (OSError, ValueError, subprocess.SubprocessError):
        effective = {}
    parsed = {
        "min_parallel": minimum,
        "ssh_target": ssh_target,
        "ssh_identities": (resolved, effective),
        "tmp_dir": tmp_dir.strip(),
        "max_parallel": raw["max_parallel"],
        "tmpfs_mb": raw["tmpfs_mb"],
        "memory_mb": raw["memory_mb"],
        "max_connections": raw.get("max_connections", 4),
        "max_prepare": raw.get("max_prepare", 4),
    }
    if ssh_key and ssh_key.strip():
        parsed["ssh_key"] = ssh_key.strip()
    return parsed, []


def load_config(path):
    if not path:
        return None
    with open(path, "rb") as stream:
        cfg = tomllib.load(stream)
    parsed, errors = parse_config(cfg)
    if errors:
        raise RemoteConfigError("；".join(msg for _, msg in errors))
    return parsed


def ssh_env():
    return {k: v for k, v in os.environ.items() if k in SAFE_ENV_KEYS}


def ssh_base(rcfg, connect_timeout=10):
    cmd = ["ssh", "-o", "BatchMode=yes", "-o", f"ConnectTimeout={connect_timeout}",
           "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=3"]
    if rcfg.get("ssh_key"):
        cmd += ["-i", os.path.expanduser(rcfg["ssh_key"])]
    cmd.append(rcfg["ssh_target"])
    return cmd


class SharedLink:
    def __init__(self, proc=None, path=None):
        self.proc = proc
        self.path = path
        self.users = 0
        self.suspect = False


class ConnectionPool:
    def __init__(self, rcfg, folder):
        self.rcfg = rcfg.copy()
        if rcfg.get("ssh_key"):
            self.rcfg["ssh_key"] = os.path.abspath(os.path.expanduser(rcfg["ssh_key"]))
        self.limit = rcfg["max_connections"]
        self.links = []
        self.error = None
        self.unverified = set()
        self.opened = 0
        self.lock = threading.Lock()
        self.folder = tempfile.mkdtemp(prefix="ht-ssh-", dir=folder)

    def command(self, path, *options):
        base = ssh_base(self.rcfg)
        return [*base[:-1], "-o", f"ControlPath={path}", *options, base[-1]]

    def alive(self, link):
        if link.proc.poll() is not None:
            return False
        try:
            return subprocess.run(
                self.command(link.path, "-O", "check"), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, env=ssh_env(), cwd=self.folder, timeout=5,
            ).returncode == 0
        except subprocess.TimeoutExpired:
            return False

    def discard(self, link):
        if link.proc.poll() is None:
            link.proc.stdin.close()
            try:
                link.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
        _terminate_group(link.proc)
        link.proc.stdin.close()

    def open(self):
        self.opened += 1
        path = str(self.opened)
        command = self.command(path, "-o", "ControlMaster=yes", "-o", "ControlPersist=no", "-N")
        with tempfile.TemporaryFile(dir=self.folder) as log:
            link = SharedLink(subprocess.Popen(
                ["sh", "-c", SHARED_LINK_SCRIPT, "_", *command], stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL, stderr=log, env=ssh_env(), cwd=self.folder,
                start_new_session=True,
            ), path)
            deadline = time.monotonic() + 30
            while link.proc.poll() is None and time.monotonic() < deadline:
                if os.path.exists(os.path.join(self.folder, path)) and self.alive(link):
                    return link
                time.sleep(0.05)
            self.discard(link)
            log.seek(0)
            detail = log.read().decode("utf-8", errors="replace").strip() or "建立共用連線逾時"
        raise RemoteUnavailableError(f"遠端測試機連線失敗：{detail}")

    def acquire(self):
        with self.lock:
            if self.error:
                raise RemoteUnavailableError(self.error)
            for link in list(self.links):
                if link.proc.poll() is not None or link.suspect and not self.alive(link):
                    self.links.remove(link)
                    self.discard(link)
                link.suspect = False
            chosen = min(self.links, key=lambda link: link.users, default=None)
            if len(self.links) < self.limit and (chosen is None or chosen.users):
                try:
                    chosen = self.open()
                    self.links.append(chosen)
                except RemoteUnavailableError as exc:
                    if chosen is None:
                        self.error = str(exc)
                        raise
                    self.limit = len(self.links)
            chosen.users += 1
            return chosen

    def release(self, link, returncode):
        with self.lock:
            link.users -= 1
            if returncode is None or returncode == 255 or returncode < 0:
                link.suspect = True

    def resume(self):
        time.sleep(RECONNECT_DELAY)
        with self.lock:
            self.error = None

    def close(self):
        with self.lock:
            while self.links:
                self.discard(self.links.pop())
            shutil.rmtree(self.folder, ignore_errors=True)


def acquire_link(rcfg):
    pool = rcfg.get("connections")
    if pool is None:
        return None, ssh_base(rcfg), None
    link = pool.acquire()
    return link, pool.command(link.path, "-o", "ControlMaster=no", "-o", "ProxyCommand=false"), pool.folder


def release_link(rcfg, link, returncode):
    if link is not None:
        rcfg["connections"].release(link, returncode)


def run_ssh(rcfg, remote_cmd, timeout, **stdin):
    link, base, cwd = acquire_link(rcfg)
    returncode = None
    try:
        proc = subprocess.run(
            [*base, remote_cmd],
            env=ssh_env(),
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            **(stdin or {"stdin": subprocess.DEVNULL}),
        )
        returncode = proc.returncode
        return proc
    finally:
        release_link(rcfg, link, returncode)


@contextmanager
def shared_connections(rcfg, folder, max_age):
    shared = rcfg.copy()
    pool = shared["connections"] = ConnectionPool(rcfg, folder)
    shared["prepare"] = threading.BoundedSemaphore(rcfg["max_prepare"])
    try:
        check_tools(shared)
        shared["parallel"], _ = probe_remote(shared)
        cleanup_stale_empty(shared, max_age)
        yield shared
    except RemoteTestError as exc:
        raise type(exc)(output_mask(shared)(str(exc))) from None
    finally:
        pool.close()


def tool_check_command(rcfg):
    tools = " ".join(REQUIRED_TOOLS)
    base = os.path.normpath("/" + rcfg["tmp_dir"].lstrip("/"))
    return (f'for t in {tools}; do command -v "$t" >/dev/null 2>&1 || printf "%s\\n" "$t"; done; '
            'command -v getconf >/dev/null 2>&1 || command -v nproc >/dev/null 2>&1 || echo "getconf 或 nproc"; '
            f'base={shlex.quote(base)}; ' + r"""
suffix=
while [ ! -d "$base" ] && [ "$base" != / ]; do
  suffix="/${base##*/}$suffix"
  base=${base%/*}
  base=${base:-/}
done
cd -P "$base" 2>/dev/null && physical=$(pwd -P) || exit 1
printf '\000%s%s\000' "${physical%/}" "$suffix"
""")


def tool_output(rcfg, stdout):
    tools, _, data = (stdout or "").partition("\0")
    physical, end, _ = data.partition("\0")
    if end and physical.startswith("/"):
        rcfg["physical_dir"] = physical
    return tools


def probe_remote(rcfg, timeout=30):
    try:
        proc = run_ssh(rcfg, "sh -s", timeout, input=resources.PROBE)
    except subprocess.TimeoutExpired:
        raise RemoteUnavailableError("遠端測試機資源查詢逾時") from None
    except FileNotFoundError:
        raise RemoteUnavailableError("本機找不到 ssh 指令") from None
    metrics = resources.parse_probe(proc.stdout or "") if proc.returncode == 0 else None
    if metrics is None:
        reason = resources._reason(proc.returncode, proc.stderr)
        detail = (proc.stderr or proc.stdout or "").strip()
        raise RemoteUnavailableError(f"遠端測試機無法連線或資源查詢失敗（{reason}）：{detail}")
    avail_mem = metrics["mem_available_mb"]
    tmpfs_mb = rcfg["tmpfs_mb"]
    memory_mb = rcfg["memory_mb"]
    proc_mem = avail_mem - tmpfs_mb
    if proc_mem < memory_mb:
        raise RemoteUnavailableError(
            f"遠端測試機可用記憶體不足：可用 {avail_mem} MB，需要 tmpfs {tmpfs_mb} MB 與程序 {memory_mb} MB"
        )
    avail_cores = max(0.0, metrics["cpu_cores"] - (metrics.get("load_1m") or 0.0))
    by_cpu = max(rcfg["min_parallel"], math.floor(avail_cores))
    by_mem = proc_mem // memory_mb
    parallel = min(rcfg["max_parallel"], by_cpu, by_mem)
    return parallel, metrics


def check_tools(rcfg, timeout=20):
    try:
        proc = run_ssh(rcfg, tool_check_command(rcfg), timeout)
    except subprocess.TimeoutExpired:
        raise RemoteUnavailableError("遠端測試機工具檢查逾時") from None
    except FileNotFoundError:
        raise RemoteUnavailableError("本機找不到 ssh 指令") from None
    tools = tool_output(rcfg, proc.stdout)
    if proc.returncode != 0:
        detail = (proc.stderr or tools).strip()
        if proc.returncode == 255 or proc.returncode < 0:
            raise RemoteUnavailableError(f"遠端測試機連線失敗：{detail}")
        raise RemoteTestError(f"遠端測試機缺少必要工具或無法執行檢查（退出碼 {proc.returncode}）：{detail}")
    missing = [line.strip() for line in tools.splitlines() if line.strip()]
    if missing:
        raise RemoteTestError(f"遠端測試機缺少必要工具：{', '.join(missing)}")


def cleanup_stale_empty(rcfg, max_age=1800, timeout=20):
    remote_cmd = " ".join([
        "python3", "-I", "-c", shlex.quote(STALE_CLEANUP_PY),
        shlex.quote(rcfg["tmp_dir"]), shlex.quote(RUN_PREFIX), str(max_age),
    ])
    try:
        proc = run_ssh(rcfg, remote_cmd, timeout)
    except subprocess.TimeoutExpired:
        raise RemoteCleanupDisconnectError(f"遠端啟動前清除舊空資料夾逾時（{timeout} 秒）") from None
    except FileNotFoundError:
        raise RemoteCleanupError("本機找不到 ssh，無法清除舊空資料夾") from None
    if proc.returncode == 255 or proc.returncode < 0:
        raise RemoteUnavailableError(
            f"遠端啟動前清除舊空資料夾時連線失敗（ssh 退出碼 {proc.returncode}）：{proc.stderr.strip()}"
        )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise RemoteCleanupError(
            f"遠端啟動前清除舊空資料夾失敗（退出碼 {proc.returncode}）：{detail}"
        )


def _anonymous_member(member):
    member.uname = member.gname = ""
    member.uid = member.gid = 0
    return member


def pack_worktree(worktree, untracked=False):
    root = os.path.abspath(worktree)
    others = ["--others", "--exclude-standard"] if untracked else []
    listed = subprocess.run(
        ["git", "-C", root, "ls-files", "-z", "--cached", *others],
        env=ssh_env(),
        capture_output=True,
        timeout=60,
    )
    if listed.returncode != 0:
        detail = listed.stderr.decode("utf-8", errors="replace").strip()
        raise RemoteTestError(f"無法列出工作樹檔案：{detail}")
    rel_paths = [p.decode("utf-8", errors="surrogateescape") for p in listed.stdout.split(b"\0") if p]
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as archive:
        for rel in rel_paths:
            if rel == ".git" or rel.startswith(".git/"):
                continue
            full = os.path.join(root, rel)
            if not os.path.lexists(full):
                continue
            archive.add(full, arcname=rel, recursive=False, filter=_anonymous_member)
    return buf.getvalue()


def verify_clean(rcfg, run_dir, timeout=20):
    remote_cmd = " ".join([
        "sh", "-c", shlex.quote(VERIFY_CLEAN_SCRIPT), "_", shlex.quote(run_dir),
    ])
    try:
        proc = run_ssh(rcfg, remote_cmd, timeout)
    except subprocess.TimeoutExpired:
        raise RemoteCleanupDisconnectError(f"遠端清除確認逾時：{run_dir}") from None
    except RemoteUnavailableError as exc:
        raise RemoteCleanupDisconnectError(f"無法確認遠端清除（{run_dir}）：{exc}") from None
    except FileNotFoundError:
        raise RemoteCleanupError("本機找不到 ssh，無法確認遠端清除") from None
    residue = (proc.stdout or "").strip()
    if proc.returncode != 0 or residue:
        detail = residue or (proc.stderr or "").strip() or f"退出碼 {proc.returncode}"
        lost = proc.returncode == 255 or proc.returncode < 0
        kind = RemoteCleanupDisconnectError if lost else RemoteCleanupError
        raise kind(f"遠端清除失敗或仍有殘留（{run_dir}）：{detail}")


def confirm_clean(shared):
    pool = shared["connections"]
    for run_dir in sorted(pool.unverified):
        for remaining in reversed(range(CONFIRM_ATTEMPTS)):
            try:
                verify_clean(shared, run_dir)
                break
            except RemoteCleanupDisconnectError:
                if not remaining:
                    raise
                pool.resume()
        pool.unverified.discard(run_dir)


def _terminate_group(proc):
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except OSError:
        try:
            proc.terminate()
        except OSError:
            pass
    try:
        proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            try:
                proc.kill()
            except OSError:
                pass
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            pass


def _drain(stream, bucket, on_line=None):
    try:
        for chunk in stream if on_line else iter(lambda: stream.read(65536), b""):
            bucket.append(chunk)
            if on_line:
                on_line(chunk)
    finally:
        stream.close()


def _feed(stream, data):
    try:
        view = memoryview(data)
        offset = 0
        while offset < len(view):
            written = stream.write(view[offset:offset + 65536])
            if not written:
                break
            offset += written
        stream.flush()
    except (BrokenPipeError, OSError, ValueError):
        pass


def parse_count(stdout, stderr):
    totals = re.findall(r"^Ran (\d+) tests? in ", stderr, re.M)
    if not totals:
        totals = re.findall(r"^tests=(\d+)$", stdout, re.M)
    return int(totals[-1]) if totals else 0


def output_mask(rcfg, name=None):
    target = rcfg["ssh_target"]
    account, _, host = target.rpartition("@")
    if target.lower().startswith("ssh://"):
        uri = urlsplit(target)
        account, host = uri.username, uri.hostname
    raw = rcfg["tmp_dir"]
    bases = {raw, raw.rstrip("/") or "/", os.path.normpath("/" + raw.lstrip("/"))}
    if physical := rcfg.get("physical_dir"):
        bases.add(physical)
    labels = {target: "遠端測試機"}
    for identity in rcfg.get("ssh_identities", ()):
        if resolved_host := identity.get("hostname"):
            labels[resolved_host] = "遠端測試機"
        if resolved_user := identity.get("user"):
            labels[resolved_user] = "遠端帳號"
    for base in bases:
        labels[base] = "遠端暫存目錄"
        if name:
            labels[base.rstrip("/") + "/" + name] = labels[name] = "遠端執行目錄"
    if host:
        labels[host] = "遠端測試機"
    if account:
        labels[account] = "遠端帳號"
    if key := rcfg.get("ssh_key"):
        expanded = os.path.expanduser(key)
        labels[key] = labels[expanded] = labels[os.path.abspath(expanded)] = "本機金鑰"
    keys = sorted(labels, key=len, reverse=True)
    pattern = re.compile("|".join(f"({re.escape(key)})" for key in keys), re.IGNORECASE)

    def mask(value):
        return pattern.sub(lambda match: labels[keys[match.lastindex - 1]], value)

    return mask


def run_batch(worktree, commands, rcfg, on_result, timeout=1800):
    errors = []

    def receive(line, mask):
        try:
            index, code, output = json.loads(line)
        except (TypeError, ValueError):
            return
        try:
            on_result(index, code, mask(output))
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    command = ["python3", "-I", "-c", BATCH_PY, json.dumps(commands)]
    result = run_remote(worktree, command, rcfg, timeout, on_line=receive)
    if errors:
        raise errors[0]
    return result


def run_remote(worktree, command, rcfg, timeout=1800, on_line=None, untracked=False):
    name = RUN_PREFIX + uuid.uuid4().hex[:12]
    run_dir = rcfg["tmp_dir"].rstrip("/") + "/" + name
    rcfg = rcfg.copy()
    receive = on_line and (lambda line: on_line(line, output_mask(rcfg, name)))

    try:
        result = _run_remote(worktree, command, rcfg, timeout, run_dir, receive, untracked)
    except RemoteTestError as exc:
        mask = output_mask(rcfg, name)
        raise type(exc)(mask(str(exc)), stdout=mask(exc.stdout), stderr=mask(exc.stderr),
                        signum=exc.signum) from None
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RemoteTestError(output_mask(rcfg, name)(str(exc))) from None
    mask = output_mask(rcfg, name)
    result["count"] = parse_count(result["stdout"], result["stderr"])
    result["stdout"] = mask(result["stdout"])
    result["stderr"] = mask(result["stderr"])
    return result


def _run_remote(worktree, command, rcfg, timeout, run_dir, on_line=None, untracked=False):
    if not os.path.isdir(worktree):
        raise RemoteTestError(f"工作樹不存在：{worktree}")
    if not command or not all(isinstance(arg, str) for arg in command):
        raise RemoteTestError("測試指令不得為空")
    if "connections" in rcfg:
        parallel = rcfg["parallel"]
        with rcfg["prepare"]:
            archive = pack_worktree(worktree, untracked)
    else:
        check_tools(rcfg)
        parallel, _ = probe_remote(rcfg)
        cleanup_stale_empty(rcfg, max_age=timeout)
        archive = pack_worktree(worktree, untracked)
    mem_kb = rcfg["memory_mb"] * 1024
    remote_cmd = " ".join([
        "sh", "-c", shlex.quote(REMOTE_EXEC_SCRIPT), "_",
        shlex.quote(os.path.normpath(rcfg["tmp_dir"])),
        shlex.quote(run_dir),
        str(timeout),
        str(rcfg["tmpfs_mb"]),
        str(mem_kb),
        str(parallel),
        shlex.quote(INNER_NS_SCRIPT),
        shlex.quote(INNER_USER_SCRIPT),
        *(shlex.quote(arg) for arg in command),
    ])
    link, base, cwd = acquire_link(rcfg)
    proc = subprocess.Popen(
        [*base, remote_cmd],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=ssh_env(),
        cwd=cwd,
        start_new_session=True,
    )
    out_chunks, err_chunks = [], []
    out_thread = threading.Thread(target=_drain, args=(proc.stdout, out_chunks, on_line), daemon=True)
    err_thread = threading.Thread(target=_drain, args=(proc.stderr, err_chunks), daemon=True)
    in_thread = threading.Thread(target=_feed, args=(proc.stdin, archive), daemon=True)
    out_thread.start()
    err_thread.start()
    in_thread.start()
    interrupted = []
    installed = {}
    main_error = None
    returncode = None
    if threading.current_thread() is threading.main_thread():
        def handle_signal(signum, _frame):
            if not interrupted:
                interrupted.append(signum)
                raise KeyboardInterrupt(signum)
        for sig in (signal.SIGINT, signal.SIGTERM):
            installed[sig] = signal.getsignal(sig)
            signal.signal(sig, handle_signal)
    try:
        returncode = proc.wait(timeout=timeout + 30)
    except subprocess.TimeoutExpired:
        _terminate_group(proc)
        main_error = RemoteTestError(f"遠端測試逾時（{timeout} 秒）")
    except KeyboardInterrupt:
        _terminate_group(proc)
        sig = interrupted[0] if interrupted else signal.SIGINT
        main_error = RemoteTestError(f"遠端測試被訊號終止（{sig}）", signum=sig)
    finally:
        for sig, prev in installed.items():
            signal.signal(sig, prev)
        if proc.poll() is None:
            _terminate_group(proc)
        in_thread.join(timeout=5)
        try:
            proc.stdin.close()
        except OSError:
            pass
        out_thread.join(timeout=5)
        err_thread.join(timeout=5)
        release_link(rcfg, link, returncode)
        try:
            verify_clean(rcfg, run_dir)
        except RemoteCleanupError as clean_err:
            if main_error is None and returncode is not None and (returncode == 255 or returncode < 0):
                main_error = RemoteCleanupDisconnectError(f"遠端測試機連線中斷；{clean_err}")
            elif main_error is None:
                main_error = clean_err
            else:
                main_error = type(clean_err)(
                    f"{main_error}；{clean_err}",
                    stdout=main_error.stdout,
                    stderr=main_error.stderr,
                    signum=main_error.signum,
                )
            if "connections" in rcfg and isinstance(main_error, RemoteCleanupDisconnectError):
                rcfg["connections"].unverified.add(run_dir)
    stdout = b"".join(out_chunks).decode("utf-8", errors="replace")
    stderr = b"".join(err_chunks).decode("utf-8", errors="replace")
    if main_error is not None:
        main_error.stdout = main_error.stdout or stdout
        main_error.stderr = main_error.stderr or stderr
        raise main_error
    if returncode == 255 or returncode < 0:
        raise RemoteDisconnectError(
            f"遠端測試機連線中斷（ssh 退出碼 {returncode}）：{stderr.strip()}",
            stdout=stdout,
            stderr=stderr,
        )
    if returncode == 125 and "remote_test:" in stderr:
        raise RemoteTestError(
            f"遠端測試環境設定失敗（退出碼 125）：{stderr.strip()}",
            stdout=stdout,
            stderr=stderr,
        )
    return {
        "returncode": returncode,
        "stdout": stdout,
        "stderr": stderr,
        "parallel": parallel,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--config", required=True)
    parser.add_argument("--worktree", required=True)
    parser.add_argument("--timeout", type=int, default=1800)
    parser.add_argument("--command")
    parser.add_argument("cmd", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    if args.command:
        command = shlex.split(args.command)
    else:
        command = args.cmd[1:] if args.cmd[:1] == ["--"] else args.cmd
    if not command:
        parser.error("請提供測試指令（--command 或 -- <指令>）")
    rcfg = load_config(args.config)
    if rcfg is None:
        raise RemoteTestError("設定檔未設定 [remote_test]")
    result = run_remote(args.worktree, command, rcfg, timeout=args.timeout)
    print(f"遠端測試機 parallel={result['parallel']}")
    print(result["stdout"], end="")
    print(result["stderr"], end="", file=sys.stderr)
    return result["returncode"]


if __name__ == "__main__":
    try:
        sys.exit(main())
    except RemoteConfigError as exc:
        print(exc, file=sys.stderr)
        sys.exit(exc.exit_code)
    except (RemoteTestError, OSError, tomllib.TOMLDecodeError) as exc:
        if isinstance(exc, RemoteTestError):
            if exc.stdout:
                print(exc.stdout, end="")
            if exc.stderr:
                print(exc.stderr, end="", file=sys.stderr)
        sys.exit(str(exc))
