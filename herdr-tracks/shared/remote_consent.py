from datetime import date
import json
from pathlib import Path
import re

from path_rules import configured_paths

RECORD = ".herdr-tracks/settings/remote_test_consent.json"
SCOPE = "worktree-v1"
SCOPE_TEXT = ("各 issue 工作目錄的程式與測試，包括未提交的新檔案，不含被 git 忽略的檔案，"
              "只送到設定檔 [remote_test] 指定的主機，執行後不留檔案")


def configured_target(config):
    if not config:
        return None
    try:
        section = configured_paths(config).get("remote_test")
    except (OSError, ValueError):
        return None
    value = section.get("ssh_target") if isinstance(section, dict) else None
    return value.strip() or None if isinstance(value, str) else None


def _valid_date(value):
    try:
        return date.fromisoformat(value).isoformat() == value
    except (TypeError, ValueError):
        return False


def load(ws, config):
    target = configured_target(config)
    if not ws or not target:
        return None
    try:
        record = json.loads(Path(ws, RECORD).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(record, dict) or record.get("ssh_target") != target or record.get("scope") != SCOPE:
        return None
    source = record.get("source")
    if not _valid_date(record.get("date")) or not isinstance(source, str) or not re.fullmatch(r"https?://[!-~]+", source):
        return None
    return record


def grant(ws, config):
    record = load(ws, config)
    if not record:
        return ""
    return (f"使用者已授權依任務指定的 role_remote.py 指令執行遠端測試，可傳送的範圍是{SCOPE_TEXT}。"
            f"同意紀錄在 {Path(ws, RECORD)}（同意日期 {record['date']}，決定 {record['source']} ）。")
