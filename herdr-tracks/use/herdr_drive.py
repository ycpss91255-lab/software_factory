#!/usr/bin/env python3
"""在 herdr pane 中確定性地驅動一個 Claude agent：開 pane／啟動 → 交派任務 → 等待 → 依 JSON Schema 驗證結果檔。

重跑安全（idempotent）：以任務內容 hash 記錄狀態在 <box>/<name>.state.json
- 同一個任務已有合法結果 → 直接輸出，不重新交派（避免重複的 GitHub 留言）
- 同一個任務已交派但尚未完成 → 只繼續等待，不重新交派

結束碼：0 = ok（stdout 為 {"status":"ok","result":{...}}）
        3 = blocked（stdout 為 {"status":"blocked","reason":"trust_folder|approval_prompt|outside_cwd|login_required|input_not_cleared|unknown","hint":"補法","screen":"..."}；處理完畫面後以相同參數重跑即可接續）
        5 = running（--poll-s 時間到但 agent 還在做；以相同參數重跑即可接續等待，不會重複交派）
        4 = failed（stdout 為 {"status":"failed","error":"..."}）
"""
import argparse
import hashlib
import json
import os
import shlex
import re
import secrets
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shared"))  # 共用程式（#287）
from approval_prompt import parse_prompt  # noqa: E402  與 approvals.py 共用同一個核准提示辨識（#346）
import team_layout  # noqa: E402

def default_box(ws=None):
    """暫存（任務檔、結果檔、狀態檔）的預設位置（#211）：<ws>/.box（<ws> 本身不是 git 工作樹）。
    絕不放在 src 或 worktree 之內，避免弄髒「只放預設分支」的 src。沒有 <ws> 就丟 ValueError：
    執行期暫存一律在工作區內，不退回家目錄快取（#390）。"""
    if not ws:
        raise ValueError("需要工作區（--ws 或 --box）：暫存一律放在 <ws>/.box，不放家目錄或系統暫存區（#390）")
    return os.path.join(ws, ".box")


def tmp_dir(box):
    """執行期暫存檔的位置（#390）：<box>/tmp，即 <ws>/.box/tmp；不用系統暫存區。"""
    return os.path.join(box, "tmp")


def box_in_worktree(box):
    """box 是否落在某個 git 工作樹內（src 或 linked worktree）。目錄還不存在時，以最近的既有上層判斷。"""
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
    """舊版預設 <ws>/src/.cache/agents 還在就回傳路徑（只偵測，不刪除，#211）；沒有回傳 None。"""
    p = os.path.join(ws, "src", ".cache", "agents")
    return p if os.path.isdir(p) else None


MACHINE = None   # 由 --machine 設定；有值時所有 herdr 呼叫都轉發到該已存 SSH machine


def hbase():
    return ["herdr", "--machine", MACHINE] if MACHINE else ["herdr"]


def herdr(*args, check=True):
    p = subprocess.run([*hbase(), *args], capture_output=True, text=True, encoding="utf-8", errors="replace")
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
    p = subprocess.run([*hbase(), "agent", "get", name], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if p.returncode != 0:
        return None
    return json.loads(p.stdout)["result"]["agent"]["agent_status"]


def _blank(text):
    return not (text or "").strip()


def screen(name, lines=80):
    """讀取被擋 agent 的畫面。優先 visible（Windows 的 recent-unwrapped 幾乎全空白，#196），
    visible 為空才退回 recent-unwrapped。只讀不按鍵。"""
    def read(*args):
        p = subprocess.run([*hbase(), "agent", "read", name, *args],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        return p.stdout
    text = read("--source", "visible")
    if _blank(text):
        text = read("--source", "recent-unwrapped", "--lines", str(lines))
    return text


# agent 啟動或執行中被擋時的原因歸類：(reason, 比對規則, 補法)。由上而下第一個符合者為準；可擴充。
BLOCK_RULES = [
    ("trust_folder",
     re.compile(r"trust this folder|do you trust|quick safety check|untrusted contents|trusted workspace", re.I),
     "資料夾尚未被該 CLI 信任：下層 pane 需要人介入屬規則或工具缺陷，以 needs-coordinator 上報，由 coordinator 修正信任設定（trust.py、[trust] auto_worktrees）；不請使用者在下層 pane 確認，driver 不會代按（#380）"),
    ("outside_cwd",
     re.compile(r"outside (of )?(the |your )?(working|current) director|outside the cwd|read.{0,40}outside", re.I),
     "agent 想讀取工作目錄之外的檔案：把檔案放到 agent 的 cwd 底下（例如 --remote-box）；仍需要就以 needs-coordinator 上報，不請使用者在下層 pane 批准（#380）"),
    ("login_required",
     re.compile(r"sign in|log ?in|authenticate|not logged in|oauth|api key", re.I),
     "該 CLI 尚未登入或授權：以 needs-coordinator 上報，由 coordinator 安排在該機器完成登入後重跑；不請使用者操作下層 pane（#380）"),
]
INPUT_HINT = "agent 輸入框有清不掉的文字（#356），沒有交派：以相同參數重跑；仍清不掉就以 needs-coordinator 上報，不請使用者操作下層 pane（#380）"
APPROVAL_HINT = ("agent 停在核准提示（指令或檔案編輯）：執行 lead_run 給的 approve_cmd（approvals.py handle），依政策判定後回應並留稽核；"
                 "不要手動按鍵")
_SECRET = re.compile(r"(gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9_-]{20,})")


def redact(text):
    """遮蔽可能的 token，避免寫進結果或日誌。"""
    return _SECRET.sub("<REDACTED>", text or "")


def classify_block(text):
    """依 pane 內容歸類被擋的原因，回傳 {"reason", "hint"}；不認得就是 unknown（附通用補法）。"""
    # 先用 approvals.py 的同一個辨識函式（#346）：它認得的核准提示一律歸為 approvals 處理得了的原因，兩邊不再判斷不一致
    text = strip_input_box(text)
    p = parse_prompt(text)
    if p and p["type"] in ("command", "edit"):
        return {"reason": "approval_prompt", "hint": APPROVAL_HINT}
    if p and p["type"] == "read_outside":
        return {"reason": "outside_cwd", "hint": dict((r, h) for r, _, h in BLOCK_RULES)["outside_cwd"]}
    for reason, rx, hint in BLOCK_RULES:
        if text and rx.search(text):
            return {"reason": reason, "hint": hint}
    return {"reason": "unknown",
            "hint": "無法歸類：請讀 screen 欄位或 herdr pane read 判斷被什麼擋住；處理後以相同參數重跑"}


class StartBlocked(Exception):
    """agent 啟動時被擋（例如 agent_not_ready）。帶歸類結果與（已遮蔽的）畫面。"""

    def __init__(self, reason, hint, screen_text):
        super().__init__(reason)
        self.reason, self.hint, self.screen = reason, hint, screen_text


SSH = {}   # target / key / home / box（遠端模式）


def _ssh_opts():
    o = ["-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes"]
    if SSH.get("key"):
        o += ["-i", SSH["key"]]
    return o


def scp_put(local, name):
    r = subprocess.run(["scp", "-q", *_ssh_opts(), local, f"{SSH['target']}:{SSH['box']}/{name}"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise RuntimeError(f"scp 上傳失敗：{r.stderr.strip()}")


def scp_get(name, local):
    r = subprocess.run(["scp", "-q", *_ssh_opts(), f"{SSH['target']}:{SSH['box']}/{name}", local],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    return r.returncode == 0


def ssh_run(cmd):
    return subprocess.run(["ssh", *_ssh_opts(), SSH["target"], cmd], capture_output=True, text=True, encoding="utf-8", errors="replace")


# ---- 最小 JSON Schema 驗證（type/properties/required/items/enum）----
_TYPES = {"object": dict, "array": list, "string": str, "boolean": bool}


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
        for k in s.get("required", []):
            if k not in v:
                errs.append(f"{path}: 缺少欄位 {k}")
        for k, sub in s.get("properties", {}).items():
            if k in v:
                errs += validate(v[k], sub, f"{path}.{k}")
    if t == "array" and "items" in s:
        for i, item in enumerate(v):
            errs += validate(item, s["items"], f"{path}[{i}]")
    return errs


def pick_pane(tab_anchor):
    """在 anchor 所在 tab 找面積最大的 pane，回傳 (pane_id, direction)。"""
    lay = herdr("pane", "layout", "--pane", tab_anchor)["result"]["layout"]
    best = max(lay["panes"], key=lambda p: p["rect"]["width"] * p["rect"]["height"])
    r = best["rect"]
    # 終端字元約高寬比 2:1，寬度 > 2.2 倍高度才往右切
    return best["pane_id"], ("right" if r["width"] > 2.2 * r["height"] else "down")


# 各 agent 的 model／effort 旗標（以各 CLI 的 --help 實查，見 references/agents.md）。
# 沒有的項目表示「未確認」：指定了就報錯，不臆測、不靜默忽略。
MODEL_FLAG = {"claude": "--model", "codex": "-m", "agy": "--model"}
EFFORT_FLAG = {"claude": "--effort", "agy": "--effort"}   # codex 的 effort 旗標未確認
EFFORT_LEVELS = {
    "claude": ("low", "medium", "high", "xhigh", "max"),
    "agy": ("low", "medium", "high", "xhigh", "max"),
}


def settings_args(kind, model=None, effort=None):
    """model／effort → 該 agent 的啟動參數。未指定（None 或空字串）不產生任何參數。
    該 agent 不支援或未確認的設定、不合法的 effort 丟 ValueError。"""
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


# 可額外授權的目錄旗標（#205）：claude、codex、agy 都支援 --add-dir（agy 1.5.25 起，可重複，#410）
ADD_DIR_FLAG = {"claude": "--add-dir", "codex": "--add-dir", "agy": "--add-dir"}


def approval_args(kind, add_dirs=None):
    """預先授權的額外可寫目錄（例如 worktree 的共用 .git 目錄，讓 builder 的 commit 不必逐次核准）。
    只加 --add-dir，不加任何略過核准或沙箱的旗標；沒有對應旗標的 agent 不產生參數。"""
    flag = ADD_DIR_FLAG.get(kind)
    args = []
    if not isinstance(add_dirs, (list, tuple)):
        return args
    for d in add_dirs:
        if flag and d:
            args += [flag, d]
    return args


# claude 的提示建議（#356）：輸入框會出現自動預測的文字，看起來像 coordinator 的指示。所有 claude 啟動路徑一律關閉：
# --settings（herdr agent start 會替每個參數加殼層引號）＋ pane 環境變數 CLAUDE_CODE_ENABLE_PROMPT_SUGGESTION（pane_init_cmd），
# 兩者並用，任一被忽略仍有效。遠端（Windows PowerShell）只用環境變數：舊版 PowerShell 傳給外部程式時會吃掉 JSON 內的
# 雙引號，而 claude 收到不合法的 --settings 會直接結束（實測 `Error: Invalid JSON provided to --settings`）。
NO_SUGGEST_ARGS = ["--settings", '{"promptSuggestionEnabled":false}']
NO_SUGGEST_ENV = "CLAUDE_CODE_ENABLE_PROMPT_SUGGESTION"
# 送訊息前清空輸入框的按鍵（#356）：claude 實測 ctrl+u 清掉輸入框內容（ctrl+c 第二次會離開、esc 兩次會開 rewind，不用）；
# codex／agy 未實測，不送任何按鍵
CLEAR_INPUT_KEY = {"claude": "ctrl+u"}


_RULE = re.compile(r"^\s*─{20,}\s*$")
_INPUT = re.compile(r"^\s*[❯>](?!\s*\d+\.)")
INPUT_MAX_LINES = 40
CLEAR_MAX = 30          # 每行實測要兩次 ctrl+u（清內容、刪換行）；超過上限仍清不掉就不送
CLEAR_PAUSE_S = 0.5     # 按鍵後等畫面更新再讀


def _input_spans(lines):
    """claude 輸入框的位置 [(上橫線, 下橫線)]：上下兩條橫線之間、第一行以 ❯ 開頭（核准提示的 ❯ 1. 選項除外）。"""
    spans, i = [], 0
    while i < len(lines):
        if _RULE.match(lines[i]) and i + 1 < len(lines) and _INPUT.match(lines[i + 1]):
            end = next((k for k in range(i + 2, min(len(lines), i + 2 + INPUT_MAX_LINES)) if _RULE.match(lines[k])), None)
            if end is not None:
                spans.append((i, end))
                i = end + 1
                continue
        i += 1
    return spans


def input_box(text):
    """畫面上最後一個 claude 輸入框內的非空白文字行（去掉 ❯）；沒有輸入框回傳 None，空輸入框回傳 []。"""
    lines = (text or "").split("\n")
    spans = _input_spans(lines)
    if not spans:
        return None
    top, end = spans[-1]
    body = lines[top + 1:end]
    body[0] = _INPUT.sub("", body[0], count=1)
    return [x.strip() for x in body if x.strip()]


def prompt_agent(call, read, target, text, *opts, kind="claude", sleep=None):
    """對 agent 送訊息（#356），這是唯一組 agent prompt 的地方。call(argv) 執行一個 herdr 呼叫，read() 回傳 agent 畫面文字。
    claude：先讀畫面——有核准提示（approval_prompt.parse_prompt）就不按鍵也不送，回傳 {"waiting": "approval_prompt"}；
    輸入框有字就重複 ctrl+u、每次重讀，直到輸入框空了才送；CLEAR_MAX 次仍清不掉回傳 {"waiting": "input_not_cleared"}，
    不把殘留或預測的文字一併送出。沒有輸入框（例如畫面讀不到）就不按鍵直接送。codex／agy 未實測，不讀畫面、不按鍵。
    送出時回傳 {"result": agent prompt 的結果}。"""
    key = CLEAR_INPUT_KEY.get(kind)
    if key:
        sleep = sleep or time.sleep
        n = 0
        while True:
            scr = read() or ""
            if parse_prompt(strip_input_box(scr)):
                return {"waiting": "approval_prompt"}
            if not input_box(scr):
                break
            if n >= CLEAR_MAX:
                return {"waiting": "input_not_cleared"}
            call(["agent", "send-keys", target, key])
            n += 1
            sleep(CLEAR_PAUSE_S)
    return {"result": call(["agent", "prompt", target, text, *opts])}


def read_text(r):
    """herdr(...) 的回傳（dict）→ 畫面文字。"""
    return (r.get("raw") or (r.get("result") or {}).get("text", "")) if isinstance(r, dict) else ""


def strip_input_box(text):
    """去掉 claude 輸入框（上下兩條橫線之間、以 ❯ 開頭）內未送出的文字（#356）：讀畫面判斷狀態或找回報時不得把
    提示建議或殘留輸入當成指示。核准提示（❯ 1. Yes 這類選項）不是輸入框，保留。codex／agy 的輸入框未實測，不處理。"""
    if not text:
        return text or ""
    lines = text.split("\n")
    drop = set()
    for top, end in _input_spans(lines):
        drop.update(range(top + 1, end))
    return "\n".join(x for k, x in enumerate(lines) if k not in drop)


# 下層 agent（本檔啟動的 builder、tester、reviewer、researcher）不得傳 session message（#380）：只透過自己的 lead 溝通。
# claude 以 --disallowedTools 拿掉 SendMessage；codex、agy 沒有 session message 機制。lead 由 lead.launch 啟動，不受影響
WORKER_DISALLOWED = ("SendMessage",)


EDIT_TOOLS_MATCHER = "Write|Edit|MultiEdit|NotebookEdit"


def guard_settings(edit_guard=None, shell_guard=None):
    st = json.loads(NO_SUGGEST_ARGS[1])
    entries = [{"matcher": m, "hooks": [{"type": "command", "command": c}]}
               for m, c in ((EDIT_TOOLS_MATCHER, edit_guard), ("Bash", shell_guard)) if c]
    if entries:
        st["hooks"] = {"PreToolUse": entries}
    return json.dumps(st, ensure_ascii=False, separators=(",", ":"))


def claude_settings(edit_guard=None, shell_guard=None):
    if not (edit_guard or shell_guard):
        return NO_SUGGEST_ARGS
    return ["--settings", guard_settings(edit_guard, shell_guard)]


def remote_claude_settings(edit_guard=None, shell_guard=None, settings_file=None):
    if not (edit_guard or shell_guard):
        return []
    if not settings_file:
        raise ValueError("遠端 claude 的 hook 只能經上傳的設定檔帶入（--settings <檔>）；沒有設定檔就不啟動（#433）")
    return ["--settings", settings_file]


def upload_guard_settings(a, edit_guard, shell_guard):
    box = getattr(a, "box", None)
    if not box:
        raise RuntimeError("遠端 claude 的 hook 設定檔要先寫到 --box 再上傳；沒有 --box 不啟動（#433）")
    name = f"{a.name}.settings.json"
    local = os.path.join(box, name)
    with open(local, "w", encoding="utf-8") as f:
        f.write(guard_settings(edit_guard, shell_guard))
    rb = a.remote_box.replace("/", "\\")
    ssh_run(f"if not exist {rb} mkdir {rb}")
    scp_put(local, name)
    return f"{a.remote_home}/{a.remote_box}/{name}"


def start_args(kind, name, model=None, effort=None, add_dirs=None, worker=False, edit_guard=None, shell_guard=None,
               settings_file=None):
    """各 agent 啟動時帶的參數（接在 herdr agent start 的 -- 之後）。
    claude 維持原行為；codex 以 on-request 讓每個指令都要批准；agy 實測不需額外參數。
    model／effort／add_dirs 未指定時與原行為完全相同。worker（下層 agent）時 claude 另帶 --disallowedTools（#380）；
    --disallowedTools 吃多個值，所以放在 -n 之前，由下一個旗標結束。"""
    if kind == "claude":
        deny = ["--disallowedTools", ",".join(WORKER_DISALLOWED)] if worker else []
        hooks = (remote_claude_settings(edit_guard, shell_guard, settings_file) if MACHINE
                 else claude_settings(edit_guard, shell_guard))
        base = ["--permission-mode", "auto", *deny, "-n", name, *hooks]
    elif kind == "codex":
        base = ["-s", "workspace-write", "-a", "on-request", "--no-daemon"]
    elif kind == "agy":
        base = []
    else:
        raise ValueError(f"不支援的 agent kind：{kind}（可用：claude、codex、agy）")
    return base + settings_args(kind, model, effort) + approval_args(kind, add_dirs)


def submit_message(task_ref, schema_ref, result_ref, extra=""):
    """交派訊息：結果檔只有一個合法寫法——直接寫到 result_ref（#348；政策只放行自己這一輪的結果檔）。"""
    return (f"請完整閱讀並執行 {task_ref}。完成後把結果以 JSON 寫到 {result_ref}（直接寫入；這是唯一合法的路徑與寫法："
            f"用 CLI 內建的編輯功能，codex 為 apply_patch、claude 為 Write；不得先寫到 worktree 或其他位置再複製），"
            f"必須符合 JSON Schema {schema_ref}。{extra}最後只回覆 DONE。")


def issue_from_tab(label):
    """tab 標籤 i<n> -> n；不是這個格式回傳 None。"""
    m = re.fullmatch(r"i(\d+)", label) if isinstance(label, str) else None
    return int(m.group(1)) if m else None


def pane_init_cmd(gh_user, cwd, remote=False, git_identity=None, issue=None, marker=None):
    """agent pane 的初始化指令：以該角色帳號取得 GH_TOKEN，並標記為 agent pane（供 hook 範本辨識）。
    git_identity=(name, noreply 信箱)：預設 commit 作者與提交者身分（#222）；builder 經 commit_tdd.py 提交，腳本固定使用這組 noreply 身分（#303）。
    遠端為 Windows PowerShell；token 在該機自己的 gh 現取，不從本機傳。
    marker：末尾印出的就緒標記（#361）；指令文字裡標記被拆成兩段，回顯的指令本身不會符合，只有真的執行後才出現。"""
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
    if remote:   # HERDR_TRACKS_ISSUE：policy 判定 herdr 指令範圍用的自己的 issue（#254）
        iss = f"$env:HERDR_TRACKS_ISSUE={int(issue)}; " if issue is not None else ""
        return (f"$env:GH_TOKEN=(gh auth token --user {gh_user}); $env:GH_PROMPT_DISABLED=1; "
                f'$env:HERDR_TRACKS_AGENT=1; $env:{NO_SUGGEST_ENV}="false"; {iss}{ident}cd {cwd}{_mark(marker, True)}')
    iss = f" HERDR_TRACKS_ISSUE={int(issue)}" if issue is not None else ""
    return f"export GH_TOKEN=$(gh auth token --user {gh_user}) GH_PROMPT_DISABLED=1 HERDR_TRACKS_AGENT=1 {NO_SUGGEST_ENV}=false{iss}{ident}; cd {cwd}{_mark(marker, False)}"


def _mark(marker, remote):
    """把標記拆成兩段印出（fish／bash 用 printf，PowerShell 用字串相加），回顯的指令文字不含完整標記。"""
    if not marker:
        return ""
    head, tail = marker[:len(marker) // 2], marker[len(marker) // 2:]
    return f"; echo ('{head}'+'{tail}')" if remote else f"; printf '%s%s\\n' {head} {tail}"


READY_PREFIX = "HTRDY_"
SHELL_PROMPT_TIMEOUT_MS = 30000   # 送初始化指令前等 shell 畫出提示字元（逾時仍續行，以標記為準）
SHELL_READY_TIMEOUT_MS = 90000    # 初始化指令的標記出現期限；高負載時 shell 可能要數十秒才就緒


class ShellNotReady(RuntimeError):
    """pane 的 shell 在期限內沒有執行初始化指令（#361）。"""


def ready_marker():
    """每次啟動用新的唯一標記，重用的 pane 上舊標記不會誤判。"""
    return READY_PREFIX + secrets.token_hex(6)


def marker_cmd(marker, remote=False):
    """只印就緒標記的單行指令（不需初始化帳號環境的啟動路徑用，#363）。"""
    return _mark(marker, remote)[2:]


def wait_shell_ready(call, pane, init_cmd, close=True):
    """所有 agent start 之前的就緒等待（#361、#363）：等提示字元 → 送 init_cmd(marker)（單行）→ 等標記出現。
    call(*args) 是 herdr 呼叫，失敗回傳含 "error" 的 dict。逾時：close 為真就關閉 pane，丟 ShellNotReady。"""
    call("pane", "wait-output", pane, "--regex", r"\S", "--source", "visible", "--timeout", str(SHELL_PROMPT_TIMEOUT_MS))
    marker = ready_marker()
    sent = call("pane", "run", pane, init_cmd(marker))
    if isinstance(sent, dict) and "error" in sent:
        raise RuntimeError(f"herdr pane run 失敗：{sent['error']}")
    got = call("pane", "wait-output", pane, "--match", marker, "--source", "visible",
               "--timeout", str(SHELL_READY_TIMEOUT_MS))
    if isinstance(got, dict) and "error" in got:
        if close:   # 自己建立（或版面配置）的 pane 才關；呼叫端指定的 pane 不動
            call("pane", "close", pane)
        raise ShellNotReady(f"shell 未就緒：pane {pane} 在 {SHELL_READY_TIMEOUT_MS // 1000} 秒內沒有執行初始化指令"
                            f"（機器負載過高或 shell 啟動失敗），未啟動 agent{'，已關閉該 pane' if close else ''}")


def _opt(a, key):
    """命令列選項的值；沒有這個屬性或不是字串（例如測試用的假物件）就視為未指定。"""
    v = getattr(a, key, None)
    return v if isinstance(v, str) else None


def _identity(a):
    n, e = _opt(a, "git_name"), _opt(a, "git_email")
    return (n, e) if n and e else None


def ensure_agent(a):
    if agent_status(a.name) is not None:
        return
    if not a.gh_user:
        raise RuntimeError("需要 --gh-user 或環境變數 HERDR_GH_USER 指定 agent 使用的 gh 帳號")
    guards = (_opt(a, "edit_guard"), _opt(a, "shell_guard"))
    settings_file = upload_guard_settings(a, *guards) if MACHINE and a.kind == "claude" and any(guards) else None
    if a.use_pane:
        pane = a.use_pane
    elif a.tab:
        # issue team 版面（#271）：位置固定、只由 team_layout 建立；本檔不再自行 pane split／tab create
        role = _opt(a, "role") or team_layout.role_of_agent(a.name)
        if not role:
            raise RuntimeError(f"無法由 agent 名稱 {a.name!r} 判斷版面角色；請用 --role 指定（{', '.join(team_layout.ROLES)}）")
        pane = team_layout.ensure_slot(a.tab, role, getattr(a, "box", None) or default_box(None),
                                       instance=getattr(a, "instance", None) or 1, workspace=a.workspace,
                                       machine=MACHINE, cwd=a.cwd, research=bool(getattr(a, "research", False)))["pane_id"]
    else:
        target, direction = pick_pane(a.split_in)
        pane = herdr("pane", "split", "--pane", target, "--direction", direction,
                     "--cwd", a.cwd, "--no-focus")["result"]["pane"]["pane_id"]
    # shell 就緒才啟動（#361）：固定 sleep 在高負載下不夠，claude 指令會黏到還沒執行的初始化指令同一行
    wait_shell_ready(lambda *x: herdr(*x, check=False), pane,
                     lambda m: pane_init_cmd(a.gh_user, a.cwd, remote=bool(MACHINE), git_identity=_identity(a),
                                             issue=issue_from_tab(getattr(a, "tab", None)), marker=m),
                     close=not a.use_pane)
    try:
        herdr("agent", "start", a.name, "--kind", a.kind, "--pane", pane, "--timeout", "120000",
              "--", *start_args(a.kind, a.name, _opt(a, "model"), _opt(a, "effort"), getattr(a, "add_dirs", None), worker=True,
                                               edit_guard=guards[0], shell_guard=guards[1], settings_file=settings_file))
    except RuntimeError as e:
        if "not_ready" not in str(e) and "blocked during startup" not in str(e):
            raise
        def _pane_text(*args):
            r = herdr("pane", "read", pane, *args, check=False)
            return (r.get("raw") or r.get("result", {}).get("text", "")) if isinstance(r, dict) else ""
        text = _pane_text("--source", "visible")  # #196：visible 優先，空白才退回 recent-unwrapped
        if _blank(text):
            text = _pane_text("--source", "recent-unwrapped", "--lines", "80")
        text = redact(text)
        c = classify_block(text)
        raise StartBlocked(c["reason"], c["hint"], text)  # 只讀不按鍵：不代使用者確認任何提示


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", required=True)
    ap.add_argument("--task-file", required=True)
    ap.add_argument("--schema-file", required=True)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--use-pane", help="直接使用這個空 shell pane")
    g.add_argument("--split-in", help="在這個 pane 所在的 tab 切出新 pane")
    g.add_argument("--tab", help="放進 issue team 的 `i<n>` tab（位置由 team_layout 決定，tab 不存在就建立），例如 i35")
    ap.add_argument("--role", choices=team_layout.ROLES, help="issue team 版面角色；預設由 agent 名稱 i<n>-<cli>-<role> 推得")
    ap.add_argument("--instance", type=int, default=1, help="同一版面角色的第幾位（tester#<n>），預設 1")
    ap.add_argument("--research", action="store_true", help="研究類 issue：版面含 researcher 位")
    ap.add_argument("--kind", default="claude", choices=["claude", "codex", "agy"],
                    help="要啟動的 agent 種類（預設 claude，行為不變）")
    ap.add_argument("--model", help="agent 使用的 model；未指定就用該 agent 的預設值（不傳參數）")
    ap.add_argument("--effort", help="agent 的 effort；未指定就用預設值（codex 的 effort 旗標未確認，不支援）")
    ap.add_argument("--add-dir", action="append", default=[], dest="add_dirs",
                    help="預先授權 agent 額外可寫的目錄（可重複；codex、claude 支援，agy 未知則忽略）")
    ap.add_argument("--edit-guard", help="claude 的 PreToolUse 編輯 hook 指令（寫測試的 tester 用，#428）；併入 --settings")
    ap.add_argument("--shell-guard", help="claude 的 PreToolUse Bash hook 指令（寫測試的 tester 用，#433）；併入 --settings")
    ap.add_argument("--git-name", help="agent pane 的預設 commit 作者名稱（builder 用，#222）")
    ap.add_argument("--git-email", help="agent pane 的預設 commit 信箱（該帳號的 noreply 信箱）")
    ap.add_argument("--workspace", default=os.environ.get("HERDR_WORKSPACE_ID", "w4"))
    ap.add_argument("--gh-user", default=os.environ.get("HERDR_GH_USER"), help="agent pane 使用的 gh 帳號（或環境變數 HERDR_GH_USER）")
    ap.add_argument("--cwd", default=os.getcwd(), help="agent 的工作目錄（預設：目前目錄）")
    ap.add_argument("--box", help="任務檔、結果檔、狀態檔目錄（必填，<ws>/.box；沒有家目錄備援，#211、#390）")
    ap.add_argument("--machine", help="herdr 已存 SSH machine 的 label；有值就在遠端執行 agent")
    ap.add_argument("--ssh-target", help="遠端 SSH 目標，如 <user>@<host>（用 scp 同步 task／schema／結果）")
    ap.add_argument("--ssh-key", help="免密碼登入用的私鑰路徑")
    ap.add_argument("--remote-home", help="遠端家目錄絕對路徑（給遠端 agent 看），如 C:/Users/<user>")
    ap.add_argument("--remote-box", default="herdr_box", help="遠端暫存目錄（相對家目錄）")
    ap.add_argument("--timeout-s", type=int, default=6 * 3600)
    ap.add_argument("--max-fixes", type=int, default=3)
    ap.add_argument("--poll-s", type=int, default=480,
                    help="這次呼叫最多等幾秒就回傳 running（exit 5），讓呼叫端不必長時間阻塞")
    a = ap.parse_args()

    global MACHINE
    if a.machine:
        if not (a.ssh_target and a.remote_home):
            sys.exit("--machine 需搭配 --ssh-target 與 --remote-home")
        MACHINE = a.machine
        SSH.update(target=a.ssh_target, key=a.ssh_key, box=a.remote_box)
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
    state = json.load(open(state_path)) if os.path.exists(state_path) else {}

    def emit(obj, code):
        print(json.dumps(obj, ensure_ascii=False))
        sys.exit(code)

    def check_result():
        if MACHINE:
            scp_get(os.path.basename(result_path), result_path)
        if not os.path.exists(result_path):
            return None, "結果檔不存在"
        try:
            data = json.load(open(result_path, encoding="utf-8"))
        except json.JSONDecodeError as e:
            return None, f"不是合法 JSON：{e}"
        errs = validate(data, schema)
        return (data, None) if not errs else (None, "；".join(errs))

    # 已完成 → 直接回傳
    data, _ = check_result()
    if state.get("hash") == h and state.get("phase") == "done" and data is not None:
        emit({"status": "ok", "result": data, "cached": True}, 0)

    try:
        ensure_agent(a)
    except StartBlocked as b:
        emit({"status": "blocked", "reason": b.reason, "hint": b.hint, "screen": b.screen}, 3)
    except ShellNotReady as e:
        emit({"status": "failed", "error": str(e)}, 4)

    rbase = f"{a.remote_home}/{a.remote_box}" if MACHINE else None
    task_ref = f"{rbase}/{os.path.basename(a.task_file)}" if MACHINE else a.task_file
    schema_ref = f"{rbase}/{os.path.basename(a.schema_file)}" if MACHINE else a.schema_file
    result_ref = f"{rbase}/{os.path.basename(result_path)}" if MACHINE else result_path

    def submit(extra=""):
        if MACHINE:
            rb = a.remote_box.replace("/", "\\")
            ssh_run(f"if not exist {rb} mkdir {rb}")  # 遠端預設 shell 為 cmd
            scp_put(a.task_file, os.path.basename(a.task_file))
            scp_put(a.schema_file, os.path.basename(a.schema_file))
        msg = submit_message(task_ref, schema_ref, result_ref, extra)
        # --wait 會先確認 agent 開始動作，避免剛送出時仍是 idle 被誤判為「完成但沒結果」
        sent = prompt_agent(lambda argv: herdr(*argv, check=False),
                            lambda: read_text(herdr("agent", "read", a.name, "--source", "visible", check=False)),
                            a.name, msg, "--wait", "--timeout", "600000", kind=a.kind)
        if "waiting" in sent:   # 核准提示在畫面上或輸入框清不掉：什麼都不送，回報 blocked，處理後重跑會重新交派（#356）
            scr = redact(screen(a.name))
            c = classify_block(scr) if sent["waiting"] == "approval_prompt" else {
                "reason": "input_not_cleared", "hint": INPUT_HINT}
            emit({"status": "blocked", **c, "screen": scr}, 3)
        r = sent["result"]
        if "agent_prompt_stalled" in json.dumps(r):
            emit({"status": "failed", "error": "交派後 agent 沒有開始動作", "screen": screen(a.name)}, 4)

    if state.get("hash") != h:  # 新任務才交派
        if os.path.exists(result_path):
            os.remove(result_path)
        submit()
        state = {"hash": h, "phase": "submitted", "fixes": 0}
        json.dump(state, open(state_path, "w"))
    elif agent_status(a.name) == "blocked":
        scr = redact(screen(a.name))
        emit({"status": "blocked", **classify_block(scr), "screen": scr}, 3)

    deadline = time.time() + min(a.timeout_s, a.poll_s)
    while time.time() < deadline:
        time.sleep(2)
        left_ms = max(5000, int((deadline - time.time()) * 1000))
        st = herdr("agent", "wait", a.name, "--timeout", str(left_ms), check=False)
        if "timeout" in json.dumps(st.get("error", "")):
            break
        status = (st.get("result") or {}).get("agent", {}).get("agent_status") or agent_status(a.name)
        if status == "blocked":
            scr = redact(screen(a.name))
            emit({"status": "blocked", **classify_block(scr), "screen": scr}, 3)
        if status in ("idle", "done"):
            data, err = check_result()
            if data is not None:
                state["phase"] = "done"
                json.dump(state, open(state_path, "w"))
                emit({"status": "ok", "result": data, "cached": False}, 0)
            if state["fixes"] >= a.max_fixes:
                emit({"status": "failed", "error": f"結果檔仍不合格：{err}", "screen": screen(a.name)}, 4)
            state["fixes"] += 1
            json.dump(state, open(state_path, "w"))
            submit(f"（上一次結果不合格：{err}。請修正後重寫結果檔。）")
        if status is None:
            emit({"status": "failed", "error": "agent 已不存在"}, 4)
    emit({"status": "running", "agent_status": agent_status(a.name)}, 5)


if __name__ == "__main__":
    main()
