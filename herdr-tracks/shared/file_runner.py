import os
from pathlib import Path
import re
import tomllib


def configured_command():
    config = os.environ.get("HERDR_TRACKS_CONFIG")
    if config is None:
        return None
    with open(config, "rb") as stream:
        data = tomllib.load(stream)
    if "test" not in data:
        return None
    section = data["test"]
    command = section.get("command") if isinstance(section, dict) else None
    if not isinstance(command, list) or not command or not all(
        isinstance(arg, str) and re.fullmatch(r"[\w./:@%+=,-]+", arg) for arg in command
    ):
        raise ValueError("無法執行：test.command 缺漏或含不安全參數")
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


RUNNER_FAILURE_CODES = {7, 126, 127, 255}


def check_execution(code):
    if code < 0 or code in RUNNER_FAILURE_CODES:
        raise ValueError(f"無法執行：測試執行器退出碼 {code}")
