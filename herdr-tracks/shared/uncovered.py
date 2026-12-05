#!/usr/bin/env python3
"""政策未涵蓋指令的程式分類（#305）：不再一律上報，由固定條件判定。

判定（逐段，取最嚴格；嚴格度 allow < auto < escalate < deny）：
  - allow：政策明確允許（policy.decide_command 的 allow），另外檢查重大清單的 external_repo 與寫入目標
  - deny：政策禁止，或違反 contract（CONTRACT：角色不得做、禁止路徑、.box 的控制檔、改寫歷史）
  - escalate：只有固定的重大清單（MAJOR）——推送到預設分支、刪除遠端資源、repo 設定、對其他 repo 留言、
    花費或憑證、系統權限、寫入工作區外（不可還原）
  - 其餘未涵蓋（NON_MAJOR：無法判定、對外連線、本 repo 未放行的 gh、工作區外讀取、推送的其他寫法）→ 拒絕，
    理由指向允許的替代做法，agent 自行改做法（owner 原則：非重大的事不得交給人）
  - auto：只影響本 issue 的 worktree 或 <box>、可還原（已知的本機檔案工具）、沒有對外寫入 → 自動放行
自動放行是白名單（READ_ONLY、LOCAL_WRITE 兩組已知效果的程式），不是「不在重大清單就放行」：
效果看不出來的（直譯器、包裝程式、未知程式、變數展開、未涵蓋的 git 子命令…）一律歸 unverifiable 拒絕。
路徑一律 realpath（`..`、符號連結、絕對路徑都不能逃出範圍）；串接時 cd 會更新後續各段的目前目錄。
清單寫在程式內（不放政策檔），複製出去的政策檔不能放寬它。

介面：classify(pol, role, cmd, ctx, cwd) -> {"verdict": allow|auto|deny|escalate, "rule": 規則 id, "reason": 理由}
ctx 同 policy（worktree、box、ws、skill、config_dir…），另可帶 repo（owner/name，用於 external_repo）。
"""
import fnmatch
import glob
import json
import os
import re
import shlex

import policy

# ---- 重大清單（固定，由程式判定；文件 references/boundaries.md 逐項列出，測試強制一致）----
# owner 原則：非重大的事不得交給人。只有這張表會上報；其餘未涵蓋者一律拒絕（送 esc）並指向允許的做法。
MAJOR = (
    ("push", "推送到預設分支或 main"),
    ("remote_delete", "刪除遠端資源（gh … delete、git push --delete／:ref 等）"),
    ("repo_settings", "改 repo 設定（gh repo／ruleset／secret／variable／label／release／workflow／run／cache、git remote）"),
    ("external_repo", "對其他 repo 留言或寫入（-R／--repo／網址指向本 issue 以外的 repo）"),
    ("spend_credentials", "花費或憑證（發佈套件、雲端 CLI、codespace、gh auth、金鑰）"),
    ("system", "系統權限與其他行程（sudo、kill、systemctl、crontab…）"),
    ("outside_workspace", "寫入本 issue worktree 與 <box> 以外的位置（不可還原）"),
)
MAJOR_IDS = tuple(m[0] for m in MAJOR)
# 未涵蓋但非重大：拒絕並指向替代做法（agent 自行改做法，不交給人）
NON_MAJOR = (
    ("unverifiable", "程式無法判定效果（變數或指令展開、子 shell、行內程式碼、直譯器與包裝程式、未知程式、未涵蓋的 git 子命令、建立符號連結、解析不出的指令）"),
    ("network", "對外連線（curl、wget、ssh、scp、rsync、套件管理器、docker…）"),
    ("github_write", "本 repo 內政策沒放行的 gh 指令（政策照舊管：用政策允許的 gh 寫法）"),
    ("outside_read", "讀取可讀範圍以外的位置，或 cd 到範圍外"),
    ("push_branch", "推送 feature 分支的其他寫法（只經 push_branch.py）"),
)
ALTERNATIVES = ("改用允許的做法：測試照原樣跑 python3 -I -m unittest discover -s <測試目錄>；改檔用 CLI 內建編輯"
                "（codex 的 apply_patch）；commit 用 git add <paths> 加 commit_tdd.py --worktree <worktree> --message-file <ws>/.box/<檔名>（builder）或 git commit（其他可寫角色）；推送用 push_branch.py --config "
                "<設定檔> --worktree <worktree>；暫存寫到 <ws>/.box；GitHub 用政策允許的 gh 寫法")
CONTRACT = (
    ("policy", "政策檔的 deny 規則"),
    ("role", "角色不得做（政策只對其他角色放行，或該角色不可寫檔）"),
    ("deny_path", "禁止存取或禁止寫入的路徑（金鑰與 CLI 設定、<ws>/src、<ws>/.herdr-tracks）"),
    ("control_file", "<box> 的控制檔（核准紀錄、狀態、任務、結果、回報、位置表）只由工具寫入"),
    ("history_rewrite", "改寫歷史（rebase、filter-branch…）：只用 merge commit，不改寫已推送的歷史"),
)

READ_ONLY = {"ls", "cat", "head", "tail", "wc", "grep", "egrep", "fgrep", "rg", "diff", "cmp", "stat", "file", "tree",
             "du", "pwd", "echo", "printf", "test", "true", "false", "date", "which", "basename", "dirname",
             "realpath", "readlink", "md5sum", "sha1sum", "sha256sum", "sha512sum", "jq", "cut", "tr", "nl", "column",
             "comm", "paste", "tac", "rev", "fold", "expand", "unexpand", "seq", "xxd", "od", "hexdump", "find",
             "sleep"}
LOCAL_WRITE = {"mkdir", "touch", "cp", "mv", "rm", "rmdir", "ln", "chmod", "tee"}
NETWORK = {"curl", "wget", "ssh", "scp", "sftp", "rsync", "nc", "ncat", "netcat", "telnet", "ftp", "http", "https",
           "pip", "pip3", "pipx", "npm", "npx", "pnpm", "yarn", "apt", "apt-get", "brew", "cargo", "go", "gem",
           "conda", "uv", "poetry", "docker", "podman", "git-lfs"}
SPEND = {"aws", "gcloud", "gsutil", "az", "doctl", "heroku", "vercel", "netlify", "flyctl", "fly", "terraform",
         "pulumi", "kubectl", "helm", "stripe", "twine", "ssh-keygen", "ssh-add", "ssh-agent", "gpg", "gpg2", "pass"}
SYSTEM = {"sudo", "su", "doas", "kill", "pkill", "killall", "systemctl", "service", "crontab", "at", "launchctl",
          "shutdown", "reboot", "chown", "chgrp", "mount", "umount"}
WRAPPERS = {"env", "xargs", "nohup", "timeout", "time", "nice", "setsid", "stdbuf", "command", "builtin", "exec",
            "eval", "source", ".", "watch", "parallel", "script", "make", "cmake", "awk", "gawk", "sed", "perl",
            "ruby", "node", "deno", "bun", "bash", "sh", "zsh", "dash", "fish", "tclsh", "lua", "php"}
_INTERP = re.compile(r"^(?:python|pypy)[\d.]*$")
_PUBLISH = re.compile(r"^(?:npm|pnpm|yarn|cargo|gem|twine|poetry|uv)$")
_GIT_REWRITE = {"rebase", "filter-branch", "filter-repo", "replace"}
_GH_SETTINGS = {"repo", "ruleset", "secret", "variable", "label", "release", "workflow", "run", "cache", "project",
                "gist", "extension", "alias", "config", "org"}
_GH_SPEND = {"codespace", "auth", "ssh-key", "gpg-key", "attestation"}
_FIND_BAD = {"-exec", "-execdir", "-ok", "-okdir", "-delete", "-fprint", "-fprint0", "-fprintf", "-fls"}
_REDIR_W = {">", ">>", ">|", "&>", "&>>", ">&"}
_REDIR_R = {"<", "<&"}
_DATA = {"<<", "<<-", "<<<"}
# <box> 的控制檔（lead_run、herdr_drive、round_restart、team_layout、cleanup、sandbox_image 寫入），agent 不得改
CONTROL_GLOBS = ("approvals-*.jsonl", "lead-*", "*.state.json", "*.result.json", "*.task.md", "*.schema.json",
                 "*.launch.json", "team-*.layout.*", "cleanup-*", "sandbox-image")
# 每個 agent 專屬的可寫子目錄（#351）：<box>/out/<agent>/。codex 只以 --add-dir 取得這個目錄（沙箱內寫入不跳提示），
# <box> 本身與控制檔留在不可寫的位置；out 本身、out/<agent> 本身與別人的子目錄也算控制檔
OUT_DIR = "out"
_RANK = {"allow": 0, "auto": 1, "escalate": 2, "deny": 3}
_HASH = re.compile(r"[0-9a-f]{16}")


def _agent_ok(agent):
    return isinstance(agent, str) and bool(agent) and "/" not in agent and os.sep not in agent and agent not in (".", "..")


def out_dir(box, agent):
    """agent 專屬的輸出子目錄 <box>/out/<agent>（#351）。"""
    if not _agent_ok(agent):
        raise ValueError(f"不合法的 agent 名稱：{agent!r}")
    return os.path.join(box, OUT_DIR, agent)


def result_file(box, agent, h):
    """agent 這一輪的結果檔 <box>/out/<agent>/<agent>.<hash>.result.json（#351；舊位置 <box>/<agent>.<hash>.result.json 只讀相容）。"""
    return os.path.join(out_dir(box, agent), f"{agent}.{h}.result.json")


def round_hash(box, agent):
    """這一輪的任務 hash：讀工具寫的 <box>/<agent>.state.json（控制檔，agent 不能改）；讀不到或格式不對回傳 None。"""
    if not (box and isinstance(agent, str) and agent) or "/" in agent or os.sep in agent:
        return None
    try:
        with open(os.path.join(box, f"{agent}.state.json"), encoding="utf-8") as f:
            h = json.load(f).get("hash")
    except (OSError, ValueError, AttributeError):
        return None
    return h if isinstance(h, str) and _HASH.fullmatch(h) else None


def own_result(ctx, real):
    """real（已 realpath）是否正是發出提示的 agent 這一輪的結果檔 <box>/out/<agent>/<agent>.<hash>.result.json
    （#346、#348、#351）。agent 與 hash 都要由呼叫端（approvals.handle）帶入 ctx；缺任一項就沒有例外。
    舊位置 <box>/<agent>.<hash>.result.json 只由 herdr_drive 讀取相容，寫入一律當控制檔。"""
    agent, h = ctx.get("agent"), ctx.get("result_hash")
    if not (ctx.get("box") and _agent_ok(agent) and isinstance(h, str) and _HASH.fullmatch(h)):
        return False
    if real != result_file(policy._real(ctx["box"]), agent, h):
        return False
    try:   # 硬連結繞過（realpath 看不穿）：已存在且連結數大於 1 就不給例外，退回控制檔判定（#348）
        return os.stat(real).st_nlink <= 1
    except OSError:
        return True   # 還不存在：新建


def control_file(ctx, real):
    """real（已 realpath）是否為 <box> 本身或其控制檔；自己這一輪的結果檔除外。編輯提示與指令共用（#348）。"""
    if not ctx.get("box"):
        return False
    box = policy._real(ctx["box"])
    if not policy._under(real, box):
        return False
    if real == box:
        return True
    if own_result(ctx, real):
        return False
    rel = os.path.relpath(real, box).split(os.sep)
    if rel[0] == OUT_DIR:   # out 本身、out/<agent> 本身與別人的子目錄都是控制檔；只有自己子目錄內的檔案可寫（#351）
        agent = ctx.get("agent")
        if not (len(rel) > 2 and _agent_ok(agent) and rel[1] == agent):
            return True
    return any(fnmatch.fnmatch(seg, g) for seg in rel for g in CONTROL_GLOBS)


def _res(verdict, rule, reason=""):
    return {"verdict": verdict, "rule": rule, "reason": reason}


def _major(rule, detail):
    if rule in dict(NON_MAJOR):
        return _nonmajor(rule, detail)
    desc = dict(MAJOR)[rule]
    # 政策檔指引排在前面：approvals 的依據只留 120 字（#295）
    return _res("escalate", rule, f"重大清單 {rule}（政策檔 herdr-tracks/policy.default.toml 未涵蓋，依 #305 上報）："
                                  f"{detail}；{desc}；{policy.POLICY_HINT}")


def _nonmajor(rule, detail):
    """非重大的未涵蓋：拒絕（送 esc），理由開頭指向政策檔（approvals 只留 120 字，#295），並列出替代做法。"""
    return _res("deny", rule, f"未涵蓋的非重大指令已拒絕，請自行改做法（{rule}；政策檔 herdr-tracks/policy.default.toml，#305）："
                              f"{detail}；{dict(NON_MAJOR)[rule]}；{ALTERNATIVES}；仍需要就在回報指出政策檔要補哪一條規則")


def _contract(rule, detail):
    return _res("deny", rule, f"違反 contract {rule}（{dict(CONTRACT)[rule]}）：{detail}")


def _tokens(seg):
    """shell 記號（引號已去除、重新導向符號獨立成記號）；無法解析回傳 None。"""
    try:
        lx = shlex.shlex(seg, posix=True, punctuation_chars=True)
        lx.whitespace_split = True
        return list(lx)
    except ValueError:
        return None


def _write_roles(pol):
    """可寫檔的角色＝政策對 `touch` 放行的角色（預設 lead、builder、tester、supervisor、admin）。"""
    for r in pol["commands"]["allow"]:
        if r["rx"].match("touch x"):
            return set(r["roles"] or policy.ROLES)
    return set()


def _roots(pol, ctx, kinds):
    return policy._roots([p for k in kinds for p in pol["paths"][k]], ctx)


def _in(path, roots):
    return any(policy._under(path, r) for r in roots)


def _resolve(arg, cwd):
    """參數 → realpath 清單（萬用字元依實際檔案展開）；無法判定回傳 None。"""
    if re.search(r"[$`]", arg) or re.search(r"\{[^}]*,[^}]*\}", arg):
        return None
    if arg.startswith("~") and arg != "~" and not arg.startswith("~/"):
        return None
    p = os.path.expanduser(arg)
    if not os.path.isabs(p):
        if not cwd:
            return None
        p = os.path.join(cwd, p)
    hits = sorted(glob.glob(p)) if re.search(r"[*?\[]", p) else []
    return [policy._real(x) for x in (hits or [p])]


def _check_paths(pol, role, ctx, reads, writes, cwd):
    """讀寫目標的範圍判定；回傳 None（全部在範圍內）或判定結果。"""
    deny = _roots(pol, ctx, ("deny",))
    deny_w = _roots(pol, ctx, ("deny_write",))
    wroots = _roots(pol, ctx, ("write",))
    rroots = wroots + _roots(pol, ctx, ("read",))
    if writes and role not in _write_roles(pol):
        return _contract("role", f"角色 {role} 不可寫檔：{writes[0][:80]}")
    worst = None
    for mode, args in (("write", writes), ("read", reads)):
        for a in args:
            if a in ("/dev/null", "-"):
                continue
            paths = _resolve(a, cwd)
            if paths is None:
                return _major("unverifiable", f"路徑看不出實際位置（變數、~user、大括號或沒有目前目錄）：{a[:80]}")
            for p in paths:
                if _in(p, deny):
                    return _contract("deny_path", f"{a[:80]} 屬於禁止存取的位置")
                if mode == "write" and _in(p, deny_w):
                    return _contract("deny_path", f"{a[:80]} 禁止直接寫入（請在本 issue 的 worktree 修改並走 PR）")
                if mode == "write" and control_file(ctx, p):
                    return _contract("control_file", f"{a[:80]} 是 <box> 的控制檔，只由工具寫入（核准紀錄只能追加）")
                if mode == "write" and not _in(p, wroots):
                    worst = _major("outside_workspace", f"寫入 {a[:80]}：不在本 issue 的 worktree 或 <box>")
                elif mode == "read" and not _in(p, rroots):
                    worst = worst or _major("outside_read", f"讀取 {a[:80]}：不在可讀範圍")
    return worst


def _targets(toks, prog, strict=True):
    """回傳 (reads, writes, problem)：重新導向與檔案工具的讀寫目標；problem 為看不出效果的原因。"""
    reads, writes, pos = [], [], []
    i = 0
    while i < len(toks):
        t = toks[i]
        nxt = toks[i + 1] if i + 1 < len(toks) else None
        if t in ("(", ")", "<(", ">(") or t.endswith("(") or t.startswith(")"):
            return reads, writes, "子 shell 或行程替換"
        if t in _DATA:
            i += 2
            continue
        if t in _REDIR_W or t in _REDIR_R:
            if nxt is None:
                return reads, writes, "重新導向沒有目標"
            if t in (">&", "<&") and re.fullmatch(r"\d+|-", nxt):
                i += 2   # 2>&1 這類 fd 複製
                continue
            (writes if t in _REDIR_W else reads).append(nxt)
            i += 2
            continue
        if t.startswith("-") and t != "-":
            if "=" in t and "/" in t.split("=", 1)[1]:
                reads.append(t.split("=", 1)[1])
            if prog in ("cp", "mv", "ln") and t in ("-t", "--target-directory") and nxt:
                writes.append(nxt)
                i += 2
                continue
            if prog in ("cp", "mv", "ln") and t.startswith("--target-directory="):
                writes.append(t.split("=", 1)[1])
            i += 1
            continue
        if re.fullmatch(r"\d+", t) and nxt in _REDIR_W | _REDIR_R:
            i += 1   # 2> 的 fd 編號
            continue
        pos.append(t)
        i += 1
    if strict and re.search(r"://", " ".join(pos)):
        return reads, writes, "參數含網址"
    if prog == "chmod" and pos:
        pos = pos[1:]   # 權限字串
    if prog in ("cp", "ln"):
        has_t = any(x in ("-t", "--target-directory") or x.startswith("--target-directory=") for x in toks)
        if has_t:
            reads += pos
        else:
            reads += pos[:-1]
            writes += pos[-1:]
    elif prog in LOCAL_WRITE:
        writes += pos
    elif prog in ("jq", "grep", "egrep", "fgrep", "rg") and pos:
        reads += pos[1:]   # 第一個位置參數是過濾式或樣式，不是路徑
    elif prog in ("echo", "printf", "test", "true", "false", "seq", "sleep", "date", "which", "basename", "dirname",
                  "tr", "pwd"):
        pass               # 參數不是要讀的檔案
    else:
        reads += pos
    return reads, writes, None


def _foreign_repo(toks, repo):
    """gh 指令以 -R／--repo／網址指向本 issue 以外的 repo 時回傳該 repo。"""
    if not repo:
        return None
    want = repo.lower()
    for i, t in enumerate(toks):
        got = None
        if t in ("-R", "--repo") and i + 1 < len(toks):
            got = toks[i + 1]
        elif t.startswith("--repo=") or (t.startswith("-R") and len(t) > 2):
            got = t.split("=", 1)[1] if "=" in t else t[2:]
        else:
            m = re.match(r"^https?://github\.com/([^/\s]+/[^/\s#?]+)", t)
            got = m.group(1) if m else None
        if got:
            got = re.sub(r"^(?:https?://)?github\.com/", "", got).rstrip("/").lower()
            got = "/".join(got.split("/")[:2])
            if got != want:
                return got
    return None


def _gh(toks):
    sub = toks[1] if len(toks) > 1 else ""
    verb = toks[2] if len(toks) > 2 else ""
    joined = " ".join(toks)
    if verb in ("delete", "remove", "rm") or re.search(r"(?:-X\s*|--method[ =])DELETE\b", joined):
        return _major("remote_delete", f"gh {sub} {verb}")
    if sub in _GH_SPEND:
        return _major("spend_credentials", f"gh {sub}")
    if sub in _GH_SETTINGS:
        return _major("repo_settings", f"gh {sub} {verb}".strip())
    return _major("github_write", f"gh {sub} {verb}".strip())


def _program(pol, role, body, ctx):
    """依程式名稱的判定；回傳 (結果或 None, 程式名)。None＝已知本機程式，交給路徑檢查。"""
    ctoks = policy._canon_tokens(body)
    if not ctoks:
        return _major("unverifiable", "指令無法解析"), ""
    prog = os.path.basename(ctoks[0])
    raw = _tokens(body) or [""]
    if os.path.basename(raw[0]) == "env":
        return _major("unverifiable", "env 包裝會改變環境或執行其他程式"), "env"
    for r in pol["commands"]["allow"]:
        if r["roles"] is not None and role not in r["roles"] and r["rx"].match(body):
            return _contract("role", f"政策只對 {'、'.join(r['roles'])} 放行：{body[:80]}"), prog
    if prog == "git" and len(raw) > 3 and raw[1] == "-C":
        r = _git_c(pol, role, raw, ctx)
        if r:
            return r, prog
    if prog == "git":
        sub = next((t for t in ctoks[1:] if not t.startswith("-") and t not in _git_opt_values(ctoks)), "")
        if sub in _GIT_REWRITE:
            return _contract("history_rewrite", f"git {sub}"), prog
        if sub == "push":
            return _push(ctoks, ctx), prog
        if sub == "remote":
            return _major("repo_settings", "git remote"), prog
        if sub in ("clone", "submodule", "lfs", "send-email", "request-pull", "credential"):
            return _major("network" if sub != "credential" else "spend_credentials", f"git {sub}"), prog
        return _major("unverifiable", f"git {sub or '（無子命令）'} 不在政策內（git 的設定與 ref 在 <ws>/src/.git，不只影響本 worktree）"), prog
    if prog == "gh":
        return _gh(ctoks), prog
    if _PUBLISH.match(prog) and "publish" in ctoks[1:3] or prog in SPEND:
        return _major("spend_credentials", prog), prog
    if prog in SYSTEM:
        return _major("system", prog), prog
    if prog in NETWORK:
        return _major("network", prog), prog
    if prog in WRAPPERS or _INTERP.match(prog):
        return _major("unverifiable", f"{prog} 會執行其他程式或程式碼，效果看不出來"), prog
    if prog not in READ_ONLY | LOCAL_WRITE:
        return _major("unverifiable", f"{prog} 不在可判定的本機程式清單"), prog
    return None, prog


def _push(toks, ctx):
    """未涵蓋的 git push：刪除遠端 ref → remote_delete；推到預設分支或 main → push（重大）；其他寫法 → push_branch（拒絕）。"""
    i = toks.index("push")
    args = toks[i + 1:]
    if any(a in ("--delete", "-d", "--prune", "--mirror") or a.startswith(":") for a in args):
        return _major("remote_delete", "git push 刪除遠端 ref")
    defaults = {"agent", "main", "master"} | ({ctx["base"]} if ctx.get("base") else set())
    for a in args:
        dst = a.lstrip("+").split(":")[-1]
        dst = re.sub(r"^refs/heads/", "", dst)
        if dst in defaults or a in ("--all",):
            return _major("push", f"推送到 {dst}")
    return _nonmajor("push_branch", "git push 的這個寫法不在政策內")


def _git_c(pol, role, raw, ctx):
    """`git -C <dir> <其餘>`：<dir> 在本 issue 的 worktree 內時，去掉 -C、以 <dir> 為目前目錄重新交給政策判定
    （allow → 自動放行、deny → 拒絕）；其他情況回傳 None，照一般 git 規則。"""
    paths = _resolve(raw[2], None) if os.path.isabs(os.path.expanduser(raw[2])) else None
    wt = policy._real(ctx["worktree"]) if ctx.get("worktree") else None
    if not paths or len(paths) != 1 or not wt or not policy._under(paths[0], wt) or raw[3].startswith("-") \
            or raw[3] == "push":   # 推送是對外寫入，一律走重大清單 push
        return None
    rest = "git " + " ".join(shlex.quote(t) for t in raw[3:])
    v, why = policy._segment(pol, role, rest, ctx, paths[0], False)
    if v == "deny":
        return _res("deny", "policy", why)
    if v == "allow":
        return _res("auto", "local", "自動放行（#305）：git -C 指向本 issue 的 worktree，去掉 -C 後政策允許")
    return _program(pol, role, rest, ctx)[0]   # 去掉 -C 後未涵蓋：照一般規則（角色、改寫歷史、其他 git 子命令）


def _git_opt_values(toks):
    out = set()
    for i, t in enumerate(toks):
        if t in ("-C", "-c", "--git-dir", "--work-tree", "--namespace") and i + 1 < len(toks):
            out.add(toks[i + 1])
    return out


def _local(pol, role, body, ctx, cwd, policy_allowed, assigned=False):
    """本機程式的細部檢查：展開、萬用、重新導向與路徑範圍。
    policy_allowed（政策已允許）時只檢查寫入目標（重新導向與檔案工具的參數），不另外收緊讀取與網址。"""
    toks = _tokens(body)
    if not toks:
        return _major("unverifiable", "指令無法解析")
    if assigned and not policy_allowed:
        return _major("unverifiable", "指令前有環境變數設定（可改變程式行為）")
    prog = os.path.basename(toks[0])
    known = prog if prog in READ_ONLY | LOCAL_WRITE else ""
    reads, writes, problem = _targets(toks[1:], known, strict=not policy_allowed)
    if problem:
        return _major("unverifiable", problem)
    if policy_allowed:
        return _check_paths(pol, role, ctx, [], writes, cwd)
    if prog == "find" and any(t in _FIND_BAD for t in toks):
        return _major("unverifiable", "find 帶 -exec／-delete／-fprint 等動作")
    if prog == "ln" and any(t in ("-s", "--symbolic") or re.fullmatch(r"-[A-Za-z]*s[A-Za-z]*", t) for t in toks[1:]):
        return _major("unverifiable", "建立符號連結（路徑檢查看不到之後才建立的連結）")
    if prog == "cp" and any(t in ("-s", "--symbolic-link") for t in toks[1:]):
        return _major("unverifiable", "cp -s 建立符號連結")
    if prog == "ln" or (prog == "cp" and any(t in ("-l", "--link") or re.fullmatch(r"-[A-Za-z]*l[A-Za-z]*", t)
                                             for t in toks[1:])):
        writes = writes + reads   # 硬連結：之後寫新名字就是寫來源（#348），來源也照寫入目標檢查
    return _check_paths(pol, role, ctx, reads, writes, cwd) or _res(
        "auto", "local", f"自動放行（#305）：{prog} 只影響本 issue 的 worktree 或 <box>，可還原、無對外寫入")


def classify(pol, role, cmd, ctx, cwd):
    """政策判定之上的分類；見模組說明。"""
    v, why = policy.decide_command(pol, role, cmd, ctx, cwd)
    if v == "deny":
        return _res("deny", "policy", why)
    masked = policy._mask_data(cmd)
    segs, balanced = policy._scan(masked)
    worst = _res("allow", "policy", "")
    if not balanced:
        worst = _major("unverifiable", "引號不平衡、含指令展開（$( ) 或反引號）或 heredoc 未結束")
    if not segs:
        return _major("unverifiable", "空白指令")
    here = cwd
    for seg in segs:
        r = _segment(pol, role, seg, ctx, here)
        if seg.startswith("cd ") or seg == "cd":
            here = r.pop("cwd", here)
        r.pop("cwd", None)
        if _RANK[r["verdict"]] > _RANK[worst["verdict"]]:
            worst = r
        if worst["verdict"] == "deny":
            break
    return worst


def _segment(pol, role, seg, ctx, cwd):
    v, why = policy._segment(pol, role, seg, ctx, cwd, False)
    if v == "deny":
        return _res("deny", "policy", why)
    plain = policy._TOKEN_SUBST.sub("<tok>", seg)
    m = policy._ASSIGN.match(plain)
    body = plain[m.end():] if m else plain
    cd = re.match(r"^cd\s+(\S+)$", body)
    if cd:
        paths = _resolve(cd.group(1).strip("'\""), cwd)
        if not paths or len(paths) != 1:
            return _major("unverifiable", f"cd 的目標看不出實際位置：{cd.group(1)[:80]}")
        if not _in(paths[0], _roots(pol, ctx, ("write", "read"))):
            return {**_major("outside_read", f"cd 到範圍外：{cd.group(1)[:80]}"), "cwd": paths[0]}
        return {**(_res("allow", "policy") if v == "allow" else _res("auto", "local", "自動放行（#305）：cd 到工作區內")),
                "cwd": paths[0]}
    ctoks = policy._canon_tokens(body) or []
    raw = _tokens(body) or []
    if any(t in ("<(", ">(") or t.endswith("(") for t in raw):
        return _major("unverifiable", "行程替換 <( ) 或子 shell 會執行其他指令")
    if v == "allow":
        if ctoks and os.path.basename(ctoks[0]) == "gh":
            other = _foreign_repo(raw, ctx.get("repo"))
            if other:
                return _major("external_repo", f"指向 {other}，不是本 issue 的 repo")
        return _local(pol, role, body, ctx, cwd, True) or _res("allow", "policy")
    r, _prog = _program(pol, role, body, ctx)
    if r:
        return r
    return _local(pol, role, body, ctx, cwd, False, assigned=bool(m))
