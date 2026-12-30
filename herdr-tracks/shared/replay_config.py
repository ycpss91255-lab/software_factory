import json
import os
from pathlib import Path
import re


def dispatched_config(box, worktree):
    root = os.path.realpath(worktree)
    configs = set()
    parent = Path(root).parent
    issue = parent.name if parent.parent.name == "worktree" and parent.name.isdecimal() else "*"
    for path in Path(box).glob(f"lead-{issue}.state.json"):
        if not re.fullmatch(r"lead-\d+\.state\.json", path.name):
            continue
        with path.open(encoding="utf-8") as stream:
            state = json.load(stream)
        record = state.get("replay") if isinstance(state, dict) else None
        if isinstance(record, dict) and record.get("worktree") == root:
            config = record.get("config")
            if not isinstance(config, str) or not os.path.isabs(config):
                raise ValueError("派工設定檔紀錄無效")
            configs.add(config)
    if len(configs) > 1:
        raise ValueError("派工設定檔紀錄不一致")
    return next(iter(configs), None)


def checked_config(expected, supplied):
    if expected is None and supplied is None:
        return None
    if not expected or not supplied or not os.path.isabs(supplied):
        raise ValueError("缺少派工設定檔紀錄或設定檔絕對路徑")
    if not os.path.samefile(expected, supplied):
        raise ValueError("設定檔與派工紀錄不符")
    return expected
