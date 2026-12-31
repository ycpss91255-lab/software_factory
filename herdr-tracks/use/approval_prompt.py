#!/usr/bin/env python3
import re
import unicodedata

_CODEX_Q = re.compile(r"^\s*Would you like to run the following command\?\s*$")
_CODEX_INPUT_Q = re.compile(r"^\s*Would you like to send input to terminal \d+\?\s*$")
_CODEX_EDIT_Q = re.compile(r"^\s*Would you like to make the following edits\?\s*$")
_CLAUDE_READ_Q = re.compile(r"^Allow this read outside the working directories\?\s*$")
_TRUST_Q = re.compile(r"^\s*(?:Quick safety check|Is this a project you created or one you trust|"
                      r"(?:[›❯>]\s*)?(?:\d+[.)]\s+)?Yes, I trust this folder\s*$)")
_OPTION = re.compile(r"^\s*(?:[›❯>]\s*)?\d+[.)]\s")
_PATH = re.compile(r"(/[^\s)\"']+|[A-Za-z]:[\\/][^\s)\"']*)")
_DEST = re.compile(r"^\s*Destinations?:\s*(.*)$")
_PATH_START = re.compile(r"^(?:/|~|\.{1,2}/|[A-Za-z]:[\\/])")
_END = re.compile(r"^\s*(?:Press enter|Description:)")
_PIPEFAIL_LINE = re.compile(r"^\s*set\s+-o\s+pipefail\s*$")
_HEADER = re.compile(r"^• (?:Added|Edited|Deleted) (\S.*)$")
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
    end = len(lines)
    while end and not lines[end - 1]:
        end -= 1
    start = end
    while start and lines[start - 1]:
        start -= 1
    lines = lines[start:end]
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
        else:
            prefix = "".join(t for t, _ in items[-1]) if items else ""
            if prefix and prefix not in known and s not in known and any(k.startswith(prefix + s) for k in known):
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
    if options[-1:] == ["  ↑/↓ Navigate · tab Amend · ctrl+g edit/expand command"]:
        options = options[:-1]
    return (len(options) == 4 and options[0] == "> 1. Yes, run command"
            and options[1].startswith("  2. Yes, and always allow ")
            and options[2].startswith("  3. Yes, and always allow ")
            and options[3] == "  4. No, cancel")


def _agy_prompt(lines):
    marker = "Requesting permission for:"
    for i in reversed(range(len(lines))):
        if lines[i].strip() != "Run this command?":
            continue
        options = [s for s in lines[i + 1:] if s]
        if marker not in lines[:i] and options[:1] != ["> 1. Yes, run command"]:
            continue
        prompt = {"type": "command", "agy": True, "command": "", "reason": ""}
        if lines[i] != "Run this command?" or lines.count("Run this command?") != 1:
            return dict(prompt, type="conflict", pending_options=True)
        if lines[:i].count(marker) != 1:
            return dict(prompt, type="conflict", pending_options=True)
        start = lines.index(marker)
        header = next((j for j in reversed(range(start)) if lines[j] == "Command"), None)
        if header is None:
            return prompt
        details = lines[header + 1:start]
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
        if any(_OPTION.match(line) for line in lines[start + 1:i]):
            return prompt
        prompt["command"] = _agy_command(lines[start + 1:i], width)
        if not _agy_options_ready(options):
            prompt["pending_options"] = True
        return prompt


_CODEX_QUESTIONS = (_CODEX_Q, _CODEX_EDIT_Q, _CODEX_INPUT_Q)


def _codex_menu(lines):
    end = len(lines)
    if end and lines[-1] == "  Press enter to confirm or esc to cancel":
        end -= 1
    if end and lines[end - 1] == "↓":
        end -= 1
    for i in reversed(range(end)):
        if lines[i] not in ("› 1. Yes, proceed (y)", "› 1. Yes", "› 1. Yes (y)"):
            continue
        tail = [line for line in lines[i + 1:end] if line]
        if tail and tail[0].startswith("  2. Yes, and don't ask again"):
            tail.pop(0)
            while tail and tail[0].startswith("     ") and not _OPTION.match(tail[0]):
                tail.pop(0)
            number = 3
        else:
            number = 2
        if not tail or tail == ["  2. No (esc)"] or tail == [f"  {number}. No, and tell Codex what to do differently (esc)"]:
            return i
        break
    return None


def _codex_prompt(lines, preserve_lines=False):
    questions = []
    for i, line in enumerate(lines):
        if not re.match(r"^  \S", line):
            continue
        for rx in _CODEX_QUESTIONS:
            size = _question(lines, i, rx)
            if size and (size == 1 or re.match(r"^  \S", lines[i + 1])):
                questions.append((i, size, rx))
    if not questions:
        return None
    end = _codex_menu(lines)
    if len(questions) != 1 or end is None:
        return {"type": "conflict"}
    i, size, rx = questions[0]
    rest = lines[i + size:end]
    if end < i + size or any(_OPTION.match(line) or any(_question(rest, j, q) for q in _CODEX_QUESTIONS)
                             for j, line in enumerate(rest)):
        return {"type": "conflict"}
    if rx is _CODEX_INPUT_Q:
        return {"type": "terminal_input"}
    if rx is _CODEX_EDIT_Q:
        if _collapsed(rest):
            return {"type": "edit", "paths": [], "collapsed": True}
        return {"type": "edit", "paths": _edit_paths(rest, _header_paths(lines[:i]))}
    starts = [j for j, line in enumerate(rest) if _DOLLAR.match(line)]
    if not starts and _collapsed(rest):
        return {"type": "command", "command": "", "collapsed": True, "visible": ""}
    if not starts:
        return {"type": "command", "command": ""}
    if len(starts) != 1 or not rest[starts[0]].startswith("  $ "):
        return {"type": "conflict"}
    block = rest[starts[0]:]
    if _collapsed(rest):
        stop = next(j for j, line in enumerate(rest) if _COLLAPSED.match(line))
        cmd, _ = _join_command(rest[starts[0]:stop])
        return {"type": "command", "command": "", "collapsed": True, "visible": cmd.strip()}
    if preserve_lines:
        visible = "\n".join(_DOLLAR.sub("", line).strip() for line in block).strip()
        if "\n" in visible:
            first, _, rest = visible.partition("\n")
            if _PIPEFAIL_LINE.match(first) and "\n" not in rest:
                return {"type": "command", "command": visible, "confirmed_breaks": True}
            return {"type": "command", "command": "", "ambiguous": True, "visible": visible}
    cmd, ambiguous = _join_command(block)
    if ambiguous:
        return {"type": "command", "command": "", "ambiguous": True,
                "visible": "\n".join(_DOLLAR.sub("", b).strip() for b in block).strip()}
    return {"type": "command", "command": cmd.strip()}


def _hook_command(rows, width):
    if not rows or not rows[0].startswith(" "):
        return ""
    framed = rows[0].startswith(" │ ")
    command = rows[0][3:] if framed else rows[0][1:]
    if not command.strip() or (len(rows) > 1 and not framed):
        return ""
    for previous, row in zip(rows, rows[1:]):
        if not re.match(r" │  \S", row):
            return ""
        word = row[4:].split()[0]
        if sum(2 if unicodedata.east_asian_width(c) in "WF" else 1
               for c in previous + " " + word) <= width:
            return ""
        command += row[3:]
    if re.search(r"Do you want to proceed\?|❯|[12]\. (Yes|No)\b", command):
        return ""
    return command


def _hook_prompt(lines):
    conflict = {"type": "conflict"}
    question = " Do you want to proceed?"
    if lines.count(question) != 1 or lines.count(" Bash command") != 1:
        return conflict
    q = lines.index(question)
    title = lines.index(" Bash command")
    if not title or not re.fullmatch("─+", lines[title - 1]):
        return conflict
    width = len(lines[title - 1])
    if lines[q:q + 3] != [question, " ❯ 1. Yes", "   2. No"]:
        return conflict
    if not re.fullmatch("─+ [\\w.-]+ ─", lines[-1]) or len(lines[-1]) != width:
        return conflict
    if " ".join(line.strip() for line in lines[q + 3:-1] if line) != (
            "tab to amend · ctrl+x r to report unwanted prompt · esc to cancel"):
        return conflict
    rules = [i for i in range(title + 1, q) if re.fullmatch("─+|╌+", lines[i])]
    if len(rules) != 2:
        return conflict
    start, end = rules
    if len(lines[start]) != width or lines[start] != lines[end]:
        return conflict
    command = _hook_command(lines[start + 1:end], width)
    if not command:
        return conflict
    details = [line for line in lines[end + 1:q] if line]
    if details and details[-1].strip() == "settings.json to update hooks":
        details.pop()
    if any(not line.startswith(" │ ") for line in details):
        return conflict
    marker = "Hook PreToolUse:Bash requires confirmation for this command:"
    message = " ".join(line[3:].strip() for line in details)
    if not message.startswith(marker + " ") or message.count(marker) != 1:
        return conflict
    reason = message[len(marker):].removesuffix(" [settings]").strip()
    if not reason:
        return conflict
    return {"type": "command", "command": command, "hook_reason": reason}


def _claude_prompt(lines):
    if any(line.startswith(" │ Hook PreToolUse:Bash") for line in lines):
        return _hook_prompt(lines)
    if "Bash command" in lines and " Do you want to proceed?" in lines:
        menu = [" Do you want to proceed?", " ❯ 1. Yes", "   2. No"]
        if lines.count("Bash command") != 1 or lines[-3:] != menu:
            return {"type": "conflict"}
        block = lines[lines.index("Bash command") + 1:-3]
        if any(line and (not line.startswith("   ") or _OPTION.match(line)) for line in block):
            return {"type": "conflict"}
        command = "\n".join(line[3:] for line in block).strip()
        if not command:
            return {"type": "conflict"}
        if "\n" in command:
            return {"type": "command", "claude_bash": True, "ambiguous": True, "visible": command, "command": ""}
        return {"type": "command", "claude_bash": True, "command": command}
    if lines and re.fullmatch("─+", lines[-1]):
        lines = [line.removeprefix(" ") for line in lines[:-1]]
    questions = [i for i, line in enumerate(lines) if _CLAUDE_READ_Q.fullmatch(line)]
    if not questions:
        return None
    i = questions[-1]
    if len(questions) != 1 or lines[i + 1:] != [
            "❯ 1. Yes, allow reading from this directory (always)",
            "  2. No, and don't ask again", "  3. No, ask again next time", "  4. Yes, but ask again next time"]:
        return {"type": "conflict"}
    for line in reversed(lines[max(0, i - 6):i]):
        match = _PATH.search(line)
        if match:
            return {"type": "read_outside", "path": match.group(1)}
    return {"type": "read_outside", "path": ""}


def parse_prompt(screen, kind=None, *, preserve_lines=False):
    lines = [line.rstrip() for line in (screen or "").rstrip().splitlines()]
    if lines:
        lines[0] = re.sub(r"^[\w-]+：", "", lines[0])
    if (lines and _TRUST_Q.match(lines[-1])) or lines[-2:] == ["❯ 1. Yes, I trust this folder", "  2. No, exit"]:
        return {"type": "trust"}
    parsers = {"codex": _codex_prompt, "claude": _claude_prompt, "agy": _agy_prompt}
    if kind is not None:
        if kind == "codex":
            prompt = _codex_prompt(lines, preserve_lines)
        else:
            prompt = parsers[kind](lines) if kind in parsers else None
        if prompt:
            return prompt
        for other, parse in parsers.items():
            if other != kind and (foreign := parse(lines)):
                return {"type": "conflict", "visible": foreign.get("command", "")}
        return None
    prompts = [p for parse in parsers.values() if (p := parse(lines))]
    if len(prompts) > 1:
        return {"type": "conflict"}
    return prompts[0] if prompts else None
