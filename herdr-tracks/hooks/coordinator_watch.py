import json
import re
import shlex
import sys


WATCH = "python3 -I .herdr-tracks/app/use/coordinator.py watch --all --stuck"


def restricted(command):
    if product_watch(command):
        return False
    if re.search(r"""\bcoordinator\.py["']?\s+["']?(?:status|watch)\b""", command):
        return True
    return "lead_run.py" not in command and bool(re.search(r"(?<![\w./-])(?:while|until|for|watch)\s", command))


def product_watch(command):
    if re.search(r"[;&|<>()`$\n]", command):
        return False
    try:
        args = shlex.split(command)
    except ValueError:
        return False
    if len(args) < 6 or args[:2] != ["python3", "-I"] or args[3] != "watch":
        return False
    if not re.fullmatch(r"(?:/(?:[^/]+/)*)?\.herdr-tracks/app/use/coordinator\.py", args[2].removeprefix("./")):
        return False
    flags = set()
    i = 4
    while i < len(args):
        if args[i] in ("--all", "--stuck"):
            flags.add(args[i])
            i += 1
        elif args[i] in ("--state", "--ws", "--box", "--config", "--machine", "--stuck-after"):
            if i + 1 == len(args) or args[i + 1].startswith("-"):
                return False
            i += 2
        else:
            return False
    return flags == {"--all", "--stuck"} and "--state" in args


def main(event):
    tool = event.get("tool_name")
    options = event.get("tool_input") or {}
    command = options.get("command", "").strip()
    background = options.get("run_in_background") or re.search(r"(?<![&>])&(?!&)|\bnohup\b", command)
    if tool == "Monitor" or (tool == "Bash" and background):
        if restricted(command):
            print(f"派工監看只允許單獨執行 {WATCH} --state .box/coord/state.json --ws .", file=sys.stderr)
            return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(json.load(sys.stdin)))
