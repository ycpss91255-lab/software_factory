import os
from pathlib import Path
import re
import shlex
import sys

_SHARED = str(Path(__file__).resolve().parents[1] / "shared")
if _SHARED not in sys.path:
    sys.path.insert(0, _SHARED)
from go_runner import go_build_failures, go_failure_names, go_red_markers, validate_go_test_args  # noqa: E402

COMMAND = "指令"
SUMMARY = "失敗輸出摘要"
HEADER = re.compile(rf"^(?:{COMMAND}|{SUMMARY}|為何因預期原因失敗|對應 seam)[:：]")
LEGACY_NAME = re.compile(r"\btest_\w+\b(?!\.)", re.ASCII)
PYTHON_FAILURE = re.compile(
    r"(?:(?:FAIL|ERROR):[ \t]+(?:[a-zA-Z_]\w*\.)*|"
    r"(?:FAILED|ERROR)[ \t]+(?P<path>(?:[^:]|:(?!:))+)::(?:[^\s:\[]+::)*)"
    r"(?P<name>test_\w+)\b(?!\.)",
    re.ASCII,
)
BATS_FAILURE = re.compile(r"^[ \t]*not ok[ \t]+\d+[ \t]+(\S.*)$", re.M)
BATS_TIMING = re.compile(r" in \d+ms(?: # timeout after \d+s)?$")
BATS_NOTE = re.compile(r"[ \t]*(?:（[^（）]*）|\([^()]*\))$")
BATS_TEST = re.compile(r"[ \t]*@test[ \t]+(.*[^ \t])[ \t]+\{")
BATS_FUNCTION_TEST = re.compile(r"([^ \t()]+)[ \t]*\(?\)?[ \t]+\{[ \t]+#[ \t]*@test[ \t]*$")
BATS_PATH = re.compile(r"test/bats/(?:[\w-][\w.-]*/)*[\w-][\w.-]*\.bats")
REPLAY_ENV = {"PYTHONDONTWRITEBYTECODE"}
REPLAY_ENV_IGNORED = {"TMPDIR"}


def section(message, name):
    indented = re.search(rf"^{name}[:：][ \t]*\n((?:[ \t]+\S.*(?:\n|$))+)", message, re.M)
    if indented:
        return indented.group(1)
    lines = message.split("\n")
    for index, line in enumerate(lines):
        head = re.match(rf"{name}[:：](.*)", line)
        if not head:
            continue
        content = [head.group(1)] if head.group(1).strip() else []
        for following in lines[index + 1:]:
            if not following.strip() or HEADER.match(following):
                break
            content.append(following)
        if content:
            return "\n".join(content)
    return ""


def parse_replay_line(line):
    try:
        toks = shlex.split(line)
    except ValueError:
        raise ValueError("指令的引號不平衡") from None
    if "|" in toks:
        cut = toks.index("|")
        if toks[cut + 1:cut + 2] != ["tail"] or "|" in toks[cut + 1:]:
            raise ValueError("指令只能以 | tail 結尾")
        toks = toks[:cut]
    if toks[-1:] == ["2>&1"]:
        toks = toks[:-1]
    if toks[:3] == ["just", "test", "bats-path"]:
        if len(toks) != 4 or not BATS_PATH.fullmatch(toks[3]):
            raise ValueError("bats-path 只接受 test/bats/ 下的一個 .bats 檔")
        return "", {}, toks
    where = ""
    if len(toks) >= 3 and toks[0] == "cd" and toks[2] == "&&":
        where = toks[1]
        if os.path.isabs(where) or ".." in Path(where).parts:
            raise ValueError("cd 只能切到 repo 內的相對目錄")
        toks = toks[3:]
    env = {}
    had_env = False
    while toks and re.fullmatch(r"[A-Za-z_]\w*=\S*", toks[0]):
        had_env = True
        key, value = toks.pop(0).split("=", 1)
        if key in REPLAY_ENV_IGNORED:
            continue
        if key not in REPLAY_ENV:
            raise ValueError(f"不支援的環境變數 {key}")
        env[key] = value
    if toks[:2] == ["go", "test"]:
        if had_env:
            raise ValueError("go test 不支援環境變數前綴")
        validate_go_test_args(toks[2:])
        return where, {}, toks
    if not toks or not re.fullmatch(r"python3?(?:\.\d+)?", toks[0]):
        raise ValueError("只支援 python3 [-I] -m unittest|pytest、go test 或 just test bats-path …")
    rest = toks[1:]
    if rest[:1] == ["-I"]:
        rest = rest[1:]
    if rest[:2] not in (["-m", "unittest"], ["-m", "pytest"]):
        raise ValueError("只支援 python3 [-I] -m unittest|pytest、go test 或 just test bats-path …")
    if any(re.search(r"[;&|<>`$]", tok) for tok in rest):
        raise ValueError("指令含 shell 控制字元")
    return where, env, [sys.executable, "-I", *rest]


def replay_commands(message):
    found = section(message, COMMAND)
    if not found:
        raise ValueError("紅 commit 本文沒有「指令」段")
    lines = [line.strip() for line in found.splitlines()]
    commands = [line for line in lines if re.match(r"[A-Za-z]", line)]
    if not commands:
        raise ValueError("紅 commit 的「指令」段沒有可執行的指令")
    parsed = [(line, parse_replay_line(line)) for line in commands]
    if len({argv[0] for _, (_, _, argv) in parsed}) > 1:
        raise ValueError("同一紅燈不能混用不同語言的指令，合併輸出後無法辨別來源")
    return parsed


def without_bats_timing(name, declared=()):
    return name if name in declared else BATS_TIMING.sub("", name)


def bats_failure_names(text, declared=()):
    names = (without_bats_timing(name.rstrip(), declared) for name in BATS_FAILURE.findall(text))
    return list(dict.fromkeys(names))


def bats_test_names(source):
    names = []
    for line in source.replace("\r", "").split("\n"):
        found = BATS_TEST.match(line) or BATS_FUNCTION_TEST.search(line)
        if found:
            names.append(re.sub(r"^['\"]|['\"]$", "", found[1]).strip())
    return list(dict.fromkeys(names))


def bats_paths(message):
    return list(dict.fromkeys(argv[3] for _, (_, _, argv) in replay_commands(message) if argv[0] == "just"))


def unknown_bats_names(names, declared):
    known = {BATS_TIMING.sub("", name) for name in declared}
    return [name for name in names if name not in known]


def without_bats_note(name, declared):
    bare = BATS_TIMING.sub("", BATS_NOTE.sub("", name))
    if unknown_bats_names([name], declared) and not unknown_bats_names([bare], declared):
        return bare
    return name


def has_legacy_python_name(message):
    summary = BATS_FAILURE.sub("", section(message, SUMMARY))
    return LEGACY_NAME.search(summary) is not None


def python_failure_names(text, *, allow_indent=False, valid_path=None):
    names = (match["name"] for line in text.splitlines()
             if (match := PYTHON_FAILURE.match(line.lstrip() if allow_indent else line))
             if not match["path"] or valid_path is None or valid_path(match["path"]))
    return list(dict.fromkeys(names))


def summary_failure_details(message):
    summary = section(message, SUMMARY)
    if section(message, COMMAND):
        try:
            _, (_, _, argv) = replay_commands(message)[0]
        except ValueError:
            return "python", []
        if argv[0] == "just":
            kind = "bats"
        elif argv[0] == "go":
            kind = "go"
        else:
            kind = "python"
    else:
        if BATS_FAILURE.search(summary):
            kind = "bats"
        elif go_failure_names(summary) or go_build_failures(summary):
            kind = "go"
        else:
            kind = "python"
    if kind == "bats":
        return kind, bats_failure_names(summary)
    if kind == "go":
        return kind, go_red_markers(summary)
    return kind, python_failure_names(summary, allow_indent=True)


def summary_failures(message):
    kind, names = summary_failure_details(message)
    return kind == "bats", names


def summary_names(message):
    return summary_failure_details(message)[1]
