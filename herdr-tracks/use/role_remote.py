#!/usr/bin/env python3
import argparse
import os
import re
import subprocess
import sys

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


def run(args):
    config = os.environ.get("HERDR_TRACKS_CONFIG")
    rcfg = remote_suite.load_config(config)
    if rcfg is None:
        raise ValueError("設定檔沒有 [remote_test]，請直接在本機執行測試")
    root, name = locate(args.file)
    command = build_command(root, name, args.k, config)
    result = remote_suite.run_remote(root, command, rcfg, timeout=TIMEOUT, untracked=True)
    show(result["stdout"], result["stderr"])
    code = result["returncode"]
    if code == TIMED_OUT:
        print(f"遠端測試逾時（{TIMEOUT} 秒）", file=sys.stderr)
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
