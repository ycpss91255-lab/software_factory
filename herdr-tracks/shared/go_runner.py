import os
import re
import tomllib

GO_BOOL_FLAGS = frozenset({"-v", "-race"})
GO_VALUE_FLAGS = frozenset({"-run", "-count", "-timeout", "-tags"})
GO_COUNT_RX = re.compile(r"\d+")
GO_TIMEOUT_RX = re.compile(r"(?:[0-9]+(?:\.[0-9]+)?(?:ns|us|µs|μs|ms|s|m|h))+|0")
GO_TAGS_RX = re.compile(r"[A-Za-z0-9_., -]+")
GO_PKG_PART_RX = re.compile(r"[A-Za-z0-9_.+-]+")
GO_COMMAND_ARG_RX = re.compile(r"[\w./:@%+=,-]+")
GO_FAIL_RX = re.compile(r"^[ \t]*--- FAIL:[ \t]+(Test\S+?)(?:[ \t]+\([^)\r\n]+\))?[ \t]*$", re.M)
GO_BUILD_UNDEFINED_RX = re.compile(
    r"^[ \t]*(?:\./)?([^\s:]+_test\.go):\d+(?::\d+)?:[ \t]+undefined:[ \t]+"
    r"([^\W\d]\w*(?:\.[^\W\d]\w*)*)(?=\s|$)",
    re.M,
)


def _validate_flag_value(flag, value):
    if not value or any(ch in value for ch in ("\r", "\n", "\x00")):
        raise ValueError(f"go test 旗標 {flag} 缺少合法參數值")
    if flag == "-run":
        if "`" in value or "$(" in value:
            raise ValueError("go test -run 參數含不安全的指令展開")
        return
    if flag == "-count":
        if not GO_COUNT_RX.fullmatch(value):
            raise ValueError(f"go test -count 須為非負整數：{value}")
        return
    if flag == "-timeout":
        if not GO_TIMEOUT_RX.fullmatch(value):
            raise ValueError(f"go test -timeout 格式不合法：{value}")
        return
    if flag == "-tags":
        if not value.strip() or not GO_TAGS_RX.fullmatch(value):
            raise ValueError(f"go test -tags 格式不合法：{value}")
        return


def _validate_pkg(pkg):
    if "\\" in pkg or (pkg != "." and not pkg.startswith("./")):
        raise ValueError(f"go test 套件路徑須在 repo 內以 . 或 ./ 開頭：{pkg}")
    parts = pkg.split("/")
    for part in parts[1:]:
        if part in ("", ".", "..") or not GO_PKG_PART_RX.fullmatch(part):
            raise ValueError(f"go test 套件路徑不合法或超出 repo：{pkg}")


def validate_go_test_args(args):
    packages = []
    i = 0
    while i < len(args):
        tok = args[i]
        if not tok:
            raise ValueError("go test 參數不可為空")
        if tok in GO_BOOL_FLAGS:
            i += 1
            continue
        if "=" in tok and tok.startswith("-"):
            flag, value = tok.split("=", 1)
            if flag in GO_BOOL_FLAGS:
                if value not in ("true", "false"):
                    raise ValueError(f"go test 旗標 {flag} 的值不合法：{value}")
                i += 1
                continue
            if flag in GO_VALUE_FLAGS:
                _validate_flag_value(flag, value)
                i += 1
                continue
            raise ValueError(f"go test 不允許參數 {flag}")
        if tok in GO_VALUE_FLAGS:
            if i + 1 >= len(args):
                raise ValueError(f"go test 旗標 {tok} 缺少參數值")
            _validate_flag_value(tok, args[i + 1])
            i += 2
            continue
        if tok.startswith("-"):
            raise ValueError(f"go test 不允許參數 {tok}")
        _validate_pkg(tok)
        packages.append(tok)
        i += 1
    return packages


def configured_go_command(config=None):
    if config is None:
        config = os.environ.get("HERDR_TRACKS_CONFIG")
    if not config:
        return None
    with open(config, "rb") as stream:
        data = tomllib.load(stream)
    section = data.get("test")
    if not isinstance(section, dict) or "go_command" not in section:
        return None
    command = section["go_command"]
    if not isinstance(command, list) or not command or not all(
        isinstance(arg, str) and GO_COMMAND_ARG_RX.fullmatch(arg) for arg in command
    ):
        raise ValueError("無法執行：test.go_command 缺漏或含不安全參數")
    return command


def go_failure_names(text):
    return list(dict.fromkeys(GO_FAIL_RX.findall(text)))


def go_build_failures(text):
    if "[build failed]" not in text:
        return []
    items = []
    for path, symbol in GO_BUILD_UNDEFINED_RX.findall(text):
        path = re.sub(r"^(?:\./)+", "", path)
        items.append(f"{path}: undefined: {symbol}")
    return list(dict.fromkeys(items))


def go_red_markers(text):
    return list(dict.fromkeys([*go_failure_names(text), *go_build_failures(text)]))
