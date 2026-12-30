#!/usr/bin/env python3
import re
import unicodedata

_CODEX_Q = re.compile(r"^\s*Would you like to run the following command\?\s*$")
_CODEX_INPUT_Q = re.compile(r"^\s*Would you like to send input to terminal \d+\?\s*$")
_CODEX_EDIT_Q = re.compile(r"^\s*Would you like to make the following edits\?\s*$")
_CLAUDE_READ_Q = re.compile(r"^\s*Allow this read outside the working directories\?\s*$")
_TRUST_Q = re.compile(r"^\s*(?:Quick safety check|Is this a project you created or one you trust|"
                      r"(?:[›❯>]\s*)?(?:\d+[.)]\s+)?Yes, I trust this folder\s*$)")
_OPTION = re.compile(r"^\s*(?:[›❯>]\s*)?\d+[.)]\s")
_PATH = re.compile(r"(/[^\s)\"']+|[A-Za-z]:[\\/][^\s)\"']*)")
_DEST = re.compile(r"^\s*Destinations?:\s*(.*)$")
_PATH_START = re.compile(r"^(?:/|~|\.{1,2}/|[A-Za-z]:[\\/])")
_END = re.compile(r"^\s*(?:Press enter|Description:)")
_PIPEFAIL_LINE = re.compile(r"^\s*set\s+-o\s+pipefail\s*$")
_HEADER = re.compile(r"^\s*•\s+(?:Added|Edited|Deleted)\s+(\S.*)$")
_COUNTS = re.compile(r"\s*\(\+\d+\s*-\d+\)\s*$")
_DOLLAR = re.compile(r"^\s*\$\s+")
_COLLAPSED = re.compile(r"^\s*\[(?:…|\.\.\.)\s*\d+\s+lines?\]")


def _collapsed(lines):
    for ln in lines:
        if _OPTION.match(ln):
            return False
        if _COLLAPSED.match(ln):
            return True
    return False


def _header_paths(lines):
    out = set()
    for i, ln in enumerate(lines):
        m = _HEADER.match(ln)
        if not m:
            continue
        text, j = m.group(1).strip(), i + 1
        while not _COUNTS.search(text) and j < min(len(lines), i + 5) and lines[j].strip() \
                and not _HEADER.match(lines[j]):
            text += lines[j].strip()
            j += 1
        if _COUNTS.search(text):
            out.add(re.sub(r"\s+", "", _COUNTS.sub("", text)))
    return out


def _edit_paths(lines, known=frozenset()):
    items, seen = [], False
    for ln in lines:
        m = _DEST.match(ln)
        if not seen:
            if m:
                seen = True
                if m.group(1).strip():
                    items.append([(m.group(1).strip(), False)])
            continue
        s = ln.strip()
        if not s:
            if items:
                break
            continue
        if _OPTION.match(ln) or _END.match(ln):
            break
        if m:
            items.append([(m.group(1).strip(), False)] if m.group(1).strip() else [])
            continue
        if items and not items[-1]:
            items[-1].append((s, False))
        elif items and not _PATH_START.match(s):
            items[-1].append((s, False))
        elif items and any(k.startswith("".join(t for t, _ in items[-1]) + s) for k in known):
            items[-1].append((s, True))
        else:
            items.append([(s, False)])
    out = []
    for item in filter(None, items):
        whole = "".join(t for t, _ in item)
        if whole in known or not any(slash for _, slash in item):
            out.append(whole)
            continue
        cur = ""
        for t, slash in item:
            if slash:
                out.append(cur)
                cur = ""
            cur += t
        out.append(cur)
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


def _agy_command(lines, width):
    block = "\n".join(line.rstrip() for line in lines).strip("\n").splitlines()
    if not block or not re.match(r"^   \S", block[0]) or _DOLLAR.match(block[0]):
        return ""
    for previous, continuation in zip(block, block[1:]):
        if not continuation or continuation[0].isspace() or previous.endswith(("-", "/")):
            return ""
        if width and sum(2 if unicodedata.east_asian_width(c) in "WF" else 1
                         for c in previous + continuation[0]) > width:
            return ""
    block[0] = block[0][3:]
    command = " ".join(block)
    if "Command" in block or "Run this command?" in block or re.search(r"…|\.\.\.", command):
        return ""
    return command


def _agy_options_ready(options):
    if not options or options[0] != "> 1. Yes, run command":
        return False
    rows = [s for s in options if re.match(r"^(?:> )?[1-4]\. ", s)]
    return (len(rows) == 4 and rows[1].startswith("2. Yes, and always allow")
            and rows[2].startswith("3. Yes, and always allow") and rows[3] == "4. No, cancel")


def _agy_prompt(lines):
    clean = [line.strip() for line in lines]
    marker = "Requesting permission for:"
    for i in reversed(range(len(clean))):
        if clean[i] != "Run this command?":
            continue
        options = clean[i + 1:]
        if marker not in clean[:i] and options[:1] != ["> 1. Yes, run command"]:
            continue
        prompt = {"type": "command", "agy": True, "command": "", "reason": ""}
        if clean[:i].count(marker) != 1:
            return prompt
        start = clean.index(marker)
        header = next((j for j in reversed(range(start)) if clean[j] == "Command"), None)
        if header is None or any(lines[j].rstrip() != clean[j] for j in (header, start, i)):
            return prompt
        details = [line.rstrip() for line in lines[header + 1:start]]
        width = None
        if details and re.fullmatch("─+", details[0]):
            if len(details) < 2 or details[1]:
                return prompt
            width = len(details[0])
            details = [s for s in details[2:] if s]
        elif not details:
            return prompt
        if details and not details[0].startswith("Reason: "):
            return prompt
        prompt["reason"] = " ".join(details).removeprefix("Reason:").strip()
        prompt["command"] = _agy_command(lines[start + 1:i], width)
        if not _agy_options_ready(options):
            prompt["pending_options"] = True
        return prompt


def parse_prompt(screen, kind=None):
    lines = (screen or "").splitlines()
    if lines:
        lines[0] = re.sub(r"^[\w-]+：", "", lines[0])
    start = boundary = 0
    command_start = None
    current = agy_header = 0
    questions = []
    for i, ln in enumerate(lines):
        if ln.rstrip() == "Command":
            agy_header = i
        if _TRUST_Q.match(ln):
            question = "trust"
        elif ln.strip() == "Run this command?":
            question = "agy"
        elif _question(lines, i, _CLAUDE_READ_Q):
            question = "claude"
        elif any(_question(lines, i, rx) for rx in (_CODEX_INPUT_Q, _CODEX_EDIT_Q, _CODEX_Q)):
            question = "codex"
        else:
            question = None
        if question:
            if boundary > start:
                start = boundary
                questions.clear()
                command_start = None
            if (question == "agy" and kind in (None, "agy") and agy_header > current
                    and "Requesting permission for:" in lines[agy_header:i]):
                questions.clear()
            if (question in ("codex", "claude") and question not in questions
                    and (kind == question or kind is None and all(q in ("agy", "trust") for q in questions))):
                command_start = None
                questions.clear()
            if not questions:
                current = i
            questions.append(question)
            if command_start is None and _question(lines, i, _CODEX_Q):
                command_start = i
        if command_start is not None:
            if (ln.strip() == "3. No, and tell Codex what to do differently (esc)"
                    and i >= command_start + 3
                    and lines[i - 2].strip() == "› 1. Yes, proceed (y)"
                    and lines[i - 1].strip().startswith("2. Yes, and don't ask again")):
                boundary = i + 1
                command_start = None
        elif re.match(r"^\s*[›❯>]\s*\d+[.)]\s+(?:Yes|No)\b", ln):
            boundary = i + 1
    lines = lines[start:]
    if "trust" in questions:
        return {"type": "trust"}
    if "agy" in questions and not any(q in ("codex", "claude") for q in questions):
        return _agy_prompt(lines)
    if len(questions) > 1:
        return {"type": "conflict"}
    for i in range(current - start, len(lines)):
        ln = lines[i]
        if _question(lines, i, _CODEX_INPUT_Q):
            return {"type": "terminal_input"}
        k = _question(lines, i, _CODEX_EDIT_Q)
        if k:
            rest = lines[i + k:]
            if _collapsed(rest):
                return {"type": "edit", "paths": [], "collapsed": True}
            return {"type": "edit", "paths": _edit_paths(rest, _header_paths(lines[:i]))}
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
