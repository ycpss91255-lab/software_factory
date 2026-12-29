#!/usr/bin/env python3
import argparse
import io
import math
import os
from pathlib import PurePosixPath
import shlex
import signal
import subprocess
import sys
import tarfile
import threading
import tomllib
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import resources  # noqa: E402

REQUIRED_KEYS = ("ssh_target", "tmp_dir", "max_parallel", "tmpfs_mb", "memory_mb")
POSITIVE_INT_KEYS = ("max_parallel", "tmpfs_mb", "memory_mb")
REQUIRED_TOOLS = ("sh", "unshare", "mount", "tar", "python3", "git")
RUN_PREFIX = "ht-remote-"
SAFE_ENV_KEYS = {"HOME", "PATH", "LANG", "USER", "TZ", "SYSTEMROOT", "TEMP", "TMP", "SSH_AUTH_SOCK"}

STALE_CLEANUP_SCRIPT = r"""
base=$1
prefix=$2
[ -d "$base" ] || exit 0
for d in "$base"/"$prefix"*; do
  [ -d "$d" ] || continue
  if [ -n "$(ls -A "$d" 2>/dev/null)" ]; then
    continue
  fi
  in_use=0
  for p in /proc/[0-9]*; do
    pid=${p##*/}
    [ "$pid" = "$$" ] && continue
    if [ -r "$p/cmdline" ] && tr '\0' '\n' < "$p/cmdline" 2>/dev/null | grep -Fq -- "$d"; then
      in_use=1
      break
    fi
    if [ -r "$p/environ" ] && tr '\0' '\n' < "$p/environ" 2>/dev/null | grep -Fq -- "$d"; then
      in_use=1
      break
    fi
    if [ -L "$p/cwd" ]; then
      cwd=$(readlink "$p/cwd" 2>/dev/null || true)
      case "$cwd" in
        "$d"|"$d"/*) in_use=1; break ;;
      esac
    fi
  done
  [ "$in_use" = 0 ] && rmdir "$d" 2>/dev/null || true
done
"""

REMOTE_EXEC_SCRIPT = r"""
set -u
base=$1
run_dir=$2
tmpfs_mb=$3
mem_kb=$4
parallel=$5
shift 5
mkdir -p "$base" || exit 125
mkdir "$run_dir" || exit 125
cleanup() {
  rmdir "$run_dir" 2>/dev/null || true
}
trap cleanup EXIT HUP INT TERM
unshare -rm sh -c '
  run_dir=$1
  tmpfs_mb=$2
  mem_kb=$3
  parallel=$4
  shift 4
  mount -t tmpfs -o "size=${tmpfs_mb}m,nosuid,nodev" tmpfs "$run_dir" || exit 125
  mkdir -p "$run_dir/repo" "$run_dir/home" "$run_dir/tmp" "$run_dir/home/.cache" "$run_dir/home/.config" "$run_dir/home/.local/share" || exit 125
  tar -xf - -C "$run_dir/repo" || exit 125
  export HOME="$run_dir/home"
  export TMPDIR="$run_dir/tmp"
  export TEMP="$run_dir/tmp"
  export TMP="$run_dir/tmp"
  export XDG_CACHE_HOME="$run_dir/home/.cache"
  export XDG_CONFIG_HOME="$run_dir/home/.config"
  export XDG_DATA_HOME="$run_dir/home/.local/share"
  export HERDR_REMOTE_RUN_DIR="$run_dir"
  export HERDR_REMOTE_PARALLEL="$parallel"
  export HERDR_REMOTE_MEMORY_MB="$((mem_kb / 1024))"
  export MALLOC_ARENA_MAX=2
  unset GH_TOKEN GITHUB_TOKEN GIT_ASKPASS SSH_ASKPASS
  git -c init.defaultBranch=main -C "$run_dir/repo" init -q || exit 125
  git -C "$run_dir/repo" config user.name test || exit 125
  git -C "$run_dir/repo" config user.email test@example.invalid || exit 125
  git -C "$run_dir/repo" add -A || exit 125
  git -C "$run_dir/repo" commit -q --allow-empty -m snapshot || exit 125
  cd "$run_dir/repo" || exit 125
  ulimit -v "$mem_kb" 2>/dev/null || true
  "$@"
' _ "$run_dir" "$tmpfs_mb" "$mem_kb" "$parallel" "$@"
rc=$?
cleanup
exit "$rc"
"""

CLEANUP_VERIFY_SCRIPT = r"""
run_dir=$1
anc=" $$ "
cur=$$
while [ "$cur" -gt 1 ] 2>/dev/null; do
  ppid=$(awk '{sub(/^.*\) /, ""); print $2}' "/proc/$cur/stat" 2>/dev/null || echo 0)
  case "$ppid" in
    ''|*[!0-9]*) break ;;
  esac
  [ "$ppid" -le 1 ] && break
  anc="$anc$ppid "
  cur=$ppid
done
find_pids() {
  for p in /proc/[0-9]*; do
    pid=${p##*/}
    case "$anc" in
      *" $pid "*) continue ;;
    esac
    hit=0
    if [ -r "$p/environ" ] && tr '\0' '\n' < "$p/environ" 2>/dev/null | grep -Fq -- "$run_dir"; then
      hit=1
    elif [ -r "$p/cmdline" ] && tr '\0' '\n' < "$p/cmdline" 2>/dev/null | grep -Fq -- "$run_dir"; then
      hit=1
    elif [ -L "$p/cwd" ]; then
      cwd=$(readlink "$p/cwd" 2>/dev/null || true)
      case "$cwd" in
        "$run_dir"|"$run_dir"/*) hit=1 ;;
      esac
    fi
    [ "$hit" = 1 ] && printf '%s\n' "$pid"
  done
}
pids=$(find_pids)
if [ -n "$pids" ]; then
  kill -TERM $pids 2>/dev/null || true
  sleep 1
  pids=$(find_pids)
  if [ -n "$pids" ]; then
    kill -KILL $pids 2>/dev/null || true
    sleep 1
  fi
fi
[ -d "$run_dir" ] && rmdir "$run_dir" 2>/dev/null || true
rem_pids=$(find_pids)
rem_mounts=$(grep -F -- "$run_dir" /proc/self/mounts 2>/dev/null || true)
rem_dir=""
[ -e "$run_dir" ] && rem_dir=$run_dir
if [ -n "$rem_pids" ] || [ -n "$rem_mounts" ] || [ -n "$rem_dir" ]; then
  [ -n "$rem_pids" ] && printf 'RESIDUE_PIDS=%s\n' "$(printf '%s' "$rem_pids" | tr '\n' ',')"
  [ -n "$rem_mounts" ] && printf 'RESIDUE_MOUNTS=%s\n' "$rem_mounts"
  [ -n "$rem_dir" ] && printf 'RESIDUE_DIR=%s\n' "$rem_dir"
  exit 1
fi
exit 0
"""


class RemoteTestError(ValueError):
    def __init__(self, message, *, stdout="", stderr=""):
        super().__init__(message)
        self.stdout = stdout
        self.stderr = stderr


class RemoteUnavailableError(RemoteTestError):
    pass


class RemoteDisconnectError(RemoteTestError):
    pass


class RemoteCleanupError(RemoteTestError):
    pass


def parse_config(cfg):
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
                or len(ssh_target.split()) != 1 or ssh_target.startswith("-")):
            errors.append(("ssh_target", "ssh_target 必須是單一非空主機名稱且不得以 - 開頭"))
    tmp_dir = raw.get("tmp_dir")
    if "tmp_dir" in raw:
        if (not isinstance(tmp_dir, str) or not tmp_dir.strip()
                or "\n" in tmp_dir or "\r" in tmp_dir
                or not tmp_dir.startswith("/") or ".." in PurePosixPath(tmp_dir).parts):
            errors.append(("tmp_dir", "tmp_dir 必須是不含 .. 的單行絕對路徑"))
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
    parsed = {
        "ssh_target": ssh_target.strip(),
        "tmp_dir": tmp_dir.strip(),
        "max_parallel": raw["max_parallel"],
        "tmpfs_mb": raw["tmpfs_mb"],
        "memory_mb": raw["memory_mb"],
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
        raise RemoteTestError("；".join(msg for _, msg in errors))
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


def tool_check_command():
    tools = " ".join(REQUIRED_TOOLS)
    return f'for t in {tools}; do command -v "$t" >/dev/null 2>&1 || printf "%s\\n" "$t"; done'


def probe_remote(rcfg, timeout=30):
    try:
        proc = subprocess.run(
            [*ssh_base(rcfg), "sh -s"],
            input=resources.PROBE,
            env=ssh_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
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
    by_cpu = math.floor(avail_cores)
    by_mem = proc_mem // memory_mb
    parallel = min(rcfg["max_parallel"], by_cpu, by_mem)
    if parallel < 1:
        raise RemoteUnavailableError(
            f"遠端測試機資源不足：可用核心 {avail_cores:.1f}、可用記憶體 {avail_mem} MB"
        )
    return parallel, metrics


def check_tools(rcfg, timeout=20):
    try:
        proc = subprocess.run(
            [*ssh_base(rcfg), tool_check_command()],
            stdin=subprocess.DEVNULL,
            env=ssh_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        raise RemoteUnavailableError("遠端測試機工具檢查逾時") from None
    except FileNotFoundError:
        raise RemoteUnavailableError("本機找不到 ssh 指令") from None
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise RemoteUnavailableError(f"遠端測試機缺少必要工具或無法執行檢查（退出碼 {proc.returncode}）：{detail}")
    missing = [line.strip() for line in (proc.stdout or "").splitlines() if line.strip()]
    if missing:
        raise RemoteUnavailableError(f"遠端測試機缺少必要工具：{', '.join(missing)}")


def cleanup_stale_empty(rcfg, timeout=20):
    remote_cmd = " ".join([
        "sh", "-c", shlex.quote(STALE_CLEANUP_SCRIPT), "_",
        shlex.quote(rcfg["tmp_dir"]), shlex.quote(RUN_PREFIX),
    ])
    try:
        proc = subprocess.run(
            [*ssh_base(rcfg), remote_cmd],
            stdin=subprocess.DEVNULL,
            env=ssh_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except (subprocess.TimeoutExpired, FileNotFoundError) as exc:
        raise RemoteUnavailableError(f"遠端啟動前清除舊空資料夾失敗：{exc}") from None
    if proc.returncode == 255:
        raise RemoteUnavailableError(f"遠端啟動前清除舊空資料夾時連線失敗：{proc.stderr.strip()}")


def pack_worktree(worktree):
    root = os.path.abspath(worktree)
    listed = subprocess.run(
        ["git", "-C", root, "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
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
            archive.add(full, arcname=rel, recursive=False)
    return buf.getvalue()


def cleanup_and_verify(rcfg, run_dir, timeout=30):
    remote_cmd = " ".join([
        "sh", "-c", shlex.quote(CLEANUP_VERIFY_SCRIPT), "_", shlex.quote(run_dir),
    ])
    try:
        proc = subprocess.run(
            [*ssh_base(rcfg), remote_cmd],
            stdin=subprocess.DEVNULL,
            env=ssh_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        raise RemoteCleanupError(f"遠端清除與確認逾時：{run_dir}") from None
    except FileNotFoundError:
        raise RemoteCleanupError("本機找不到 ssh，無法確認遠端清除") from None
    residue = (proc.stdout or "").strip()
    if proc.returncode != 0 or residue:
        detail = residue or (proc.stderr or "").strip() or f"退出碼 {proc.returncode}"
        raise RemoteCleanupError(f"遠端清除失敗或仍有殘留（{run_dir}）：{detail}")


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


def run_remote(worktree, command, rcfg, timeout=1800):
    if not os.path.isdir(worktree):
        raise RemoteTestError(f"工作樹不存在：{worktree}")
    if not command or not all(isinstance(arg, str) for arg in command):
        raise RemoteTestError("測試指令不得為空")
    parallel, metrics = probe_remote(rcfg)
    check_tools(rcfg)
    cleanup_stale_empty(rcfg)
    archive = pack_worktree(worktree)
    run_id = uuid.uuid4().hex[:12]
    run_dir = rcfg["tmp_dir"].rstrip("/") + "/" + RUN_PREFIX + run_id
    mem_kb = rcfg["memory_mb"] * 1024
    remote_cmd = " ".join([
        "sh", "-c", shlex.quote(REMOTE_EXEC_SCRIPT), "_",
        shlex.quote(rcfg["tmp_dir"]),
        shlex.quote(run_dir),
        str(rcfg["tmpfs_mb"]),
        str(mem_kb),
        str(parallel),
        *(shlex.quote(arg) for arg in command),
    ])
    proc = subprocess.Popen(
        [*ssh_base(rcfg), remote_cmd],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=ssh_env(),
        start_new_session=True,
    )
    interrupted = []
    installed = {}
    if threading.current_thread() is threading.main_thread():
        def handle_signal(signum, _frame):
            interrupted.append(signum)
            _terminate_group(proc)
            raise KeyboardInterrupt(signum)
        for sig in (signal.SIGINT, signal.SIGTERM):
            installed[sig] = signal.getsignal(sig)
            signal.signal(sig, handle_signal)
    main_error = None
    out_bytes, err_bytes = b"", b""
    returncode = None
    try:
        out_bytes, err_bytes = proc.communicate(input=archive, timeout=timeout)
        returncode = proc.returncode
    except subprocess.TimeoutExpired:
        _terminate_group(proc)
        try:
            out_bytes, err_bytes = proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            out_bytes, err_bytes = b"", b""
        main_error = RemoteTestError(
            f"遠端測試逾時（{timeout} 秒）",
            stdout=out_bytes.decode("utf-8", errors="replace"),
            stderr=err_bytes.decode("utf-8", errors="replace"),
        )
    except KeyboardInterrupt:
        _terminate_group(proc)
        sig = interrupted[0] if interrupted else signal.SIGINT
        main_error = RemoteTestError(f"遠端測試被訊號終止（{sig}）")
    finally:
        for sig, prev in installed.items():
            signal.signal(sig, prev)
        try:
            cleanup_and_verify(rcfg, run_dir)
        except RemoteCleanupError as clean_err:
            if main_error is None:
                main_error = clean_err
            else:
                main_error = RemoteCleanupError(
                    f"{main_error}；{clean_err}",
                    stdout=main_error.stdout,
                    stderr=main_error.stderr,
                )
    stdout = out_bytes.decode("utf-8", errors="replace")
    stderr = err_bytes.decode("utf-8", errors="replace")
    if main_error is not None:
        raise main_error
    if returncode == 255:
        raise RemoteDisconnectError(
            f"遠端測試機連線中斷（ssh 退出碼 255）：{stderr.strip()}",
            stdout=stdout,
            stderr=stderr,
        )
    return {
        "returncode": returncode,
        "stdout": stdout,
        "stderr": stderr,
        "parallel": parallel,
        "target": rcfg["ssh_target"],
        "run_dir": run_dir,
        "metrics": metrics,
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
    print(result["stdout"], end="")
    print(result["stderr"], end="", file=sys.stderr)
    return result["returncode"]


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (RemoteTestError, OSError, tomllib.TOMLDecodeError) as exc:
        if isinstance(exc, RemoteTestError):
            if exc.stdout:
                print(exc.stdout, end="")
            if exc.stderr:
                print(exc.stderr, end="", file=sys.stderr)
        sys.exit(str(exc))
