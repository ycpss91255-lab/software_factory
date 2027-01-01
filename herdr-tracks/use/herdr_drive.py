#!/usr/bin/env python3
import argparse
import hashlib
import json
import ntpath
import os
import shlex
import re
import secrets
import subprocess
import sys
import tempfile
import time
import tomllib
from datetime import datetime, timedelta
from pathlib import Path, PureWindowsPath
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "gates"))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shared"))
import bounded_run  # noqa: E402
import pr_gates  # noqa: E402
from policy import HERDR_MANUAL, manual_herdr  # noqa: E402
from approval_prompt import parse_prompt  # noqa: E402
import team_layout  # noqa: E402
import tool_paths  # noqa: E402

def default_box(ws=None):
    if not ws:
        raise ValueError("需要工作區（--ws 或 --box）：暫存一律放在 <ws>/.box，不放家目錄或系統暫存區（#390）")
    return os.path.join(ws, ".box")


def tmp_dir(box):
    return os.path.join(box, "tmp")


def box_in_worktree(box):
    p = os.path.abspath(box)
    while p and not os.path.isdir(p):
        parent = os.path.dirname(p)
        if parent == p:
            return False
        p = parent
    try:
        r = subprocess.run(["git", "-C", p, "rev-parse", "--show-toplevel"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return False
    if r.returncode != 0 or not r.stdout.strip():
        return False
    top = os.path.realpath(r.stdout.strip())
    return (os.path.realpath(p) + os.sep).startswith(top + os.sep)


def legacy_box(ws):
    import target
    p = os.path.join(target.path(ws), ".cache", "agents")
    return p if os.path.isdir(p) else None


MACHINE = None
REMOTE_BOX = "herdr_box"


def hbase():
    return ["herdr", "--machine", MACHINE] if MACHINE else ["herdr"]


def herdr(*args, check=True):
    argv = [*hbase(), *args]
    if manual_herdr(argv):
        raise ValueError(HERDR_MANUAL)
    p = bounded_run.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if check and p.returncode != 0:
        raise RuntimeError(f"herdr {' '.join(args)} 失敗：{p.stderr.strip() or p.stdout.strip()}")
    if p.returncode != 0:
        return {"error": p.stderr.strip() or p.stdout.strip()}
    out = p.stdout.strip()
    try:
        return json.loads(out) if out else {}
    except json.JSONDecodeError:
        return {"raw": out}


def agent_status(name):
    p = bounded_run.run([*hbase(), "agent", "get", name], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if p.returncode != 0:
        return None
    return json.loads(p.stdout)["result"]["agent"]["agent_status"]


def _blank(text):
    return not (text or "").strip()


def screen(name, lines=80):
    def read(*args):
        p = bounded_run.run([*hbase(), "agent", "read", name, *args],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        return p.stdout
    text = read("--source", "visible")
    if _blank(text):
        text = read("--source", "recent-unwrapped", "--lines", str(lines))
    return text


TRUST_SCREEN = re.compile(
    r"^Quick\s+safety\s+check:\s+[Ii]s\s+this\s+a\s+project\s+you\s+created\s+or\s+one\s+you\s+trust\?\n"
    r"(?:1\. Yes, I trust this folder(?:\n2\. No, exit)?|No, exit\nYes, I trust this folder)\Z"
    r"|^Folder access\n.+\nTrust this folder\? (?s:.*?)^Your trust decision will be saved\.\n"
    r"1\. Trust and continue\n2\. Back to Agent Command Center\nenter continue · esc back · \^c quit\Z"
    r"|^Accessing workspace:\n.+\nDo you trust the contents of this project\?\n"
    r"Antigravity CLI requires permission to read, edit, and execute files here\.\n"
    r"Yes, I trust this folder\nNo, exit\n↑/↓ Navigate · enter Confirm(?:\n.+ · .+)?\Z"
    r"|^Trust this (?:folder|repository and your home folder)\?\n(?s:.*?)"
    r"^No, exit\nYes, I trust this (?:folder|repository and my home folder)\nenter to confirm · esc to cancel\Z"
    r"|^Adding a new\s+directory:\n(?s:.*?)^No, start without it\nYes, add it\nenter to confirm · esc to exit\Z",
    re.M)
LOGIN_SCREEN = re.compile(
    r"^Select login method:\n1\. Claude account with subscription.*(?:\n(?:or )?Enterprise)?\n"
    r"2\. Anthropic Console account.*\n3\. 3rd-party platform.*(?:\n(?:(?:Google )?Vertex )?AI)?\Z"
    r"|^Select login method:\n1\. Continue with Google\n2\. Use enterprise SSO\n↑/↓ Navigate · enter Select\Z"
    r"|^Choose how you want to use Codex\.\n1\. Sign in with ChatGPT\nUsage included with .*(?:\nplans)?\n"
    r"2\. Sign in with Device Code\nSign in from another device .*\n"
    r"3\. Sign in another way\nUse an API key .*\nPress enter to continue\Z", re.M)
OUTSIDE_SCREEN = re.compile(
    r"^Allow this read outside the working directories\?\n1\. Yes, allow reading from this directory \(always\)\n"
    r"(?:2\. No, and don't ask again\n3\. No, ask again next time\n)?"
    r"4\. Yes, but ask again next time(?:\n─{20,})?\Z", re.M)
BLOCK_RULES = [
    ("trust_folder",
     TRUST_SCREEN,
     "資料夾尚未被該 CLI 信任：下層 pane 需要人介入屬規則或工具缺陷，以 needs-coordinator 上報，由 coordinator 修正信任設定（trust.py、[trust] auto_worktrees）；不請使用者在下層 pane 確認，driver 不會代按（#380）"),
    ("outside_cwd",
     OUTSIDE_SCREEN,
     "agent 想讀取工作目錄之外的檔案：把檔案放到 agent 的 cwd 底下（例如 --remote-box）；仍需要就以 needs-coordinator 上報，不請使用者在下層 pane 批准（#380）"),
    ("login_required",
     LOGIN_SCREEN,
     "該 CLI 尚未登入或授權：以 needs-coordinator 上報，由 coordinator 安排在該機器完成登入後重跑；不請使用者操作下層 pane（#380）"),
]
INPUT_HINT = "agent 輸入框有清不掉的文字（#356），沒有交派：以相同參數重跑；仍清不掉就以 needs-coordinator 上報，不請使用者操作下層 pane（#380）"
APPROVAL_HINT = ("agent 停在核准提示（指令或檔案編輯）：執行 lead_run 給的 approve_cmd（approvals.py handle），依政策判定後回應並留稽核；"
                 "不要手動按鍵")
_SECRET = re.compile(r"(gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9_-]{20,})")
SECRET_KV = re.compile(r"(?i)\b([A-Z0-9_]*(?:TOKEN|SECRET|PASSWORD|PASSWD|API_KEY))(\s*[=:]\s*)\S+")
_SECRET_VALUE = re.compile(
    r"""(?i)\b([A-Z0-9_]*(?:TOKEN|SECRET|PASSWORD|PASSWD|API_KEY)["']?)(\s*[=:]\s*|[ \t]+)("[^"\n]*"|'[^'\n]*'|\S+)""")
_AUTH_LINE = re.compile(r"""(?i)\b(authorization["']?\s*[=:]\s*)[^\r\n]+""")
_BEARER = re.compile(r"(?i)\b(bearer[ \t]+)\S+")
_HERDR_CODE = re.compile(r'"code"\s*:\s*"([A-Za-z0-9_.-]+)"|\b([a-z]+(?:_[a-z]+)+):')
_HOME = re.compile(r"(?:/ho" + r"me|/Us" + r"ers|[A-Za-z]:[\\/]+Us" + r"ers)[\\/]+(?!<)[A-Za-z0-9_.-]+")


def redact_secrets(text):
    return _SECRET.sub("<REDACTED>", text or "")


def redact(text):
    return _HOME.sub("~", redact_secrets(text))


def scrub(text):
    return redact(text)


def herdr_code(text):
    m = _HERDR_CODE.search(text or "")
    return (m.group(1) or m.group(2)) if m else None


HOOK_REVIEW = re.compile(
    r"^Hooks need review\n.*?^›? ?1\. Review hooks\n›? ?2\. Trust all and continue"
    r"(?:\n›? ?3\. Continue without trusting \(hooks\s+won't run\))?"
    r"(?:\nenter confirm · esc skip)?\Z"
    r"|^(?:⚠️? ?)?\d+ hooks? needs? review before (?:it|they) can run\.?\n.*?"
    r"^(?:(?:space/enter toggle|t trust|Managed \(always on\)) · esc back|t trust all · enter review · esc close)\Z",
    re.I | re.M | re.S)


def is_hook_review(text):
    lines = (" ".join(line.split()) for line in (text or "").splitlines())
    return HOOK_REVIEW.search("\n".join(line for line in lines if line)) is not None


QUOTA = re.compile(r"(?im)^[ \t]*(?:[⚠■●]️?\s*)?You've (?:reached your Google AI \w+ quota limit|"
                   r"hit your (?:weekly|usage|session) limit)\b")
QUOTA_MENU = re.compile(r"\s*Antigravity CLI\s+quota limit reached\n(?s:.*)\besc close\s*"
                        r"(?:\n[^\n|]+\| Ctx \d+%[^\n]*(?:\n[ \t]*[^\s>›❯─][^\n]*)*\s*)?\Z")
RESET = re.compile(r"(?i)(?:resets|try again at)\s+((?:[a-z]{3} \d{1,2}(?:,| at) )?\d{1,2}(?::\d\d)?\s*[ap]m)"
                   r"(?:\s*\(([^)]+)\))?")


def reset_timestamp(label, zone):
    try:
        now = datetime.now(ZoneInfo(zone) if zone else None)
        value = re.sub(r"\s+([ap]m)$", r"\1", label.lower().replace(" at ", ", "))
        dated = "," in value
        fmt = ("%Y %b %d, " if dated else "") + ("%I:%M%p" if ":" in value else "%I%p")
        for year in (now.year, now.year + 1):
            parsed = datetime.strptime(f"{year} {value}" if dated else value, fmt)
            if not dated:
                parsed = datetime.combine(now.date(), parsed.time())
                if parsed <= now.replace(tzinfo=None):
                    parsed += timedelta(days=1)
            reset = parsed.replace(tzinfo=now.tzinfo)
            if reset > now:
                return int(reset.timestamp())
    except (ValueError, ZoneInfoNotFoundError):
        return None


def quota_menu(text):
    lines = text.split("\n")
    spans = _input_spans(lines)
    match = QUOTA_MENU.match("\n".join(lines[spans[-1][1] + 1:])) if spans else None
    return match and match[0]


def quota_block(text):
    match = QUOTA.search(text or "")
    if not match:
        return None
    tail = text[match.end():]
    menu = quota_menu(tail)
    if not menu and (input_box(tail) is not None
                     or codex_composer_start(tail.rstrip().splitlines()) is not None):
        return None
    reset = RESET.search(menu or "") or RESET.search(tail)
    stamp = reset_timestamp(*reset.groups()) if reset else None
    label = reset[0] if stamp is not None else "未知"
    return {"reason": "quota", "reset_at": stamp, "hint": f"額度用完，恢復時間 {label}"}


def is_model_nudge(text):
    frame = " ".join(text.split())
    return (frame.endswith("enter select · esc back")
            and "Approaching rate limits" in frame
            and "Keep current model" in frame)


def classify_block(text, ws=None, kind=None):
    quota = quota_block(text)
    if quota:
        return quota
    if kind == "codex" and is_model_nudge(text):
        return {"reason": "rate_limit_model_nudge", "hint": "額度偏低，停在換模型選單，請重新交派"}
    if is_hook_review(text):
        import ws_harness
        command = ws_harness.codex_trust_command(ws or "<ws>")
        return {"reason": "codex_hook_review",
                "hint": f"needs-coordinator：請使用者在終端機執行 {command}，選 Trust all and continue 後重跑派工"}
    text = strip_input_box(text)
    lines = (" ".join(line.split()) for line in text.splitlines())
    frame = "\n".join(re.sub(r"^[❯›>] ", "", line) for line in lines if line)
    p = parse_prompt(text, kind)
    for reason, rx, hint in BLOCK_RULES:
        if rx.search(frame) or (reason == "trust_folder" and p and p["type"] == "trust"):
            return {"reason": reason, "hint": hint}
    if p and p["type"] in ("command", "edit", "terminal_input", "conflict"):
        return {"reason": "approval_prompt", "hint": APPROVAL_HINT}
    return {"reason": "unknown",
            "hint": "無法歸類：請讀 screen 欄位或 herdr pane read 判斷被什麼擋住；處理後以相同參數重跑"}


class StartBlocked(Exception):
    def __init__(self, reason, hint, screen_text):
        super().__init__(reason)
        self.reason, self.hint, self.screen = reason, hint, screen_text


SSH = {}


def _ssh_opts():
    o = ["-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes"]
    if SSH.get("key"):
        o += ["-i", SSH["key"]]
    return o


def scp_put(local, name):
    r = bounded_run.run(["scp", "-q", *_ssh_opts(), local, f"{SSH['target']}:{SSH['box']}/{name}"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise RuntimeError(f"scp 上傳失敗：{r.stderr.strip()}")


def scp_get(name, local):
    r = bounded_run.run(["scp", "-q", *_ssh_opts(), f"{SSH['target']}:{SSH['box']}/{name}", local],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    return r.returncode == 0


def ssh_run(cmd, stdin=None, timeout=None):
    if ";" in cmd:
        raise ValueError("遠端 cmd 不接受分號")
    argv = ["ssh", *_ssh_opts(), SSH["target"], cmd]
    if timeout is None:
        return bounded_run.run(argv, input=stdin, capture_output=True, text=True, encoding="utf-8", errors="replace")
    return subprocess.run(argv, input=stdin, timeout=timeout,
                          capture_output=True, text=True, encoding="utf-8", errors="replace")


def check_remote_box(a):
    home = PureWindowsPath(a.remote_home)
    relative = PureWindowsPath(a.remote_box)
    cwd = PureWindowsPath(ntpath.normpath(home / a.cwd))
    box = home / relative
    if (not home.is_absolute() or relative.anchor or cwd not in box.parents
            or any(part.endswith((" ", ".")) or re.search(r'[<>:"|?*%!&^\x00-\x1f]', part)
                   for part in box.parts[1:])):
        sys.exit("--remote-box 必須是遠端 cwd 底下的專用相對路徑")
    def probe_git(path):
        return ssh_run(f'if /I "%CD%"=="{home}" git -C "{path}" rev-parse --is-inside-work-tree', timeout=15)

    path = relative
    probe = probe_git(path)
    while (home / path != cwd and probe.returncode == 128
           and probe.stderr.startswith("fatal: cannot change to ") and probe.stderr.strip().endswith("No such file or directory")):
        path = path.parent
        probe = probe_git(path)
    require_outside_git(probe)
    if path != relative:
        created = ssh_run(f'if /I "%CD%"=="{home}" mkdir "{relative}"', timeout=15)
        if created.returncode:
            sys.exit("無法建立 --remote-box")
        require_outside_git(probe_git(relative))
    a.remote_box = relative.as_posix()


def require_outside_git(probe):
    if probe.returncode != 128 or not re.fullmatch(
            r"fatal: not a git repository(?: \(or any of the parent directories\): \.git)?", probe.stderr.strip()):
        sys.exit("--remote-box 位於 Git 工作樹內或無法確認遠端目錄狀態")


_TYPES = {"object": dict, "array": list, "string": str, "boolean": bool}


def length_mismatch(data, schema):
    fields = schema.get("x-equal-length")
    if not fields or not isinstance(data, dict):
        return False
    left, right = (data.get(key) for key in fields)
    return isinstance(left, list) and isinstance(right, list) and len(left) != len(right)


def validate(v, s, path="$"):
    errs = []
    t = s.get("type")
    if t == "number" or t == "integer":
        if isinstance(v, bool) or not isinstance(v, (int, float)) or (t == "integer" and not isinstance(v, int)):
            return [f"{path}: 應為 {t}"]
    elif t in _TYPES and not isinstance(v, _TYPES[t]):
        return [f"{path}: 應為 {t}"]
    if "enum" in s and v not in s["enum"]:
        errs.append(f"{path}: 值 {v!r} 不在 {s['enum']}")
    if t == "object":
        if length_mismatch(v, s):
            left, right = s["x-equal-length"]
            errs.append(f"{path}: {left} 與 {right} 筆數必須相同")
        if "if" in s and "then" in s and not validate(v, s["if"], path):
            errs += validate(v, s["then"], path)
        for k in s.get("required", []):
            if k not in v:
                errs.append(f"{path}: 缺少欄位 {k}")
        for k, sub in s.get("properties", {}).items():
            if k in v:
                errs += validate(v[k], sub, f"{path}.{k}")
    if t == "array" and len(v) < s.get("minItems", 0):
        errs.append(f"{path}: 至少需要 {s['minItems']} 個項目")
    if t == "array" and "items" in s:
        for i, item in enumerate(v):
            errs += validate(item, s["items"], f"{path}[{i}]")
    return errs


def pick_pane(tab_anchor):
    lay = herdr("pane", "layout", "--pane", tab_anchor)["result"]["layout"]
    best = max(lay["panes"], key=lambda p: p["rect"]["width"] * p["rect"]["height"])
    r = best["rect"]
    return best["pane_id"], ("right" if r["width"] > 2.2 * r["height"] else "down")


MODEL_FLAG = {"claude": "--model", "codex": "-m", "agy": "--model"}
EFFORT_FLAG = {"claude": "--effort", "agy": "--effort"}
EFFORT_LEVELS = {
    "claude": ("low", "medium", "high", "xhigh", "max"),
    "agy": ("low", "medium", "high", "xhigh", "max"),
}


def settings_args(kind, model=None, effort=None):
    args = []
    if model:
        if kind not in MODEL_FLAG:
            raise ValueError(f"不支援的 agent kind：{kind}（可用：claude、codex、agy）")
        args += [MODEL_FLAG[kind], model]
    if effort:
        if kind not in EFFORT_FLAG:
            raise ValueError(f"{kind} 的 effort 旗標未確認，不能指定 effort（移除設定，或改用 claude／agy）")
        if effort not in EFFORT_LEVELS[kind]:
            raise ValueError(f"{kind} 的 effort {effort!r} 不合法；可用：{', '.join(EFFORT_LEVELS[kind])}")
        args += [EFFORT_FLAG[kind], effort]
    return args


ADD_DIR_FLAG = {"claude": "--add-dir", "codex": "--add-dir", "agy": "--add-dir"}


def approval_args(kind, add_dirs=None):
    flag = ADD_DIR_FLAG.get(kind)
    args = []
    if not isinstance(add_dirs, (list, tuple)):
        return args
    for d in add_dirs:
        if flag and d:
            args += [flag, d]
    return args


def inside(path, root):
    root = os.path.realpath(root)
    return os.path.commonpath([os.path.realpath(path), root]) == root


NO_SUGGEST_ARGS = ["--settings", '{"promptSuggestionEnabled":false}']
NO_SUGGEST_ENV = "CLAUDE_CODE_ENABLE_PROMPT_SUGGESTION"
CLEAR_INPUT_KEY = {"claude": "ctrl+u"}


_RULE = re.compile(r"^\s*─{20,}\s*$")
_NAMED_TOP = re.compile(r"^\s*(?=─.{19,})─+ [A-Za-z0-9][A-Za-z0-9._-]{0,63} ─\s*$")
_INPUT = re.compile(r"^\s*[❯>](?!\s*\d+\.)")
_NUMBERED_INPUT = re.compile(r"^\s*[❯>](?=\s*\d+\.)")
_ESCAPE = re.compile(r"(\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)))")
INPUT_MAX_LINES = 40
CLEAR_MAX = 30
CLEAR_PAUSE_S = 0.5
RETRY_POLLS = 10
RETRY_INTERVAL_S = 0.5
PROMPT_RETRIES = 3


def prompt_retries():
    value = os.environ.get("HERDR_PROMPT_RETRIES", str(PROMPT_RETRIES))
    if not re.fullmatch(r"[0-9]+", value):
        raise ValueError(f"HERDR_PROMPT_RETRIES 須為 0 以上的整數，收到 {value!r}")
    return int(value)


def _input_spans(lines, prompt=_INPUT):
    spans, i = [], 0
    while i < len(lines):
        if (_RULE.match(lines[i]) or _NAMED_TOP.match(lines[i])) and i + 1 < len(lines) and prompt.match(lines[i + 1]):
            end = next((k for k in range(i + 2, min(len(lines), i + 2 + INPUT_MAX_LINES))
                        if _RULE.match(lines[k]) or _NAMED_TOP.match(lines[k])), None)
            if end is not None and _RULE.match(lines[end]):
                spans.append((i, end))
                i = end + 1
                continue
        i += 1
    return spans


def codex_composer_start(lines):
    prompt = re.compile(r"^\s*›(?!\s*\d+\.)")
    idle = re.compile(r"\s*›(?:\s+Ask Codex to do anything)?\s*")
    spans = _input_spans(lines, prompt)
    if spans and spans[-1][1] >= len(lines) - 3:
        return spans[-1][0]
    separator = False
    for i in reversed(range(len(lines))):
        if spans and i == spans[-1][1] and idle.fullmatch(lines[spans[-1][0] + 1]):
            return spans[-1][0]
        if idle.fullmatch(lines[i]):
            if i == len(lines) - 1 or not lines[i + 1].strip():
                return i
            return None
        if not lines[i].strip():
            separator = True
        elif separator or not lines[i].startswith("  "):
            break
    if not lines or not re.search(r"\? for shortcuts(?:\s+\d+% context left)?$", lines[-1]):
        return None
    for i in range(len(lines) - 3, max(-1, len(lines) - INPUT_MAX_LINES), -1):
        if prompt.match(lines[i]) and not idle.fullmatch(lines[i]) and not lines[i + 1].strip():
            if " · " in lines[i + 2] or not any(line.strip() for line in lines[i + 2:-1]):
                return i
    return None


def agy_composer(text):
    lines = text.rstrip().splitlines()
    spans = _input_spans(lines, re.compile(r"^>(?!\s*\d+\.)"))
    if not spans:
        return False
    top, end = spans[-1]
    return end == top + 2 and end >= len(lines) - 3 and bool(_RULE.match(lines[top]))


def working_screen(text):
    lines = text.rstrip().splitlines()
    start = codex_composer_start(lines)
    if start is not None:
        lines = [line for line in lines[:start] if line.strip()]
        if lines and lines[-1].strip().startswith("└ Tip:"):
            lines.pop()
    else:
        spans = _input_spans(lines)
        if spans and spans[-1][1] >= len(lines) - 3:
            lines = lines[:spans[-1][0]]
    last = next((line.strip() for line in reversed(lines) if line.strip()), "")
    return re.fullmatch(r"• Working \([^)]*esc to interrupt\)|[✽✻✶✢✳✺*] \w+… \([^)]*\)", last)


def input_box(text):
    lines = (text or "").split("\n")
    spans = _input_spans(lines)
    if not spans:
        return None
    top, end = spans[-1]
    body = lines[top + 1:end]
    body[0] = _INPUT.sub("", body[0], count=1)
    return [x.strip() for x in body if x.strip()]


def visible_args(kind):
    return ["--source", "visible", *(["--format", "ansi"] if kind == "claude" else [])]


def _dim_after(escape, dim):
    if not (escape.startswith("\x1b[") and escape.endswith("m")):
        return dim
    codes = iter(escape[2:-1].split(";"))
    for code in codes:
        if code in ("38", "48", "58"):
            mode = next(codes, "")
            for _ in range({"2": 3, "5": 1}.get(mode, 0)):
                next(codes, None)
        elif code == "2":
            dim = True
        elif code.strip("0") == "" or code == "22":
            dim = False
    return dim


def without_suggestion(styled):
    text, dims, dim = "", [], False
    for k, part in enumerate(_ESCAPE.split(styled.replace("\r\n", "\n"))):
        if k % 2:
            dim = _dim_after(part, dim)
        else:
            text += part
            dims += [dim] * len(part)
    lines, marks, start = text.split("\n"), [], 0
    for line in lines:
        marks.append(dims[start:start + len(line)])
        start += len(line) + 1
    for prompt in (_INPUT, _NUMBERED_INPUT):
        for top, end in _input_spans(lines, prompt):
            keep = prompt.match(lines[top + 1]).end()
            body = ["".join(c for i, c in enumerate(lines[k]) if (k == top + 1 and i < keep) or not marks[k][i])
                    for k in range(top + 1, end)]
            if not "".join(body)[keep:].strip():
                lines[top + 1:end] = body
    return "\n".join(lines)


def matches_draft(scr, message):
    for line in input_box(scr) or []:
        if not message.startswith(line):
            return False
        message = message[len(line):].lstrip()
    return not message


def matches_codex_draft(scr, message):
    lines = ["" if _RULE.match(line) else line.rstrip() for line in (scr or "").rstrip().splitlines()]
    start = next((i for i in reversed(range(len(lines))) if re.match(r"›(?!\s*\d+\.)", lines[i])), None)
    if start is None:
        return False
    end = next((i for i in range(start + 1, len(lines)) if not lines[i].startswith("  ")), len(lines))
    footer = "\n".join(lines[end:]).strip("\n")
    if footer and (lines[end].strip() or " · " not in footer
                   or not all(line.startswith("  ") for line in footer.split("\n"))):
        return False
    draft = lines[start][1:] + "".join(lines[start + 1:end])
    return "".join(draft.split()) == "".join(message.split())


def reported_status(reply):
    if isinstance(reply, (list, tuple)):
        try:
            reply = json.loads(reply[1]) if reply[0] == 0 else {}
        except ValueError:
            reply = {}
    return ((reply.get("result") or {}).get("agent") or {}).get("agent_status")


def prompt_accepted(result):
    if isinstance(result, (list, tuple)):
        return result[0] == 0
    return not (isinstance(result, dict) and result.get("error"))


def confirm_start(call, read, target, text, send_enter, kind, sleep, include_screen):
    sent, polls = False, 0
    while True:
        reply = call(["agent", "get", target])
        status = reported_status(reply)
        scr = without_suggestion(read() or "")
        if status == "blocked" or parse_prompt(strip_input_box(scr), kind):
            waiting = classify_block(scr, kind=kind)["reason"]
            break
        if status == "working":
            return {"result": reply}
        pending = status in ("idle", "done") and matches_draft(scr, text)
        if pending and not sent:
            send_enter()
            sent, polls = True, 0
        elif polls >= RETRY_POLLS * (1 if pending else PROMPT_RETRIES):
            waiting = "agent_prompt_stalled"
            break
        sleep(RETRY_INTERVAL_S)
        polls += 1
    return {"waiting": waiting, "screen": scr} if include_screen else {"waiting": waiting}


def prompt_agent(call, read, target, text, *opts, kind="claude", sleep=None, on_stall=None,
                 include_screen=False, partial_draft=None, resending=False):
    def send_key(value):
        call(["agent", "send-keys", target, value])

    key = CLEAR_INPUT_KEY.get(kind)
    if key or kind in ("agy", "codex"):
        sleep = sleep or time.sleep
        n = 0
        previous = None
        while True:
            scr = without_suggestion(read() or "")
            if kind == "agy" and parse_prompt(scr, kind):
                return {"waiting": "approval_prompt", "screen": scr} if include_screen else {"waiting": "approval_prompt"}
            reason = classify_block(scr, kind=kind)["reason"]
            if reason != "unknown":
                waiting = "approval_prompt" if reason == "outside_cwd" else reason
                return {"waiting": waiting, "screen": scr} if include_screen else {"waiting": waiting}
            if kind == "codex":
                lines = scr.rstrip().splitlines()
                if codex_composer_start(lines) is not None:
                    break
            if partial_draft and not n and partial_draft(scr):
                resending = True
            if kind == "agy":
                if resending:
                    key = "ctrl+u"
                elif agy_composer(scr):
                    break
            box = input_box(scr) if key else None
            if resending and (box is None or (not n and not box) or (box and not partial_draft(scr))):
                return {"waiting": "input_not_cleared"}
            if box is None:
                if previous == scr:
                    return {"waiting": reason, "screen": scr} if include_screen else {"waiting": reason}
                previous = scr
                sleep(RETRY_INTERVAL_S)
                continue
            if not box:
                break
            previous = None
            if n >= CLEAR_MAX:
                return {"waiting": "input_not_cleared"}
            send_key(key)
            n += 1
            sleep(CLEAR_PAUSE_S)
    result = call(["agent", "prompt", target, text, *opts])
    stalled = "agent_prompt_stalled" in json.dumps(result)
    if not stalled and not on_stall and "--wait" not in opts and prompt_accepted(result):
        (sleep or time.sleep)(RETRY_INTERVAL_S)
        stalled = matches_draft(without_suggestion(read() or ""), text)
    if stalled:
        if not on_stall:
            return confirm_start(call, read, target, text, lambda: send_key("enter"), kind, sleep or time.sleep,
                                 include_screen)
        if on_stall(lambda: send_key("enter")):
            return prompt_agent(call, read, target, text, *opts, kind=kind, sleep=sleep,
                                on_stall=on_stall, include_screen=include_screen,
                                partial_draft=partial_draft, resending=True)
    return {"result": result}


def read_text(r):
    return (r.get("raw") or (r.get("result") or {}).get("text", "")) if isinstance(r, dict) else ""


def strip_input_box(text):
    if not text:
        return text or ""
    lines = text.split("\n")
    drop = set()
    for top, end in _input_spans(lines):
        drop.update(range(top + 1, end))
    return "\n".join(x for k, x in enumerate(lines) if k not in drop)


TURN_START_FAILED = "■ Failed to start turn:"


def turn_start_error(text):
    for para in re.split(r"\n\s*\n", strip_input_box(text)):
        flat = re.sub(r"(\w)- (\w)", r"\1-\2", " ".join(para.split()))
        if flat.startswith(TURN_START_FAILED):
            return flat[len(TURN_START_FAILED):].strip()
    return None


PROMPT_UNTIL = ("--until", "working", "--until", "idle", "--until", "done", "--until", "blocked")
WORKER_DISALLOWED = ("SendMessage",)
CLAUDE_WORKER_TOOLS = {
    "builder": ("Bash", "Read", "Write", "Edit"),
    "test_writer": ("Bash", "Read", "Write", "Edit"),
    "tester": ("Bash", "Read", "Write", "Edit"),
    "reviewer": ("Bash", "Read", "Write", "Edit"),
    "reviewer-final": ("Bash", "Read", "Write", "Edit"),
}


EDIT_TOOLS_MATCHER = "Write|Edit|MultiEdit|NotebookEdit"


CODEX_NO_UPDATE = "check_for_update_on_startup=false"
CODEX_MARKERS = 'project_root_markers=[".herdr-tracks"]'
WS_SETTINGS = os.path.join(".claude", "settings.json")


def ws_hooks(ws):
    path = os.path.join(ws, WS_SETTINGS)
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError) as e:
        raise ValueError(f"讀不到 <ws> 層 harness 的 hook 設定 {path}（{type(e).__name__}）；不啟動，以免 worker 沒有 hook。"
                         "請使用者重跑 init 安裝 ws-harness（#620）") from None
    hooks = d.get("hooks") if isinstance(d, dict) else None
    if hooks is None:
        return {}
    if not isinstance(hooks, dict) or not all(isinstance(v, list) for v in hooks.values()):
        raise ValueError(f"{path} 的 hooks 格式不合法；不啟動（#620）")
    return hooks


def worker_status_line():
    try:
        directory = os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude"
        settings = json.loads((Path(directory) / "settings.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"警告：無法讀取 Claude 個人設定（{type(exc).__name__}），略過狀態列調整", file=sys.stderr)
        return None
    line = settings.get("statusLine") if isinstance(settings, dict) else None
    if isinstance(line, dict) and "refreshInterval" in line:
        return dict(line, refreshInterval=86400)
    return None


def guard_settings(edit_guard=None, shell_guard=None, base_hooks=None, status_line=None):
    st = json.loads(NO_SUGGEST_ARGS[1])
    if status_line is not None:
        st["statusLine"] = status_line
    hooks = {k: list(v) for k, v in (base_hooks or {}).items()}
    entries = [{"matcher": m, "hooks": [{"type": "command", "command": c}]}
               for m, c in ((EDIT_TOOLS_MATCHER, edit_guard), ("Bash", shell_guard)) if c]
    if entries:
        hooks["PreToolUse"] = hooks.get("PreToolUse", []) + entries
    if hooks:
        st["hooks"] = hooks
    return json.dumps(st, ensure_ascii=False, separators=(",", ":"))


def claude_settings(edit_guard=None, shell_guard=None, ws=None, worker=False):
    hooks = ws_hooks(ws) if ws else None
    line = worker_status_line() if worker else None
    args = ["--add-dir", ws] if ws else []
    return [*args, "--settings", guard_settings(edit_guard, shell_guard, hooks, line)]


def remote_claude_settings(edit_guard=None, shell_guard=None, settings_file=None):
    if not (edit_guard or shell_guard):
        return []
    if not settings_file:
        raise ValueError("遠端 claude 的 hook 只能經上傳的設定檔帶入（--settings <檔>）；沒有設定檔就不啟動（#433）")
    return ["--settings", settings_file]


HOOK_PROBES = (({"tool_name": "Write", "tool_input": {}, "cwd": "."}, 2, "應擋下的假事件（Write 沒有路徑）"),
               ({"tool_name": "Read", "tool_input": {}, "cwd": "."}, 0, "應放行的假事件（Read）"))
HOOK_PROBE_TIMEOUT_S = 60


def remote_hook_selfcheck(edit_guard, shell_guard):
    for cmd in dict.fromkeys(c for c in (edit_guard, shell_guard) if c):
        for event, want, what in HOOK_PROBES:
            try:
                r = ssh_run(cmd, stdin=json.dumps(event), timeout=HOOK_PROBE_TIMEOUT_S)
            except ValueError as exc:
                raise RuntimeError(f"遠端 hook 自我檢查失敗，{exc}，不啟動（#437）") from exc
            except subprocess.TimeoutExpired:
                raise RuntimeError(f"遠端 hook 自我檢查逾時（{HOOK_PROBE_TIMEOUT_S} 秒）：{what}沒有回應；"
                                   f"無法確認 hook 會擋下工具呼叫，不啟動（#437）") from None
            if r.returncode != want:
                err = redact((r.stderr or "").strip())[-300:]
                raise RuntimeError(f"遠端 hook 自我檢查失敗：{what}回傳 {r.returncode}，預期 {want}。"
                                   f"{_hook_hint(r.returncode, want)}；claude 會把無法執行的 hook 當成非阻擋錯誤照樣執行工具，"
                                   f"不啟動（#437）。hook 指令：{redact(cmd)}；stderr：{err or '（無）'}")


def _hook_hint(rc, want):
    if want == 2 and rc == 0:
        return "hook 沒有擋下應被擋的事件（fail-open）"
    if want == 0 and rc == 2:
        return "hook 連正常事件都擋下，通常是 hook 檔路徑錯誤（python 找不到檔案也回 2）"
    if rc == 255:
        return "ssh 連線失敗"
    return "hook 指令無法執行（遠端沒有 python3、路徑或引號錯誤）"


def upload_guard_settings(a, edit_guard, shell_guard):
    box = getattr(a, "box", None)
    if not box:
        raise RuntimeError("遠端 claude 的 hook 設定檔要先寫到 --box 再上傳；沒有 --box 不啟動（#433）")
    name = f"{a.name}.settings.json"
    local = os.path.join(box, name)
    with open(local, "w", encoding="utf-8") as f:
        f.write(guard_settings(edit_guard, shell_guard))
    rb = a.remote_box.replace("/", "\\")
    ssh_run(f'if not exist "{rb}" mkdir "{rb}"')
    scp_put(local, name)
    return f"{a.remote_home}/{a.remote_box}/{name}"


def codex_role(name):
    if re.search(r"-test-writer(?:-r\d+)?$", name or ""):
        return "test_writer"
    slot = team_layout.role_of_agent(name)
    if slot and slot.startswith("reviewer-"):
        return "reviewer"
    return slot if slot in ("builder", "tester") else None


POLICY_FILES = ("hooks/policy_guard.py", "policy.default.toml", "shared/command_approval.py",
                "shared/path_rules.py", "shared/policy.py", "shared/uncovered.py",
                "use/approvals.py", "use/herdr_drive.py", "use/report.py",
                "shared/target.py", "shared/tool_paths.py", "shared/herdr_space.py")


def policy_network(ws, role, config=None):
    config = config or os.environ.get("HERDR_TRACKS_CONFIG")
    if not ws or not role or not config:
        return False
    try:
        with open(config, "rb") as f:
            modes = tomllib.load(f).get("codex", {}).get("approval", {})
        if modes.get(role) != "policy":
            return False
        app = Path(ws).resolve() / tool_paths.APP_REL
        source = tool_paths.source_root()
        if not source or app == Path(source).resolve():
            return False
        for rel in POLICY_FILES:
            installed = app / rel
            if (not installed.is_file() or installed.resolve() != installed
                    or installed.read_bytes() != (Path(source) / rel).read_bytes()):
                return False
        target = app / "hooks/policy_guard.py"
        groups = json.loads((Path(ws) / ".codex/hooks.json").read_text(encoding="utf-8"))["hooks"]["PreToolUse"]
        for group in groups:
            if group.get("matcher") != "Bash" or group.get("disabled"):
                continue
            for hook in group["hooks"]:
                if (hook.get("type") == "command" and not hook.get("async") and not hook.get("disabled")
                        and hook.get("command") == shlex.join(["python3", "-I", str(target)])):
                    return True
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError):
        return False
    return False


def start_args(kind, name, model=None, effort=None, add_dirs=None, worker=False, edit_guard=None, shell_guard=None,
               settings_file=None, ws=None, config=None, cwd=None):
    ws = None if MACHINE else ws
    if kind == "claude":
        deny = ["--disallowedTools", ",".join(WORKER_DISALLOWED)] if worker else []
        hooks = (remote_claude_settings(edit_guard, shell_guard, settings_file) if MACHINE
                 else claude_settings(edit_guard, shell_guard, ws, worker))
        if ws and add_dirs:
            add_dirs = [d for d in add_dirs if d and not inside(d, ws)]
        base = ["--permission-mode", "auto", *deny, "-n", name, *hooks]
        if worker:
            slot = team_layout.role_of_agent(name)
            role = "reviewer" if slot in ("reviewer-spec", "reviewer-standards") else slot
            if re.fullmatch(r"(?:[a-z0-9]{1,5}-i\d+|i\d+-[a-z0-9]+)-test-writer(?:-r\d+)?", name or ""):
                role = "test_writer"
            if role in CLAUDE_WORKER_TOOLS:
                base.extend(["--tools", ",".join(CLAUDE_WORKER_TOOLS[role]),
                             "--strict-mcp-config", "--disable-slash-commands"])
            elif slot is None:
                print(f"警告：無法辨識 claude 下游角色 {name!r}，保留原工具設定", file=sys.stderr)
    elif kind == "codex":
        base = ["-s", "workspace-write", "-a", "on-request", "--no-daemon",
                *(["-c", CODEX_MARKERS] if ws else []), "-c", CODEX_NO_UPDATE,
                "-c", "notice.hide_rate_limit_model_nudge=true"]
        if worker and policy_network(ws, codex_role(name), config):
            base += ["-c", "sandbox_workspace_write.network_access=true"]
            if add_dirs and codex_role(name) in ("builder", "test_writer"):
                add_dirs = writer_roots(ws, cwd, add_dirs)
    elif kind == "agy":
        base = ["--add-dir", ws] if ws else []
    else:
        raise ValueError(f"不支援的 agent kind：{kind}（可用：claude、codex、agy）")
    return base + settings_args(kind, model, effort) + approval_args(kind, add_dirs)


def submit_message(task_ref, schema_ref, result_ref, extra="", generated=False):
    comment_ref = re.sub(r"\.result\.json$", ".comment.md", result_ref)
    name = os.path.basename(task_ref).removesuffix(".task.md")
    if re.fullmatch(r"(?:[a-z0-9]{1,5}-)?i\d+-(?:[a-z0-9]+-)?builder(?:-r\d+)?", name):
        publish = ("已授權 builder，請務必依任務指定的 push_branch.py 指令將自己的功能分支推送到 origin，"
                   "並依任務指定的 open_pr.py 指令向整合分支開一個 PR。")
    else:
        publish = "不得推送分支。"
    comment = (f"交接留言與 review 由程式依結果檔欄位產生，不要寫 {comment_ref}，由 lead 排入佇列送出。" if generated
               else f"交接留言與 review 只寫入 {comment_ref}，由 lead 排入佇列送出。")
    return (f"請完整閱讀並執行 {task_ref}。完成後把結果以 JSON 寫到 {result_ref}（直接寫入；這是唯一合法的路徑與寫法："
            f"用 CLI 內建的編輯功能，codex 為 apply_patch、claude 為 Write；不得先寫到 worktree 或其他位置再複製），"
            f"必須符合 JSON Schema {schema_ref}。"
            f"{comment}請勿自行發布留言與 review。"
            f"{publish}"
            f"指令避免過長的單一字詞（核准提示換行時會被硬切而無法判讀；gh api 改用 -f／-F 帶欄位或環境變數，#547）。"
            f"{extra}最後只回覆 DONE。")


def write_json_atomic(path, value):
    path = Path(path)
    tmp = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False)
    try:
        with tmp:
            json.dump(value, tmp, ensure_ascii=False)
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def load_state(path):
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(state, dict):
            raise ValueError("狀態必須是 JSON 物件")
        return state
    except FileNotFoundError:
        return {}
    except ValueError as exc:
        backup = path.rename(path.with_name(f"{path.name}.corrupt-{secrets.token_hex(8)}"))
        print(f"警告：狀態檔損毀（{exc}），原檔保留於 {backup.name}", file=sys.stderr)
        return {}


def restore_state(path, prior):
    if prior is None:
        if os.path.exists(path):
            os.remove(path)
        return
    write_json_atomic(path, prior)


def issue_from_tab(label):
    m = re.fullmatch(r"i(\d+)", label) if isinstance(label, str) else None
    return int(m.group(1)) if m else None


EDIT_GUARD_ENV = "HERDR_TRACKS_EDIT_GUARD"


def pane_init_cmd(gh_user, cwd, remote=False, git_identity=None, issue=None, marker=None, edit_guard=None,
                  policy_env=None):
    if marker is not None and not re.fullmatch(r"[A-Za-z0-9_]+", marker):
        raise ValueError(f"marker 只能是英數與底線：{marker!r}")
    if issue is not None and not (isinstance(issue, (int, str)) and re.fullmatch(r"\d+", str(issue))):
        raise ValueError(f"issue 必須是數字：{issue!r}")
    ident = ""
    if git_identity:
        n, e = git_identity
        keys = ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL")
        vals = (n, e, n, e)
        if remote:
            ident = "".join(f'$env:{k}="{v}"; ' for k, v in zip(keys, vals))
        else:
            ident = " " + " ".join(f"{k}={shlex.quote(v)}" for k, v in zip(keys, vals))
    if remote:
        iss = f"$env:HERDR_TRACKS_ISSUE={int(issue)}; " if issue is not None else ""
        for key in ("AGENT_NAME", "WS"):
            value = (policy_env or {}).get(key)
            if value:
                iss += f"$env:HERDR_TRACKS_{key}='" + value.replace("'", "''") + "'; "
        return (f"$env:GH_TOKEN=(gh auth token --user {gh_user}); $env:GH_PROMPT_DISABLED=1; "
                f'$env:HERDR_TRACKS_AGENT=1; $env:{NO_SUGGEST_ENV}="false"; {iss}{ident}cd {cwd}{_mark(marker, True)}')
    iss = f" HERDR_TRACKS_ISSUE={int(issue)}" if issue is not None else ""
    guard = f" {EDIT_GUARD_ENV}={shlex.quote(edit_guard or '')}"
    for key, value in (policy_env or {}).items():
        guard += f" HERDR_TRACKS_{key}={shlex.quote(value or '')}"
    return f"{QUIET_PROMPT}; export GH_TOKEN=$(gh auth token --user {gh_user}) GH_PROMPT_DISABLED=1 HERDR_TRACKS_AGENT=1 {NO_SUGGEST_ENV}=false{iss}{ident}{guard}; cd {cwd}{_mark(marker, False)}"


QUIET_PROMPT = (" [ -n \"$FISH_VERSION\" ] && eval 'begin; "
                "for handler in (functions --handlers-type generic | "
                "string replace -rf \"^fish_(?:pre|post)exec +\" \"\"); "
                "functions --erase -- \"$handler\"; end; "
                "set -g fish_history \"\"; "
                "set -l children /proc/$fish_pid/task/$fish_pid/children; "
                "if test -r $children; for attempt in (seq 100); "
                "read -lz pending < $children; or break; command sleep 0.02; end; end; "
                "command true; end; "
                "function fish_prompt; printf \"%s\" \"> \"; end; "
                "function fish_right_prompt; end'")


def shell_ready_cmd(marker, remote=False):
    return marker_cmd(marker, remote) if remote else f"{QUIET_PROMPT}; {marker_cmd(marker)}"


def _mark(marker, remote):
    if not marker:
        return ""
    head, tail = marker[:len(marker) // 2], marker[len(marker) // 2:]
    return f"; echo ('{head}'+'{tail}')" if remote else f"; printf '%s%s\\n' {head} {tail}"


HANDOFF_REJECTED = "交接留言仍不合格："
READY_PREFIX = "HTRDY_"
SHELL_PROMPT_TIMEOUT_MS = 30000
SHELL_READY_TIMEOUT_MS = 90000
IDLE_TRIES = 5
NEW_IDLE_TRIES = 30
IDLE_WAIT_S = 1


class ShellNotReady(RuntimeError):
    pass


class PaneBusy(ShellNotReady):
    pass


def ready_marker():
    return READY_PREFIX + secrets.token_hex(6)


def marker_cmd(marker, remote=False):
    return _mark(marker, remote)[2:]


def _busy_names(info):
    fg = _foreground(info)
    return [] if idle_shell(info) else [_hide_secrets(p.get("name") or p.get("pid") or "未知程序") for p in fg]


def _require_idle(call, pane, new, box):
    for attempt in range(NEW_IDLE_TRIES if new else IDLE_TRIES):
        if attempt:
            time.sleep(IDLE_WAIT_S)
        info = process_info(call, pane)
        if idle_shell(info):
            return
    names = _busy_names(info)
    cause = f"前景有其他程序在執行：{', '.join(names)}" if names else "無法確認前景程序"
    saved = _save_timeout_scene(call, pane, info, box) if new else ""
    if new:
        call("pane", "close", pane)
    raise PaneBusy(f"pane {pane} 未送出初始化指令{saved}（{cause}），未啟動 agent，"
                   f"{'已關閉這次新建的 pane' if new else '保留該 pane'}")


def _hide_secrets(value):
    text = _AUTH_LINE.sub(r"\1<REDACTED>", redact(str(value)))
    return _SECRET_VALUE.sub(r"\1\2<REDACTED>", _BEARER.sub(r"\1<REDACTED>", text))


def _save_timeout_scene(call, pane, info, box):
    if not box:
        return ""
    text = read_text(call("pane", "read", pane, "--source", "recent-unwrapped", "--lines", "80"))
    if _blank(text):
        text = read_text(call("pane", "read", pane, "--source", "visible"))
    scene = {"pane": pane, "screen": _hide_secrets(text),
             "foreground": [{"name": _hide_secrets(p.get("name")), "pid": p.get("pid")} for p in _foreground(info)]}
    name = f"shell-timeout-{re.sub(r'[^A-Za-z0-9]+', '-', str(pane))}-{secrets.token_hex(4)}.json"
    try:
        write_json_atomic(os.path.join(box, name), scene)
    except OSError as e:
        return f"，現場保存失敗（{type(e).__name__}）"
    return f"，現場保存於 {os.path.basename(os.path.abspath(box))}/{name}"


def wait_shell_ready(call, pane, init_cmd, close=True, box=None):
    call("pane", "wait-output", pane, "--regex", r"\S", "--source", "visible", "--timeout", str(SHELL_PROMPT_TIMEOUT_MS))
    _require_idle(call, pane, close, box)
    _run_until_marker(call, pane, init_cmd, close, box)


def settle_shell(call, pane, remote=False, close=True, box=None):
    _run_until_marker(call, pane, lambda m: marker_cmd(m, remote), close, box)


def _run_until_marker(call, pane, line, close, box=None):
    marker = ready_marker()
    sent = call("pane", "run", pane, line(marker))
    if isinstance(sent, dict) and "error" in sent:
        raise RuntimeError(f"herdr pane run 失敗：{sent['error']}")
    got = call("pane", "wait-output", pane, "--match", marker, "--source", "visible",
               "--timeout", str(SHELL_READY_TIMEOUT_MS))
    if isinstance(got, dict) and "error" in got:
        info = process_info(call, pane)
        names = _busy_names(info)
        saved = _save_timeout_scene(call, pane, info, box)
        if close:
            call("pane", "close", pane)
        cause = f"前景有其他程序：{', '.join(names)}" if names else "機器負載過高或 shell 啟動失敗"
        raise (PaneBusy if names else ShellNotReady)(
            f"shell 未就緒：pane {pane} 在 {SHELL_READY_TIMEOUT_MS // 1000} 秒內沒有執行初始化指令{saved}"
            f"（{cause}），未啟動 agent{'，已關閉該 pane' if close else ''}")


def _opt(a, key):
    v = getattr(a, key, None)
    return v if isinstance(v, str) else None


def _identity(a):
    n, e = _opt(a, "git_name"), _opt(a, "git_email")
    return (n, e) if n and e else None


START_ATTEMPTS = 4
START_RETRY_S = 5
RETRYABLE_CODES = ("server_unavailable",)
PANE_BUSY_CODE = "agent_pane_busy"
_RETRYABLE_TEXT = re.compile(r"failed to connect|not running or cannot be reached|connection refused", re.I)
_PANE_BUSY_TEXT = re.compile(r"is not an available shell", re.I)


def _pane_busy(text):
    code = herdr_code(text)
    return code == PANE_BUSY_CODE or (not code and bool(_PANE_BUSY_TEXT.search(text)))


def start_retryable(text, new_pane=False):
    if "not_ready" in text or "blocked during startup" in text:
        return False
    if _pane_busy(text):
        return new_pane
    code = herdr_code(text)
    return code in RETRYABLE_CODES if code else bool(_RETRYABLE_TEXT.search(text))


def _foreground(info):
    result = info.get("result") if isinstance(info, dict) else None
    pi = result.get("process_info") if isinstance(result, dict) else None
    if not isinstance(pi, dict):
        return []
    fg = pi.get("foreground_processes")
    if not isinstance(fg, list) or not all(isinstance(p, dict) for p in fg):
        return []
    return fg


def idle_shell(info):
    fg = _foreground(info)
    if not fg:
        return False
    shell_pid = info["result"]["process_info"].get("shell_pid")
    if not isinstance(shell_pid, int):
        return False
    shell = [p for p in fg if p.get("pid") == shell_pid]
    return bool(shell) and all(p.get("name") == shell[0].get("name") for p in fg)


def process_info(call, pane):
    return call("pane", "process-info", "--pane", pane)


def start_with_retry(start, new_pane=False, exists=None, sleep=None, settle=None, inspect_pane=None):
    for attempt in range(1, START_ATTEMPTS + 1):
        try:
            return start()
        except RuntimeError as e:
            busy = _pane_busy(str(e))
            if attempt == START_ATTEMPTS:
                if busy and inspect_pane is not None:
                    names = [p["name"] for p in _foreground(inspect_pane()) if p.get("name")]
                    if names:
                        raise RuntimeError(f"{e}（前景程序：{', '.join(names)}）") from e
                raise
            owned = new_pane or (busy and inspect_pane is not None and idle_shell(inspect_pane()))
            if not start_retryable(str(e), owned):
                raise
            if settle is not None and busy:
                settle()
        (sleep or time.sleep)(START_RETRY_S)
        if exists is not None and exists():
            return None


SUPERSEDE_TRIES = 10
SUPERSEDE_WAIT_S = 1


def reject_superseded_prompt(name, role=None, audit_file=None, sleep=None, kind=None):
    import approvals
    p = approvals.reject_superseded(lambda *x: herdr(*x, check=False), name, role, audit_file, kind=kind)
    if p is None:
        return None
    for _ in range(SUPERSEDE_TRIES):
        (sleep or time.sleep)(SUPERSEDE_WAIT_S)
        if agent_status(name) != "blocked":
            break
    return p


def writer_roots(ws, cwd, dirs):
    import target
    common = Path(target.path(ws)).absolute() / ".git"
    roots = [d for d in dirs if Path(d).resolve() != common.resolve()]
    if len(roots) == len(dirs) or not cwd or common.resolve() != common:
        return roots
    wt = Path(cwd).resolve()
    marker = wt / ".git"
    try:
        if marker.is_symlink() or not wt.is_relative_to(Path(ws).resolve() / "worktree"):
            return roots
        prefix, _, path = marker.read_text().strip().partition(": ")
        own = (wt / path).resolve(strict=True)
        if prefix != "gitdir" or own.parent != common / "worktrees":
            return roots
        if Path((own / "gitdir").read_text().strip()).resolve() != marker:
            return roots
        shared = [common / rel for rel in ("objects", "refs/heads", "logs/refs/heads")]
        if any(root.resolve() != root for root in shared):
            return roots
    except (OSError, ValueError, RuntimeError):
        return roots
    return roots + [str(root) for root in (own, *shared)]


def worker_args(a, settings_file=None):
    dirs = getattr(a, "add_dirs", None)
    return start_args(a.kind, a.name, _opt(a, "model"), _opt(a, "effort"),
                      dirs, worker=True, edit_guard=_opt(a, "edit_guard"),
                      shell_guard=_opt(a, "shell_guard"), settings_file=settings_file, ws=_opt(a, "ws"),
                      config=_opt(a, "config"), cwd=_opt(a, "cwd"))


def _read_proc_fields(path):
    data = path.read_bytes()
    for _ in range(2):
        if data:
            break
        time.sleep(0.01)
        data = path.read_bytes()
    return os.fsdecode(data).rstrip("\0").split("\0")


def dispatched_worker(a, pane):
    info = process_info(lambda *x: herdr(*x, check=False), pane)
    expected = worker_args(a)
    identity = _identity(a)
    required = {"HERDR_TRACKS_AGENT": "1"}
    if a.kind == "codex" and _opt(a, "worktree"):
        required["HERDR_TRACKS_WORKTREE"] = a.worktree
    if "sandbox_workspace_write.network_access=true" in expected:
        required["HERDR_TRACKS_ROLE"] = codex_role(a.name)
        required["HERDR_TRACKS_REPO"] = _opt(a, "repo") or ""
    if identity:
        for role in ("AUTHOR", "COMMITTER"):
            required[f"GIT_{role}_NAME"], required[f"GIT_{role}_EMAIL"] = identity
    try:
        processes = info["result"]["process_info"]["foreground_processes"]
        for process in processes:
            pid = process["pid"]
            if type(pid) is not int or pid <= 0:
                continue
            root = Path("/proc") / str(pid)
            argv = _read_proc_fields(root / "cmdline")
            if process.get("name") != a.kind and os.path.basename(argv[0]) != a.kind:
                continue
            if expected and argv[-len(expected):] != expected:
                continue
            env = dict(item.split("=", 1) for item in
                       _read_proc_fields(root / "environ") if "=" in item)
            if env.get("GH_TOKEN") and required.items() <= env.items():
                return True
    except (OSError, KeyError, TypeError):
        return False
    return False


def ensure_agent(a):
    existing = agent_status(a.name) is not None
    existing_task = existing and _opt(a, "task_file")
    restart = False
    if existing_task and a.kind == "codex":
        current = screen(a.name)
        restart = is_model_nudge(current) and not quota_block(current)
    if existing_task and (not MACHINE or restart):
        pane = herdr("agent", "get", a.name)["result"]["agent"]["pane_id"]
        if restart or not dispatched_worker(a, pane):
            if a.use_pane == pane:
                a.use_pane = herdr("pane", "split", "--pane", pane, "--direction", "down",
                                   "--cwd", a.cwd, "--no-focus")["result"]["pane"]["pane_id"]
            herdr("pane", "close", pane)
            existing = False
    if existing:
        if a.tab and not a.use_pane and getattr(a, "box", None):
            try:
                team_layout.rebalance(a.tab, a.box, workspace=a.workspace, machine=MACHINE)
            except team_layout.TeamLayoutError as e:
                print(f"警告：{a.tab} 版面重新平衡失敗：{e}", file=sys.stderr)
        return False
    if not a.gh_user:
        raise RuntimeError("需要 --gh-user 或環境變數 HERDR_GH_USER 指定 agent 使用的 gh 帳號")
    guards = (_opt(a, "edit_guard"), _opt(a, "shell_guard"))
    if MACHINE and a.kind == "claude" and any(guards):
        remote_hook_selfcheck(*guards)
    settings_file = upload_guard_settings(a, *guards) if MACHINE and a.kind == "claude" and any(guards) else None
    new_pane = not a.use_pane
    if a.use_pane:
        pane = a.use_pane
    elif a.tab:
        role = _opt(a, "role") or team_layout.role_of_agent(a.name)
        if not role:
            raise RuntimeError(f"無法由 agent 名稱 {a.name!r} 判斷版面角色；請用 --role 指定（{', '.join(team_layout.ROLES)}）")
        got = team_layout.ensure_slot(a.tab, role, getattr(a, "box", None) or default_box(None),
                                      instance=getattr(a, "instance", None) or 1, workspace=a.workspace,
                                      machine=MACHINE, cwd=a.cwd, research=bool(getattr(a, "research", False)), agent_name=a.name)
        pane, new_pane = got["pane_id"], bool(got.get("created"))
    else:
        target, direction = pick_pane(a.split_in)
        pane = herdr("pane", "split", "--pane", target, "--direction", direction,
                     "--cwd", a.cwd, "--no-focus")["result"]["pane"]["pane_id"]
    policy_env = {}
    if a.kind == "codex" and not MACHINE:
        role = codex_role(a.name)
        policy_env = {"ROLE": role, "WS": _opt(a, "ws"), "BOX": _opt(a, "box"),
                      "REPO": _opt(a, "repo"),
                      "WORKTREE": _opt(a, "worktree") or (a.cwd if role in ("builder", "test_writer") else None),
                      "POLICY": _opt(a, "policy")}
    policy_env.update(AGENT_NAME=a.name, WS=_opt(a, "ws"))
    if not MACHINE and _opt(a, "config"):
        policy_env["CONFIG"] = os.path.abspath(a.config)
    wait_shell_ready(lambda *x: herdr(*x, check=False), pane,
                     lambda m: pane_init_cmd(a.gh_user, a.cwd, remote=bool(MACHINE), git_identity=_identity(a),
                                             policy_env=policy_env,
                                             issue=issue_from_tab(getattr(a, "tab", None)), marker=m,
                                             edit_guard=guards[0] if a.kind == "agy" else None),
                     close=new_pane, box=_opt(a, "box"))
    try:
        start_with_retry(lambda: herdr("agent", "start", a.name, "--kind", a.kind, "--pane", pane, "--timeout", "120000",
                                       "--", *worker_args(a, settings_file)),
                         new_pane=new_pane, exists=lambda: agent_status(a.name) is not None,
                         settle=lambda: settle_shell(lambda *x: herdr(*x, check=False), pane, remote=bool(MACHINE),
                                                     close=new_pane, box=_opt(a, "box")),
                         inspect_pane=lambda: process_info(lambda *x: herdr(*x, check=False), pane))
        return True
    except RuntimeError as e:
        if "not_ready" not in str(e) and "blocked during startup" not in str(e):
            raise
        def _pane_text(*args):
            r = herdr("pane", "read", pane, *args, check=False)
            return (r.get("raw") or r.get("result", {}).get("text", "")) if isinstance(r, dict) else ""
        text = _pane_text("--source", "visible")
        if _blank(text):
            text = _pane_text("--source", "recent-unwrapped", "--lines", "80")
        text = redact(text)
        c = classify_block(text, _opt(a, "ws") or a.cwd, _opt(a, "kind"))
        raise StartBlocked(c["reason"], c["hint"], text)


def worktree_progress(root):
    if MACHINE:
        return None

    def git(*args):
        return subprocess.run(["git", "-C", root, *args], capture_output=True, timeout=10)

    try:
        head = git("rev-parse", "--verify", "HEAD")
        changes = git("status", "--porcelain", "-z", "--no-renames", "-uall")
        if changes.returncode:
            return None
        digest = hashlib.sha256(head.stdout)
        for entry in changes.stdout.split(b"\0"):
            if entry:
                digest.update(entry)
                try:
                    stamp = os.lstat(os.path.join(root, os.fsdecode(entry[3:]))).st_mtime_ns
                except FileNotFoundError:
                    continue
                digest.update(str(stamp).encode())
        return digest.hexdigest()
    except (OSError, subprocess.SubprocessError):
        return None


def main():
    try:
        run()
    except Exception as e:  # noqa: BLE001
        msg = scrub(str(e))
        code = herdr_code(msg)
        print(json.dumps({"status": "failed", "reason": "herdr_error" if code else "unexpected_error", "code": code,
                          "error": f"{type(e).__name__}：{msg}"}, ensure_ascii=False))
        sys.exit(4)


def run():
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", required=True)
    ap.add_argument("--task-file", required=True)
    ap.add_argument("--schema-file", required=True)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--use-pane", help="直接使用這個空 shell pane")
    g.add_argument("--split-in", help="在這個 pane 所在的 tab 切出新 pane")
    g.add_argument("--tab", help="放進 issue team 的 `i<n>` tab（位置由 team_layout 決定，tab 不存在就建立），例如 i35")
    ap.add_argument("--role", choices=team_layout.ROLES, help="issue team 版面角色；預設由 agent 名稱 i<n>-<cli>-<role> 推得")
    ap.add_argument("--config")
    ap.add_argument("--repo")
    ap.add_argument("--worktree")
    ap.add_argument("--policy")
    ap.add_argument("--audit-role", help="稽核紀錄的角色（與 approvals 相同：builder、tester、test_writer、reviewer，#535）")
    ap.add_argument("--instance", type=int, default=1, help="同一版面角色的第幾位（tester#<n>），預設 1")
    ap.add_argument("--research", action="store_true", help="研究類 issue：版面含 researcher 位")
    ap.add_argument("--kind", default="claude", choices=["claude", "codex", "agy"],
                    help="要啟動的 agent 種類（預設 claude，行為不變）")
    ap.add_argument("--model", help="agent 使用的 model；未指定就用該 agent 的預設值（不傳參數）")
    ap.add_argument("--effort", help="agent 的 effort；未指定就用預設值（codex 的 effort 旗標未確認，不支援）")
    ap.add_argument("--add-dir", action="append", default=[], dest="add_dirs",
                    help="預先授權 agent 額外可寫的目錄（可重複；codex、claude 支援，agy 未知則忽略）")
    ap.add_argument("--edit-guard", help="claude 的 PreToolUse 編輯 hook 指令（lead_run 派出的 claude 角色都帶，#428、#1151）；併入 --settings")
    ap.add_argument("--shell-guard", help="claude 的 PreToolUse Bash hook 指令（lead_run 派出的 claude 角色都帶，#433、#470、#609、#1151）；併入 --settings")
    ap.add_argument("--git-name", help="agent pane 的預設 commit 作者名稱（builder 用，#222）")
    ap.add_argument("--git-email", help="agent pane 的預設 commit 信箱（該帳號的 noreply 信箱）")
    ap.add_argument("--workspace", default=os.environ.get("HERDR_WORKSPACE_ID", "w4"))
    ap.add_argument("--gh-user", default=os.environ.get("HERDR_GH_USER"), help="agent pane 使用的 gh 帳號（或環境變數 HERDR_GH_USER）")
    ap.add_argument("--cwd", default=os.getcwd(), help="agent 的工作目錄（預設：目前目錄）")
    ap.add_argument("--ws", help="<name>_ws：本機 worker 依 CLI 帶載入 ws 層 harness 的參數（claude --add-dir 與合併的 --settings、"
                                 "codex project_root_markers、agy --add-dir，#620）；遠端不帶")
    ap.add_argument("--box", help="任務檔、結果檔、狀態檔目錄（必填，<ws>/.box；沒有家目錄備援，#211、#390）")
    ap.add_argument("--machine", help="herdr 已存 SSH machine 的 label；有值就在遠端執行 agent")
    ap.add_argument("--ssh-target", help="遠端 SSH 目標，如 <user>@<host>（用 scp 同步 task／schema／結果）")
    ap.add_argument("--ssh-key", help="免密碼登入用的私鑰路徑")
    ap.add_argument("--remote-home", help="遠端家目錄絕對路徑（給遠端 agent 看），如 C:/Users/<user>")
    ap.add_argument("--remote-box", default=REMOTE_BOX, help="遠端暫存目錄（相對家目錄）")
    ap.add_argument("--timeout-s", type=int, default=6 * 3600)
    ap.add_argument("--max-fixes", type=int, default=3)
    ap.add_argument("--poll-s", type=int, default=480,
                    help="這次呼叫最多等幾秒就回傳 running（exit 5），讓呼叫端不必長時間阻塞")
    a = ap.parse_args()
    retries = prompt_retries()

    global MACHINE
    if a.machine:
        if not (a.ssh_target and a.remote_home):
            sys.exit("--machine 需搭配 --ssh-target 與 --remote-home")
        MACHINE = a.machine
        SSH.update(target=a.ssh_target, key=a.ssh_key)
        check_remote_box(a)
        SSH["box"] = a.remote_box
    if not a.box:
        sys.exit("需要 --box <ws>/.box：暫存一律放在工作區內，不放家目錄或系統暫存區（#390）")
    if box_in_worktree(a.box):
        print(f"警告：--box {a.box} 在 git 工作樹內，會弄髒 src 或 worktree（#211）；"
              f"請改用 <ws>/.box（herdr_drive.default_box）", file=sys.stderr)
    os.makedirs(a.box, exist_ok=True)
    task = open(a.task_file, encoding="utf-8").read()
    schema = json.load(open(a.schema_file, encoding="utf-8"))
    h = hashlib.sha256((task + json.dumps(schema, sort_keys=True)).encode()).hexdigest()[:16]
    result_path = os.path.join(a.box, f"{a.name}.{h}.result.json")
    state_path = os.path.join(a.box, f"{a.name}.state.json")
    state = load_state(Path(state_path))

    def emit(obj, code):
        if obj.get("reason") == "quota":
            obj["kind"] = a.kind
            if state.get("hash") == h and state.get("phase") in ("submitting", "submitted"):
                state["phase"] = "quota"
                write_json_atomic(state_path, state)
        print(json.dumps(obj, ensure_ascii=False))
        sys.exit(code)

    def fail_if_turn_not_started(scr):
        reason = turn_start_error(scr)
        if reason:
            emit({"status": "failed", "reason": "codex_turn_start_failed",
                  "error": f"{a.name} 無法開始回合（codex：{reason}）；codex 以啟動當下的權限設定比對，"
                           f"重送任務不會成功，需重新啟動此 agent（#604）", "screen": redact(scr)}, 4)

    def check_result(*, retry_updates=None):
        if MACHINE:
            if scp_get(os.path.basename(result_path), result_path):
                comment = result_path.removesuffix(".result.json") + ".comment.md"
                scp_get(os.path.basename(comment), comment)
        if not os.path.exists(result_path):
            return None, "結果檔不存在"
        try:
            data = json.load(open(result_path, encoding="utf-8"))
        except json.JSONDecodeError as e:
            return None, f"不是合法 JSON：{e}"
        if schema.get("x-equal-length") == ["fixes", "return_reasons"]:
            format_schema = {k: v for k, v in schema.items() if k not in ("x-equal-length", "if", "then")}
            if not validate(data, format_schema) and data.get("verdict") == "fixes" and state.get("hash") == h:
                items = [x for x in data["fixes"] if (x["issue"] if isinstance(x, dict) else x).strip()]
                if length_mismatch(data, schema) or not items:
                    if state.get("rewrite_lengths"):
                        if not items:
                            item_schema = (schema.get("properties") or {}).get("fixes", {}).get("items") or {}
                            if item_schema.get("type") == "object":
                                data["fixes"] = []
                                data["return_reasons"] = ["defect"]
                                return data, None
                            summary = data["summary"].strip()
                            data["fixes"] = [summary or "最後把關未通過"]
                        data["return_reasons"] = ["defect"] * len(data["fixes"])
                    else:
                        if retry_updates is not None:
                            retry_updates["rewrite_lengths"] = True
                        if not validate(data, schema):
                            return None, "$: fixes 至少需要 1 個非空白項目"
        errs = validate(data, schema)
        return (data, None) if not errs else (None, "；".join(errs))

    def check_comment():
        try:
            body = Path(result_path.removesuffix(".result.json") + ".comment.md").read_text(encoding="utf-8", errors="replace")
        except FileNotFoundError:
            return ""
        return "；".join(pr_gates.draft_handoff_errors(body, team_layout.role_of_agent(a.name) != "researcher"))

    data, _ = check_result()
    if state.get("hash") == h and state.get("phase") == "done" and data is not None:
        emit({"status": "ok", "result": data, "cached": True}, 0)

    try:
        started = ensure_agent(a)
    except StartBlocked as b:
        if b.reason == "quota":
            emit({"status": "blocked", **classify_block(b.screen), "screen": b.screen}, 3)
        emit({"status": "blocked", "reason": b.reason, "hint": b.hint, "screen": b.screen}, 3)
    except ShellNotReady as e:
        emit({"status": "failed", "error": str(e)}, 4)

    rbase = f"{a.remote_home}/{a.remote_box}" if MACHINE else None
    task_ref = f"{rbase}/{os.path.basename(a.task_file)}" if MACHINE else a.task_file
    schema_ref = f"{rbase}/{os.path.basename(a.schema_file)}" if MACHINE else a.schema_file
    result_ref = f"{rbase}/{os.path.basename(result_path)}" if MACHINE else result_path

    def check_screen(scr, unsent=lambda: None):
        quota = quota_block(scr)
        if quota:
            emit({"status": "blocked", **quota, "screen": redact(scr)}, 3)
        if a.kind == "codex" and is_hook_review(scr):
            unsent()
            emit({"status": "blocked", **classify_block(scr, a.ws or a.cwd, a.kind), "screen": redact(scr)}, 3)

    def unrecognized_idle():
        explanation = herdr("agent", "explain", a.name, "--json", check=False) if a.kind == "agy" else {}
        return explanation.get("fallback_reason") == "default_known_agent_idle_fallback"

    def submit(extra="", unsent=lambda: None):
        if MACHINE:
            rb = a.remote_box.replace("/", "\\")
            ssh_run(f'if not exist "{rb}" mkdir "{rb}"')
            scp_put(a.task_file, os.path.basename(a.task_file))
            scp_put(a.schema_file, os.path.basename(a.schema_file))
        msg = submit_message(task_ref, schema_ref, result_ref, extra, "conclusion" in schema.get("required", []))

        def partial_draft(scr):
            draft = "".join("".join(input_box(scr) or []).split())
            full = "".join(msg.split())
            return h in draft and draft != full and full.endswith(draft)

        sends = 0

        def on_stall(send_enter):
            nonlocal sends
            polls = 0
            while True:
                activity = agent_status(a.name)
                scr = screen(a.name)
                check_screen(scr, unsent)
                matches = matches_codex_draft if a.kind == "codex" else matches_draft
                pending = activity in ("idle", "done", "blocked") and matches(scr, msg)
                partial = (a.kind in ("agy", "claude") and activity in ("idle", "done", "blocked")
                           and partial_draft(scr))
                unsent_draft = pending or partial
                if activity == "blocked" or parse_prompt(strip_input_box(scr), a.kind):
                    if unsent_draft:
                        unsent()
                    emit({"status": "blocked", **classify_block(scr, a.ws or a.cwd, a.kind), "screen": redact(scr)}, 3)
                fail_if_turn_not_started(scr)
                if activity == "working":
                    return
                if not unsent_draft and unrecognized_idle():
                    return
                if unsent_draft and sends < retries and (not sends or polls >= RETRY_POLLS):
                    sends += 1
                    if partial:
                        return True
                    send_enter()
                    polls = 0
                elif polls >= RETRY_POLLS * (1 if unsent_draft else max(1, retries)):
                    if unsent_draft:
                        unsent()
                    break
                time.sleep(RETRY_INTERVAL_S)
                polls += 1
            waited = (f"每次等待 {RETRY_POLLS * RETRY_INTERVAL_S:g} 秒" if unsent_draft
                      else f"最後等待 {polls * RETRY_INTERVAL_S:g} 秒")
            stage = "補寫結果" if extra else "首次交派"
            emit({"status": "failed", "error": f"交派後 agent 沒有開始動作（{stage}）：{a.name} 已補送 {sends} 次，{waited}",
                  "screen": scr}, 4)

        sent = prompt_agent(lambda argv: herdr(*argv, check=False),
                            lambda: read_text(herdr("agent", "read", a.name, *visible_args(a.kind), check=False)),
                            a.name, msg, "--wait", *PROMPT_UNTIL, "--timeout", "600000", kind=a.kind,
                            on_stall=on_stall, include_screen=True, partial_draft=partial_draft)
        if "waiting" in sent:
            unsent()
            scr = redact(sent["screen"] if "screen" in sent else screen(a.name))
            c = ({"reason": "input_not_cleared", "hint": INPUT_HINT}
                 if sent["waiting"] == "input_not_cleared" else classify_block(scr, a.ws or a.cwd, a.kind))
            emit({"status": "blocked", **c, "screen": scr}, 3)
        r = sent["result"]
        if isinstance(r, dict) and herdr_code(str(r.get("error") or "")) == "agent_blocked":
            unsent()
            scr = redact(screen(a.name))
            emit({"status": "blocked", **classify_block(scr, a.ws or a.cwd, a.kind), "screen": scr}, 3)

    def observe_status(status):
        if status == "working" and "fallback_since" in state:
            state.pop("fallback_since")
            state.pop("progress", None)
            write_json_atomic(state_path, state)
        return status

    if a.kind == "codex":
        scr = screen(a.name)
        check_screen(scr)
        fail_if_turn_not_started(scr)
    resumed = state.get("hash") == h and state.get("phase") != "quota" and not (started is True and data is None)
    if not resumed:
        if state.get("hash") and agent_status(a.name) == "blocked":
            issue = issue_from_tab(a.tab)
            reject_superseded_prompt(a.name, _opt(a, "audit_role"),
                                     os.path.join(a.box, f"approvals-{issue}.jsonl") if issue is not None else None, kind=a.kind)
        if os.path.exists(result_path):
            os.remove(result_path)
        prior = state if os.path.exists(state_path) else None
        fixes = state["fixes"] if state.get("hash") == h and state.get("phase") == "quota" else 0
        state = {"hash": h, "phase": "submitting", "fixes": fixes}
        write_json_atomic(state_path, state)
        submit(unsent=lambda: restore_state(state_path, prior))
        state["phase"] = "submitted"
        write_json_atomic(state_path, state)

    def check_block():
        previous = None
        while True:
            scr = screen(a.name)
            block = classify_block(scr, a.ws or a.cwd, a.kind)
            if block["reason"] != "unknown":
                break
            if working_screen(scr):
                return
            if previous == scr:
                break
            previous = scr
            if time.time() >= deadline:
                return
            time.sleep(RETRY_INTERVAL_S)
            if agent_status(a.name) != "blocked":
                return
        emit({"status": "blocked", **block, "screen": redact(scr)}, 3)

    last_activity = time.time()
    deadline = last_activity + min(a.timeout_s, a.poll_s)
    if resumed and observe_status(agent_status(a.name)) == "blocked":
        check_block()
    while time.time() < deadline:
        time.sleep(2)
        was_working = a.kind == "agy" and observe_status(agent_status(a.name)) == "working"
        left_ms = max(5000, int((deadline - time.time()) * 1000))
        st = herdr("agent", "wait", a.name, "--timeout", str(left_ms), check=False)
        if "timeout" in json.dumps(st.get("error", "")):
            break
        status = observe_status((st.get("result") or {}).get("agent", {}).get("agent_status") or agent_status(a.name))
        if was_working or status == "working":
            last_activity = time.time()
        if status == "blocked":
            check_block()
            continue
        if status in ("idle", "done"):
            scr = screen(a.name) if a.kind == "agy" else None
            if scr and parse_prompt(scr, a.kind):
                emit({"status": "blocked", **classify_block(scr, a.ws or a.cwd, a.kind), "screen": redact(scr)}, 3)
            retry_updates = {}
            data, err = check_result(retry_updates=retry_updates)
            rejected = check_comment() if data is not None else ""
            if data is not None and not rejected:
                state["phase"] = "done"
                write_json_atomic(state_path, state)
                emit({"status": "ok", "result": data, "cached": False}, 0)
            if scr is None:
                scr = screen(a.name)
            check_screen(scr)
            if not rejected and unrecognized_idle():
                progress = worktree_progress(a.worktree or a.cwd)
                now = time.time()
                if "fallback_since" not in state:
                    state.update(fallback_since=last_activity, progress=progress)
                    write_json_atomic(state_path, state)
                elif progress is not None and progress != state["progress"]:
                    state.update(fallback_since=now, progress=progress)
                    write_json_atomic(state_path, state)
                if now - state["fallback_since"] >= a.timeout_s:
                    emit({"status": "failed", "error": "無法判斷狀態，等待結果逾時", "screen": redact(scr)}, 4)
                continue
            state.pop("fallback_since", None)
            state.pop("progress", None)
            fail_if_turn_not_started(scr)
            if state["fixes"] >= a.max_fixes:
                error = HANDOFF_REJECTED + rejected if rejected else f"結果檔仍不合格：{err}"
                emit({"status": "failed", "error": error, "screen": screen(a.name)}, 4)
            if os.path.exists(result_path):
                os.remove(result_path)
            if MACHINE:
                rb = a.remote_box.replace("/", "\\")
                ssh_run(f'if exist "{rb}\\{os.path.basename(result_path)}" del /f /q "{rb}\\{os.path.basename(result_path)}"')
            state.update(retry_updates)
            state["fixes"] += 1
            write_json_atomic(state_path, state)
            submit(f"（上一次的交接留言不合格，尚未送出：{rejected}。請修正同一個留言檔，再以原本的內容重寫結果檔。"
                   "不重做已完成的工作，不重複提交或推送。）" if rejected
                   else f"（上一次結果不合格：{err}。請修正後重寫結果檔。）")
            last_activity = time.time()
        if status is None:
            emit({"status": "failed", "error": "agent 已不存在"}, 4)
    emit({"status": "running", "agent_status": observe_status(agent_status(a.name))}, 5)


if __name__ == "__main__":
    main()
