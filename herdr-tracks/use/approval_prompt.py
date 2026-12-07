#!/usr/bin/env python3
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
_PIPEFAIL_LINE = re.compile(r"^\s*set\s+-o\s+pipefail\s*$")
_DOLLAR = re.compile(r"^\s*\$\s+")
_COLLAPSED = re.compile(r"^\s*\[(?:…|\.\.\.)\s*\d+\s+lines?\]")


def _collapsed(lines):
    for ln in lines:
        if _OPTION.match(ln):
            return False
        if _COLLAPSED.match(ln):
            return True
    return False


def _edit_paths(lines):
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


def _question(lines, i, rx):
    if rx.search(lines[i]):
        return 1
    if i + 1 < len(lines) and not rx.search(lines[i + 1]) and rx.search(f"{lines[i].strip()} {lines[i + 1].strip()}"):
        return 2
    return 0


def _command_block(lines):
    block = []
    for nxt in lines:
        if _COLLAPSED.match(nxt):
            break
        if not block:
            if _DOLLAR.match(nxt):
                block.append(nxt)
            elif _OPTION.match(nxt):
                break
            continue
        if _OPTION.match(nxt):
            break
        block.append(nxt)
    return block


def _join_command(block):
    width = max((len(b.rstrip()) for b in block), default=0)
    cmd, ambiguous, prev_raw, prev = "", False, "", ""
    for j, raw in enumerate(block):
        s = _DOLLAR.sub("", raw).strip() if j == 0 else raw.strip()
        if j == 0:
            cmd = s
        elif not s:
            cmd += "\n"
        elif _PIPEFAIL_LINE.match(cmd.rsplit("\n", 1)[-1]):
            cmd += "\n" + s
        else:
            if prev and (prev.endswith(("-", "/")) or not re.search(r"\s", prev) and len(prev_raw.rstrip()) >= width):
                ambiguous = True
            cmd += ("" if cmd.endswith("\n") or not cmd else " ") + s
        prev_raw, prev = raw, s
    return cmd, ambiguous


def parse_prompt(screen):
    text = screen or ""
    lines = text.splitlines()
    if _TRUST_Q.search(text):
        return {"type": "trust"}
    for i, ln in enumerate(lines):
        k = _question(lines, i, _CODEX_EDIT_Q)
        if k:
            rest = lines[i + k:]
            if _collapsed(rest):
                return {"type": "edit", "paths": [], "collapsed": True}
            return {"type": "edit", "paths": _edit_paths(rest)}
        k = _question(lines, i, _CODEX_Q)
        if k:
            block = _command_block(lines[i + k:])
            cmd, ambiguous = _join_command(block)
            if _collapsed(lines[i + 1:]):
                return {"type": "command", "command": "", "collapsed": True, "visible": cmd.strip()}
            if ambiguous:
                return {"type": "command", "command": "", "ambiguous": True,
                        "visible": "\n".join(_DOLLAR.sub("", b).strip() for b in block).strip()}
            return {"type": "command", "command": cmd.strip()}
        if _CLAUDE_READ_Q.search(ln):
            window = lines[max(0, i - 6):i] + lines[i + 1:i + 4]
            for w in reversed(window):
                m = _PATH.search(w)
                if m:
                    return {"type": "read_outside", "path": m.group(1)}
            return {"type": "read_outside", "path": ""}
    return None
