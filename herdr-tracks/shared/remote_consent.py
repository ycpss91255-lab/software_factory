from datetime import date
import fcntl
import json
import os
from pathlib import Path
import re
import tempfile
import uuid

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


def request(url, marker):
    return (f"""結論：需要使用者同意一次遠端測試的傳送範圍（{url} ）。

設定檔有 [remote_test]，但沒有符合目前主機與範圍的同意紀錄，所以派工訊息不寫授權。流程照常繼續，同一主機與範圍不再重複詢問。

同意範圍（{SCOPE}）：{SCOPE_TEXT}。

同意後由使用者寫入 `<ws>/{RECORD}`，內容是 JSON 物件，四個欄位都必填：

- date：同意日期，格式 YYYY-MM-DD
- ssh_target：與設定檔 [remote_test] 的 ssh_target 完全相同，只寫在本機檔案，不貼到留言
- scope：{SCOPE}
- source：記錄這次同意的連結，已有 owner 決定時沿用該連結

主機或範圍改變後，原同意失效，需要重新同意。

{marker}

依據：{url}
""")


def _write(path, value):
    with tempfile.NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False) as tmp:
        json.dump(value, tmp, ensure_ascii=False)
    os.replace(tmp.name, path)


def ask_once(ws, config, post):
    target = configured_target(config)
    if not target or load(ws, config):
        return
    box = Path(ws, ".box")
    box.mkdir(parents=True, exist_ok=True)
    path = box / "remote-consent-asked.json"
    with (box / "remote-consent-asked.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            asked = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            asked = None
        current = {"ssh_target": target, "scope": SCOPE}
        if not isinstance(asked, dict) or not asked.get("id") or any(asked.get(k) != v for k, v in current.items()):
            asked = dict(current, id=uuid.uuid4().hex, sent=False)
            _write(path, asked)
        if asked.get("sent") is not True and post(f"<!-- herdr-tracks:remote-test-consent:{asked['id']} -->"):
            _write(path, dict(asked, sent=True))


def grant(ws, config):
    record = load(ws, config)
    if not record:
        return ""
    return (f"使用者已授權依任務指定的 role_remote.py 指令執行遠端測試，可傳送的範圍是{SCOPE_TEXT}。"
            f"同意紀錄在 {Path(ws, RECORD)}（同意日期 {record['date']}，決定 {record['source']} ）。")
