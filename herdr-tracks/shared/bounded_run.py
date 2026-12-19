import os
import subprocess


class CommandTimeout(RuntimeError):
    pass


def command_name(argv):
    tool, *args = argv
    while args and args[0] in ("-C", "-c", "--machine", "--no-optional-locks"):
        count = 1 if args[0] == "--no-optional-locks" else 2
        args = args[count:]
    if tool == "git" or args[:1] == ["api"]:
        return " ".join([tool, *args[:1]])
    if tool in ("gh", "herdr"):
        return " ".join([tool, *args[:2]])
    return os.path.basename(tool)


def timeout_seconds(argv):
    try:
        seconds = float(os.environ.get("HERDR_TRACKS_SUBPROCESS_TIMEOUT", ""))
        if 0 < seconds <= 86400:
            return seconds
    except ValueError:
        pass
    if argv[0] == "herdr" and "--timeout" in argv:
        return int(argv[argv.index("--timeout") + 1]) / 1000 + 30
    return 120


def run(argv, **kwargs):
    seconds = timeout_seconds(argv)
    try:
        return subprocess.run(argv, timeout=seconds, **kwargs)
    except subprocess.TimeoutExpired:
        raise CommandTimeout(f"{command_name(argv)} 逾時（{seconds:g} 秒）") from None


def capture(argv, **kwargs):
    try:
        return run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace", **kwargs)
    except CommandTimeout as e:
        return subprocess.CompletedProcess(argv, 124, "", str(e))
