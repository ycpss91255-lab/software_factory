#!/usr/bin/env python3
import argparse
import contextlib
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from accept import REPLAY_DIR, replay_env  # noqa: E402

TIMED_OUT = 124
NOT_RUN = 125
MAX_TIMEOUT = 600
PREPARE_TIMEOUT = 120


def git(*args):
    subprocess.run(["git", *args], env=replay_env({}), stdin=subprocess.DEVNULL, check=True, timeout=PREPARE_TIMEOUT)


def discard(snapshot):
    os.chmod(snapshot, 0o700)
    for root, dirs, _ in os.walk(snapshot):
        for name in dirs:
            path = os.path.join(root, name)
            if not os.path.islink(path):
                os.chmod(path, 0o700)
    shutil.rmtree(snapshot)


def execute(snapshot, args, source, stopped):
    copy, tmp, script = (os.path.join(snapshot, name) for name in ("repo", "tmp", "probe.py"))
    os.mkdir(tmp)
    Path(script).write_text(source, encoding="utf-8")
    git("clone", "--shared", "--no-checkout", "-q", os.path.abspath(args.worktree), copy)
    git("-C", copy, "checkout", "-q", "--detach", args.head)
    git("-C", copy, "remote", "remove", "origin")
    if stopped:
        return 128 + stopped[0]
    proc = subprocess.Popen([sys.executable, "-I", script], cwd=copy, env=replay_env({"TMPDIR": tmp}),
                            stdin=subprocess.DEVNULL, start_new_session=True)
    deadline = time.monotonic() + args.timeout
    try:
        while not stopped and time.monotonic() < deadline:
            with contextlib.suppress(subprocess.TimeoutExpired):
                code = proc.wait(0.1)
                return code if code >= 0 else 128 - code
    finally:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, signal.SIGKILL)
        proc.wait()
    if stopped:
        print("反例已中斷", flush=True)
        return 128 + stopped[0]
    print(f"反例逾時（{args.timeout} 秒）", flush=True)
    return TIMED_OUT


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--worktree", required=True)
    parser.add_argument("--head", required=True)
    parser.add_argument("--timeout", required=True, type=int)
    args = parser.parse_args()
    if not re.fullmatch(r"[0-9a-f]{40}", args.head):
        parser.error("--head 須是 40 位提交 SHA")
    if not 1 <= args.timeout <= MAX_TIMEOUT:
        parser.error(f"--timeout 須為 1 到 {MAX_TIMEOUT} 秒")
    source = sys.stdin.read()
    if not source.strip():
        parser.error("標準輸入沒有反例")
    box = os.environ.get("HERDR_TRACKS_BOX") or os.path.join(os.environ.get("HERDR_TRACKS_WS", ""), ".box")
    if not os.path.isabs(box) or not os.path.isdir(box):
        parser.error("HERDR_TRACKS_BOX 或 HERDR_TRACKS_WS 沒有指向已存在的 box")

    stopped = []
    for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(number, lambda received, _: stopped.append(received))
    parent = os.path.join(box, REPLAY_DIR)
    os.makedirs(parent, exist_ok=True)
    snapshot = tempfile.mkdtemp(prefix="probe.", dir=parent)
    try:
        code = execute(snapshot, args, source, stopped)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"反例沒有執行：{error}", flush=True)
        code = NOT_RUN
    finally:
        try:
            discard(snapshot)
        except OSError as error:
            print(f"副本沒有刪除：{error}", flush=True)
            code = NOT_RUN
        with contextlib.suppress(OSError):
            os.rmdir(parent)
    print(f"反例結束碼：{code}", flush=True)
    return code


if __name__ == "__main__":
    sys.exit(main())
