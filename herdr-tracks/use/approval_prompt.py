#!/usr/bin/env python3
"""核准提示辨識（#346）：approvals.py 的判定與 herdr_drive.classify_block（lead_run 的 blocked 歸類）共用這一個函式，
避免一方判 blocked、另一方回「畫面上沒有核准提示」。只用標準函式庫。

parse_prompt(screen) 回傳：
  {"type": "trust"}                         信任資料夾提示
  {"type": "command", "command": "..."}     codex「Would you like to run the following command?」
  {"type": "edit", "paths": [...]}          codex「Would you like to make the following edits?」；Destination 可換行、
                                            可有多個檔案，解析不出時 paths 為空清單
  {"type": "read_outside", "path": "..."}   claude「Allow this read outside the working directories?」
  None                                      畫面上沒有核准提示
"""
import re

_CODEX_Q = re.compile(r"Would you like to run the following command\?")
_CODEX_EDIT_Q = re.compile(r"Would you like to make the following edits\?")
_CLAUDE_READ_Q = re.compile(r"Allow this read outside the working directories\?")
_TRUST_Q = re.compile(r"Quick safety check|Is this a project you created or one you trust|Yes, I trust this folder")
_OPTION = re.compile(r"^\s*(?:[›❯>]\s*)?\d+[.)]\s")
_PATH = re.compile(r"(/[^\s)\"']+|[A-Za-z]:[\\/][^\s)\"']*)")
_DEST = re.compile(r"^\s*Destinations?:\s*(.*)$")
_PATH_START = re.compile(r"^(?:/|~|\.{1,2}/|[A-Za-z]:[\\/])")
_END = re.compile(r"^\s*(?:Press enter|Description:)")


def _edit_paths(lines):
    """Destination 之後到空行或選項行為止：以 / ~ ./ ../ 或磁碟代號開頭的行是新路徑，其他行是上一個路徑換行的接續。"""
    out, seen = [], False
    for ln in lines:
        m = _DEST.match(ln)
        if not seen:
            if m:
                seen = True
                if m.group(1).strip():
                    out.append(m.group(1).strip())
            continue
        s = ln.strip()
        if not s:
            if out:
                break
            continue
        if _OPTION.match(ln) or _END.match(ln):
            break
        if out and not _PATH_START.match(s):
            out[-1] += s
        else:
            out.append(s)
    return out


def parse_prompt(screen):
    """從 pane 畫面辨認核准提示；沒有提示回傳 None（回傳格式見模組說明）。"""
    text = screen or ""
    lines = text.splitlines()
    if _TRUST_Q.search(text):
        return {"type": "trust"}
    for i, ln in enumerate(lines):
        if _CODEX_EDIT_Q.search(ln):
            return {"type": "edit", "paths": _edit_paths(lines[i + 1:])}
        if _CODEX_Q.search(ln):
            cmd = ""
            started = False
            for nxt in lines[i + 1:]:
                if not started:
                    m = re.match(r"^\s*\$\s+(.*)$", nxt)
                    if m:
                        started = True
                        cmd = m.group(1).strip()
                    elif _OPTION.match(nxt):
                        break
                    continue
                if _OPTION.match(nxt):
                    break
                # 空行是指令內的段落分隔（多段落 commit 訊息），不是指令結束；一律讀到選項行為止（#222）
                if not nxt.strip():
                    cmd += "\n"
                else:
                    cmd += ("" if cmd.endswith("\n") or not cmd else " ") + nxt.strip()
            return {"type": "command", "command": cmd.strip()}
        if _CLAUDE_READ_Q.search(ln):
            window = lines[max(0, i - 6):i] + lines[i + 1:i + 4]
            for w in reversed(window):
                m = _PATH.search(w)
                if m:
                    return {"type": "read_outside", "path": m.group(1)}
            return {"type": "read_outside", "path": ""}
    return None
