import os
from pathlib import Path
import re
import tomllib

from red_message import bats_failure_names


def configured_command(config=None, *, key="test"):
    if config is None:
        config = os.environ.get("HERDR_TRACKS_CONFIG")
    if config is None:
        return None
    with open(config, "rb") as stream:
        data = tomllib.load(stream)
    if key not in data:
        return None
    section = data[key]
    if key == "test" and isinstance(section, dict) and section and set(section) <= {"not_tests", "go_command"}:
        return None
    command = section.get("command") if isinstance(section, dict) else None
    if not isinstance(command, list) or not command or not all(
        isinstance(arg, str) and re.fullmatch(r"[\w./:@%+=,-]+", arg) for arg in command
    ):
        raise ValueError(f"無法執行：{key}.command 缺漏或含不安全參數")
    return command


def file_command(command, root, name):
    path = Path(name)
    root = Path(root).resolve(strict=True)
    target = root / path
    if (not re.fullmatch(r"[\w./-]+", name) or name.startswith("-") or path.is_absolute()
            or ".." in path.parts or str(path).startswith("-")
            or not target.resolve().is_relative_to(root) or not target.is_file()):
        raise ValueError("無法執行：須指定工作樹內的測試檔")
    return [*command, str(path)]


PYTHON_FAILURE = re.compile(
    r"^(?:(?:FAIL|ERROR): test_\w+ \(\w+(?:\.\w+)*\)(?: [^\r\n]+)?"
    r"|(?:FAILED|ERROR) \S+\.py::(?:\w+::)*test_\w+(?:\[[^\]\r\n]*\])?(?: - [^\r\n]+)?)\r?$",
    re.M,
)


def check_execution(code, output):
    if code and not PYTHON_FAILURE.search(output) and not bats_failure_names(output):
        raise ValueError(f"無法執行：測試執行器退出碼 {code}")
