import json
import re
import shlex
import sys


WATCH = "python3 -I .herdr-tracks/app/use/coordinator.py watch --all --stuck"


def restricted(command):
    if product_watch(command):
        return False
    return restricted_shell(command)


def restricted_shell(command):
    lexer = shlex.shlex(command.replace("\n", ";"), posix=True, punctuation_chars=";&|()")
    lexer.whitespace_split = True
    lexer.commenters = ""
    try:
        tokens = list(lexer)
    except ValueError:
        return True
    loop = lead = False
    start = True
    for i, token in enumerate(tokens):
        if re.fullmatch(r"[;&|()]+", token):
            start = True
            continue
        name = token.rsplit("/", 1)[-1]
        if name == "coordinator.py" and i + 1 < len(tokens) and tokens[i + 1] in ("status", "watch"):
            return True
        if not start:
            continue
        if token in ("do", "then", "else", "{", "nohup", "exec", "command", "env", "!") or re.match(r"\w+=", token):
            continue
        start = False
        if name in ("while", "until", "for", "watch"):
            loop = True
        if name in ("bash", "sh") and i + 2 < len(tokens) and tokens[i + 1] in ("-c", "-lc"):
            if restricted_shell(tokens[i + 2]):
                return True
        if name == "lead_run.py":
            lead = True
        if re.fullmatch(r"python(?:3(?:\.\d+)?)?", name):
            for arg in tokens[i + 1:]:
                if arg in ("-I", "-u", "-B", "-O", "--"):
                    continue
                if arg.rsplit("/", 1)[-1] == "lead_run.py":
                    lead = True
                break
    return loop and not lead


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
            print(f"派工監看只允許單獨執行 {WATCH} --state .box/state.json --ws .", file=sys.stderr)
            return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(json.load(sys.stdin)))
