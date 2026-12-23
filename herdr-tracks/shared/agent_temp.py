import os
from pathlib import Path
import re


def issue_dir(ws, issue):
    if not Path(ws).is_absolute() or not re.fullmatch("[0-9]+", str(issue)):
        raise ValueError("工作區或 issue 無效")
    path = Path(ws).resolve() / ".box" / "tmp" / str(issue)
    if path.resolve() != path:
        raise ValueError("暫存路徑不可經過連結")
    return path


def private_dir():
    name = os.environ["HERDR_TRACKS_AGENT_NAME"]
    if not re.fullmatch(r"[\w.-]+", name) or name in (".", ".."):
        raise ValueError("agent 名稱無效")
    path = issue_dir(os.environ["HERDR_TRACKS_WS"], os.environ["HERDR_TRACKS_ISSUE"]) / name
    if path.resolve() != path:
        raise ValueError("暫存目錄不可為連結")
    return path
