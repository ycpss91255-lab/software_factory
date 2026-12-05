#!/usr/bin/env python3
"""在 herdr pane 中確定性地驅動一個 Claude agent：開 pane／啟動 → 交派任務 → 等待 → 依 JSON Schema 驗證結果檔。

重跑安全（idempotent）：以任務內容 hash 記錄狀態在 <box>/<name>.state.json
- 同一個任務已有合法結果 → 直接輸出，不重新交派（避免重複的 GitHub 留言）
- 同一個任務已交派但尚未完成 → 只繼續等待，不重新交派

結束碼：0 = ok（stdout 為 {"status":"ok","result":{...}}）
        3 = blocked（stdout 為 {"status":"blocked","reason":"trust_folder|approval_prompt|outside_cwd|login_required|unknown","hint":"補法","screen":"..."}；處理完畫面後以相同參數重跑即可接續）
        5 = running（--poll-s 時間到但 agent 還在做；以相同參數重跑即可接續等待，不會重複交派）
        4 = failed（stdout 為 {"status":"failed","error":"..."}）
"""
import argparse
import hashlib
import json
import os
import shlex
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shared"))  # 共用程式（#287）
from approval_prompt import parse_prompt  # noqa: E402  與 approvals.py 共用同一個核准提示辨識（#346）
import team_layout  # noqa: E402
import uncovered  # noqa: E402  結果檔與輸出子目錄的位置（#351），與政策判定共用

BOX_DEFAULT = os.path.expanduser("~/.cache/herdr-tracks/agents")


def default_box(ws=None):
    """暫存（任務檔、結果檔、狀態檔）的預設位置（#211）：有 <ws> 就放 <ws>/.box（<ws> 本身不是 git 工作樹），
    否則放使用者快取。絕不放在 src 或 worktree 之內，避免弄髒「只放預設分支」的 src。"""
    return os.path.join(ws, ".box") if ws else BOX_DEFAULT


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
     "資料夾尚未被該 CLI 信任：用 trust.py（init 的信任步驟，需使用者同意）信任該路徑，或由使用者在 pane 內確認；driver 不會代按"),
    ("outside_cwd",
     re.compile(r"outside (of )?(the |your )?(working|current) director|outside the cwd|read.{0,40}outside", re.I),
     "agent 想讀取工作目錄之外的檔案：把檔案放到 agent 的 cwd 底下（例如 --remote-box），或由使用者單次批准"),
    ("login_required",
     re.compile(r"sign in|log ?in|authenticate|not logged in|oauth|api key", re.I),
     "該 CLI 尚未登入或授權：由使用者在該機器上完成登入後，以相同參數重跑"),
]
APPROVAL_HINT = ("agent 停在核准提示（指令或檔案編輯）：執行 lead_run 給的 approve_cmd（approvals.py handle），依政策判定後回應並留稽核；"
                 "不要手動按鍵")
_SECRET = re.compile(r"(gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9_-]{20,})")


def redact(text):
    """遮蔽可能的 token，避免寫進結果或日誌。"""
    return _SECRET.sub("<REDACTED>", text or "")


def classify_block(text):
    """依 pane 內容歸類被擋的原因，回傳 {"reason", "hint"}；不認得就是 unknown（附通用補法）。"""
    # 先用 approvals.py 的同一個辨識函式（#346）：它認得的核准提示一律歸為 approvals 處理得了的原因，兩邊不再判斷不一致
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


# 可額外授權的目錄旗標（#205）：codex 與 claude 都支援 --add-dir；agy 沒有查到對應旗標（未知），不產生參數
ADD_DIR_FLAG = {"claude": "--add-dir", "codex": "--add-dir"}


def check_add_dirs(box, name, add_dirs):
    """可寫目錄的範圍檢查（#351）：codex 的 --add-dir 在沙箱內可寫且不跳提示，所以 <box> 本身、<box> 的上層、
    <box> 內除了自己的輸出子目錄 <box>/out/<name> 以外的位置一律拒絕（ValueError）。以實際路徑判定：
    子目錄或 out 是符號連結（指回 <box> 或其他位置）也拒絕。box 未給就不檢查。"""
    if not box or not isinstance(add_dirs, (list, tuple)):
        return
    rbox = os.path.realpath(box)
    abox = os.path.abspath(box)
    own = os.path.join(rbox, uncovered.OUT_DIR, name)
    for d in add_dirs:
        if not d:
            continue
        real, lex = os.path.realpath(d), os.path.abspath(d)
        if real == rbox or (rbox + os.sep).startswith(real.rstrip(os.sep) + os.sep):
            raise ValueError(f"--add-dir {d} 會讓整個 <box>（控制檔所在）可寫；只能授權自己的輸出子目錄 {own}（#351）")
        inside = any((x + os.sep).startswith(b + os.sep) for x in (real, lex) for b in (rbox, abox))
        if inside and (real != own or lex not in (os.path.join(abox, uncovered.OUT_DIR, name), own)):
            raise ValueError(f"--add-dir {d} 不是自己的輸出子目錄 {own}（或經符號連結指到別處），<box> 內不得授權其他位置（#351）")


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


def start_args(kind, name, model=None, effort=None, add_dirs=None, box=None):
    """各 agent 啟動時帶的參數（接在 herdr agent start 的 -- 之後）。
    claude 維持原行為；codex 以 on-request 讓每個指令都要批准；agy 實測不需額外參數。
    model／effort／add_dirs 未指定時與原行為完全相同。給了 box 就檢查可寫目錄不含 <box> 或其控制檔（#351）。"""
    if kind == "claude":
        base = ["--permission-mode", "auto", "-n", name]
    elif kind == "codex":
        base = ["-s", "workspace-write", "-a", "on-request"]
    elif kind == "agy":
        base = []
    else:
        raise ValueError(f"不支援的 agent kind：{kind}（可用：claude、codex、agy）")
    if kind in ADD_DIR_FLAG:
        check_add_dirs(box, name, add_dirs)
    return base + settings_args(kind, model, effort) + approval_args(kind, add_dirs)


def launch_record_path(box, name):
    """agent 啟動參數的記錄 <box>/<name>.launch.json（控制檔，#351）：換輪時比對，不符就重啟。"""
    return os.path.join(box, f"{name}.launch.json")


def read_launch_record(box, name):
    try:
        with open(launch_record_path(box, name), encoding="utf-8") as f:
            rec = json.load(f)
    except (OSError, ValueError):
        return None
    return rec if isinstance(rec, dict) else None


def write_launch_record(box, name, kind, args):
    os.makedirs(box, exist_ok=True)
    with open(launch_record_path(box, name), "w", encoding="utf-8") as f:
        json.dump({"kind": kind, "args": list(args)}, f, ensure_ascii=False)


def submit_message(task_ref, schema_ref, result_ref, extra=""):
    """交派訊息：結果檔只有一個合法寫法——直接寫到 result_ref（#348；政策只放行自己這一輪的結果檔）。"""
    return (f"請完整閱讀並執行 {task_ref}。完成後把結果以 JSON 寫到 {result_ref}（直接寫入；這是唯一合法的路徑與寫法："
            f"用 CLI 內建的編輯功能，codex 為 apply_patch、claude 為 Write；不得先寫到 worktree 或其他位置再複製），"
            f"必須符合 JSON Schema {schema_ref}。{extra}最後只回覆 DONE。")


def issue_from_tab(label):
    """tab 標籤 i<n> -> n；不是這個格式回傳 None。"""
    m = re.fullmatch(r"i(\d+)", label) if isinstance(label, str) else None
    return int(m.group(1)) if m else None


def pane_init_cmd(gh_user, cwd, remote=False, git_identity=None, issue=None):
    """agent pane 的初始化指令：以該角色帳號取得 GH_TOKEN，並標記為 agent pane（供 hook 範本辨識）。
    git_identity=(name, noreply 信箱)：預設 commit 作者與提交者身分（#222）；builder 經 commit_tdd.py 提交，腳本固定使用這組 noreply 身分（#303）。
    遠端為 Windows PowerShell；token 在該機自己的 gh 現取，不從本機傳。"""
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
                f"$env:HERDR_TRACKS_AGENT=1; {iss}{ident}cd {cwd}")
    iss = f" HERDR_TRACKS_ISSUE={int(issue)}" if issue is not None else ""
    return f"export GH_TOKEN=$(gh auth token --user {gh_user}) GH_PROMPT_DISABLED=1 HERDR_TRACKS_AGENT=1{iss}{ident}; cd {cwd}"


def _opt(a, key):
    """命令列選項的值；沒有這個屬性或不是字串（例如測試用的假物件）就視為未指定。"""
    v = getattr(a, key, None)
    return v if isinstance(v, str) else None


def _identity(a):
    n, e = _opt(a, "git_name"), _opt(a, "git_email")
    return (n, e) if n and e else None


class StaleAgent(RuntimeError):
    """啟動參數不符的舊 agent 無法重啟（#351）：不交派，driver 回報 failed。"""


def _retire_stale(a, box):
    """換輪重啟（#351）：關掉啟動參數不符的舊 agent，確認已不存在；只在 issue team 版面（--tab）做，其他情況丟 RuntimeError。"""
    if not a.tab:
        raise StaleAgent(f"agent {a.name} 的啟動參數與現行要求不符（例如仍可寫整個 <box>），但不在 issue team 版面，"
                           f"無法自動重啟；請關閉該 agent 後重跑（#351）")
    role = _opt(a, "role") or team_layout.role_of_agent(a.name)
    if not role:
        raise StaleAgent(f"無法由 agent 名稱 {a.name!r} 判斷版面角色，無法重啟啟動參數不符的舊 agent（#351）")
    try:
        team_layout.retire_slot(a.tab, role, box or BOX_DEFAULT, workspace=a.workspace, machine=MACHINE)
    except team_layout.TeamLayoutError:
        pass   # 下面依 agent list 的 pane id 再關一次並確認
    if agent_status(a.name) is not None:   # 位置表沒有這個 slot：依 pane id 關閉（同 round_restart._purge）
        agents = (herdr("agent", "list", check=False).get("result") or {}).get("agents") or []
        for pane in [x.get("pane_id") for x in agents if x.get("name") == a.name and x.get("pane_id")]:
            herdr("pane", "close", pane, check=False)
    if agent_status(a.name) is not None:
        raise StaleAgent(f"agent {a.name} 的啟動參數與現行要求不符，重啟時關不掉舊的；不交派，請人工關閉後重跑（#351）")


def ensure_agent(a, fresh=False):
    """確保 agent 存在。fresh（要交派新任務，也就是換輪）時，已存在的 agent 若啟動參數記錄與現行要求不符或沒有記錄，
    先重啟（#351）；同一個任務的續等不動 agent。"""
    box = _opt(a, "box")   # main 一律帶字串（預設 BOX_DEFAULT）；沒有 box 就不檢查、不記錄
    args = start_args(a.kind, a.name, _opt(a, "model"), _opt(a, "effort"), getattr(a, "add_dirs", None), box=box)
    if agent_status(a.name) is not None:
        if not fresh:
            return
        rec = read_launch_record(box, a.name) if box else None
        if rec and rec.get("kind") == a.kind and rec.get("args") == args:
            return
        _retire_stale(a, box)
    if not a.gh_user:
        raise RuntimeError("需要 --gh-user 或環境變數 HERDR_GH_USER 指定 agent 使用的 gh 帳號")
    if a.use_pane:
        pane = a.use_pane
    elif a.tab:
        # issue team 版面（#271）：位置固定、只由 team_layout 建立；本檔不再自行 pane split／tab create
        role = _opt(a, "role") or team_layout.role_of_agent(a.name)
        if not role:
            raise RuntimeError(f"無法由 agent 名稱 {a.name!r} 判斷版面角色；請用 --role 指定（{', '.join(team_layout.ROLES)}）")
        pane = team_layout.ensure_slot(a.tab, role, box or BOX_DEFAULT, workspace=a.workspace,
                                       machine=MACHINE, cwd=a.cwd, research=bool(getattr(a, "research", False)))["pane_id"]
    else:
        target, direction = pick_pane(a.split_in)
        pane = herdr("pane", "split", "--pane", target, "--direction", direction,
                     "--cwd", a.cwd, "--no-focus")["result"]["pane"]["pane_id"]
    herdr("pane", "run", pane, pane_init_cmd(a.gh_user, a.cwd, remote=bool(MACHINE), git_identity=_identity(a),
                                         issue=issue_from_tab(getattr(a, "tab", None))))
    time.sleep(3)
    try:
        herdr("agent", "start", a.name, "--kind", a.kind, "--pane", pane, "--timeout", "120000", "--", *args)
        if box:
            write_launch_record(box, a.name, a.kind, args)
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
    ap.add_argument("--research", action="store_true", help="研究類 issue：版面含 researcher 位")
    ap.add_argument("--kind", default="claude", choices=["claude", "codex", "agy"],
                    help="要啟動的 agent 種類（預設 claude，行為不變）")
    ap.add_argument("--model", help="agent 使用的 model；未指定就用該 agent 的預設值（不傳參數）")
    ap.add_argument("--effort", help="agent 的 effort；未指定就用預設值（codex 的 effort 旗標未確認，不支援）")
    ap.add_argument("--add-dir", action="append", default=[], dest="add_dirs",
                    help="預先授權 agent 額外可寫的目錄（可重複；codex、claude 支援，agy 未知則忽略）")
    ap.add_argument("--git-name", help="agent pane 的預設 commit 作者名稱（builder 用，#222）")
    ap.add_argument("--git-email", help="agent pane 的預設 commit 信箱（該帳號的 noreply 信箱）")
    ap.add_argument("--workspace", default=os.environ.get("HERDR_WORKSPACE_ID", "w4"))
    ap.add_argument("--gh-user", default=os.environ.get("HERDR_GH_USER"), help="agent pane 使用的 gh 帳號（或環境變數 HERDR_GH_USER）")
    ap.add_argument("--cwd", default=os.getcwd(), help="agent 的工作目錄（預設：目前目錄）")
    ap.add_argument("--box", default=BOX_DEFAULT)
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
    if box_in_worktree(a.box):
        print(f"警告：--box {a.box} 在 git 工作樹內，會弄髒 src 或 worktree（#211）；"
              f"請改用 <ws>/.box（herdr_drive.default_box）", file=sys.stderr)
    os.makedirs(a.box, exist_ok=True)
    task = open(a.task_file, encoding="utf-8").read()
    schema = json.load(open(a.schema_file, encoding="utf-8"))
    h = hashlib.sha256((task + json.dumps(schema, sort_keys=True)).encode()).hexdigest()[:16]
    result_path = uncovered.result_file(a.box, a.name, h)   # 自己的輸出子目錄（#351）
    legacy_path = os.path.join(a.box, f"{a.name}.{h}.result.json")   # 舊位置：只讀相容一個版本
    os.makedirs(os.path.dirname(result_path), exist_ok=True)
    state_path = os.path.join(a.box, f"{a.name}.state.json")
    state = json.load(open(state_path)) if os.path.exists(state_path) else {}

    def emit(obj, code):
        print(json.dumps(obj, ensure_ascii=False))
        sys.exit(code)

    def check_result():
        if MACHINE:
            scp_get(os.path.basename(result_path), result_path)
        path = result_path if os.path.exists(result_path) or not os.path.exists(legacy_path) else legacy_path
        if not os.path.exists(path):
            return None, "結果檔不存在"
        try:
            data = json.load(open(path, encoding="utf-8"))
        except json.JSONDecodeError as e:
            return None, f"不是合法 JSON：{e}"
        errs = validate(data, schema)
        return (data, None) if not errs else (None, "；".join(errs))

    # 已完成 → 直接回傳
    data, _ = check_result()
    if state.get("hash") == h and state.get("phase") == "done" and data is not None:
        emit({"status": "ok", "result": data, "cached": True}, 0)

    try:
        ensure_agent(a, fresh=state.get("hash") != h)   # 新任務（換輪）才檢查舊 agent 的啟動參數（#351）
    except StartBlocked as b:
        emit({"status": "blocked", "reason": b.reason, "hint": b.hint, "screen": b.screen}, 3)
    except (StaleAgent, ValueError) as e:   # 可寫範圍不合（#351）或舊 agent 重啟失敗：不交派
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
        r = herdr("agent", "prompt", a.name, msg, "--wait", "--timeout", "600000", check=False)
        if "agent_prompt_stalled" in json.dumps(r):
            emit({"status": "failed", "error": "交派後 agent 沒有開始動作", "screen": screen(a.name)}, 4)

    if state.get("hash") != h:  # 新任務才交派
        for p in (result_path, legacy_path):
            if os.path.exists(p):
                os.remove(p)
        submit()
        state = {"hash": h, "phase": "submitted", "fixes": 0}
        json.dump(state, open(state_path, "w"))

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
