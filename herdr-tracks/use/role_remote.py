#!/usr/bin/env python3
import argparse
import contextlib
import fcntl
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
import tomllib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "gates"))
sys.path.insert(0, os.path.join(HERE, "..", "shared"))
sys.path.insert(0, HERE)
import remote_suite  # noqa: E402
from file_runner import configured_command, file_command  # noqa: E402

RETRY = 75
ERROR = remote_suite.RemoteConfigError.exit_code
NO_TESTS = 5
TIMED_OUT = 124
TIMEOUT = 1800
CORES_PER_TEST = 4
POLL = 0.2
SLOTS = os.path.expanduser("~/.cache/herdr-tracks/test-slots")


def find_worktree(folder=None):
    root = os.environ.get("HERDR_TRACKS_WORKTREE")
    if root:
        return root
    result = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=folder,
                            capture_output=True, text=True, timeout=30)
    if result.returncode:
        raise ValueError("找不到工作樹，請在 issue 的工作樹內執行，或以絕對路徑指定測試檔")
    return result.stdout.rstrip("\n")


def locate(name):
    if not os.path.isabs(name):
        return find_worktree(), name
    folder, filename = os.path.split(name)
    root = find_worktree(folder)
    return root, os.path.relpath(os.path.join(os.path.realpath(folder), filename), os.path.realpath(root))


def build_command(root, name, patterns, config):
    path = file_command([], root, name)[0]
    runner = configured_command(config)
    filters = [part for pattern in patterns for part in ("-k", pattern)]
    if runner is None:
        folder, filename = os.path.split(path)
        return ["python3", "-I", "-m", "unittest", "discover", "-s", folder or ".", "-p", filename, *filters]
    if filters and not any(os.path.basename(arg) in ("pytest", "unittest") for arg in runner):
        raise ValueError("設定的 test.command 不支援 -k，請只用 --file 執行整個測試檔")
    return [*runner, path, *filters]


def show(stdout, stderr):
    sys.stdout.write(stdout)
    sys.stdout.flush()
    sys.stderr.write(stderr)
    sys.stderr.flush()


def local_limit(config):
    section = {}
    if config:
        with open(config, "rb") as stream:
            section = tomllib.load(stream).get("local_test", {})
    if not isinstance(section, dict):
        raise ValueError("local_test 必須是設定區塊")
    limit = section.get("max_parallel", max(1, (os.cpu_count() or 1) // CORES_PER_TEST))
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise ValueError("local_test.max_parallel 必須是正整數")
    return limit


def try_slot(limit):
    for number in range(limit):
        fd = os.open(os.path.join(SLOTS, f"slot-{number}"), os.O_RDONLY | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return fd
        except BlockingIOError:
            os.close(fd)
    return None


@contextlib.contextmanager
def local_slot(limit):
    try:
        os.makedirs(SLOTS, exist_ok=True)
        fd = try_slot(limit)
    except OSError as exc:
        raise ValueError(f"無法使用本機測試名額目錄（{exc.strerror}），請申請在沙箱外執行") from exc
    if fd is None:
        print(f"本機同時執行的測試已達上限 {limit} 個（所有工作區共用），等待名額。等待時間不計入測試逾時。",
              file=sys.stderr, flush=True)
    while fd is None:
        time.sleep(POLL)
        fd = try_slot(limit)
    try:
        yield fd
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def run_local(root, command, limit):
    for signum in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, lambda received, _: sys.exit(128 + received))
    with local_slot(limit) as slot, tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
        process = subprocess.Popen(["setpriv", "--pdeathsig", "KILL", "--", *command], cwd=root,
                                   stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr,
                                   start_new_session=True, pass_fds=[slot])
        try:
            code = process.wait(timeout=TIMEOUT)
        except subprocess.TimeoutExpired:
            code = TIMED_OUT
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
        output = []
        for stream in (stdout, stderr):
            stream.seek(0)
            output.append(stream.read().decode("utf-8", "replace"))
    return {"returncode": code if code >= 0 else 128 - code, "stdout": output[0], "stderr": output[1]}


def run(args):
    config = os.environ.get("HERDR_TRACKS_CONFIG")
    rcfg = remote_suite.load_config(config)
    limit = local_limit(config) if rcfg is None else None
    root, name = locate(args.file)
    command = build_command(root, name, args.k, config)
    if rcfg is None:
        result = run_local(root, command, limit)
    else:
        result = remote_suite.run_remote(root, command, rcfg, timeout=TIMEOUT, untracked=True)
    show(result["stdout"], result["stderr"])
    code = result["returncode"]
    if code == TIMED_OUT:
        print(f"{'本機' if rcfg is None else '遠端'}測試逾時（{TIMEOUT} 秒）", file=sys.stderr)
    if code == 0 and re.search(r"^Ran 0 tests in ", result["stderr"], re.M):
        print("沒有執行任何測試，請檢查 --file 與 -k", file=sys.stderr)
        return NO_TESTS
    return code


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--file", required=True, help="測試檔，相對於目前工作樹的根目錄，或工作樹內的絕對路徑")
    parser.add_argument("-k", action="append", default=[], help="測試名稱篩選，可重複")
    args = parser.parse_args()
    try:
        return run(args)
    except remote_suite.RemoteTestError as exc:
        show(exc.stdout, exc.stderr)
        print(exc, file=sys.stderr)
        if exc.signum:
            return 128 + exc.signum
        retryable = isinstance(exc, (remote_suite.RemoteUnavailableError, remote_suite.RemoteDisconnectError))
        return RETRY if retryable else ERROR
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(exc, file=sys.stderr)
        return ERROR


if __name__ == "__main__":
    sys.exit(main())
