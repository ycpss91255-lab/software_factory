#!/usr/bin/env python3
import fnmatch
import glob
import json
import os
import re
import shlex

import policy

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
NON_MAJOR = (
    ("unverifiable", "程式無法判定效果（變數或指令展開、子 shell、行內程式碼、直譯器與包裝程式、未知程式、未涵蓋的 git 子命令、建立符號連結、解析不出的指令）"),
    ("network", "對外連線（curl、wget、ssh、scp、rsync、套件管理器、docker…）"),
    ("github_write", "本 repo 內政策沒放行的 gh 指令（政策照舊管：用政策允許的 gh 寫法）"),
    ("outside_read", "讀取可讀範圍以外的位置，或 cd 到範圍外"),
    ("push_branch", "推送 feature 分支的其他寫法（只經 push_branch.py）"),
)
ALTERNATIVES = ("改用允許的做法：相關測試逐檔跑 python3 -I -m unittest discover -s <測試目錄> -p <檔名>；改檔用 CLI 內建編輯"
                "（codex 的 apply_patch）；commit 用 git add <paths> 加 commit_tdd.py --worktree <worktree> --message-file <ws>/.box/<檔名>（builder）或 git commit（admin）；推送用 push_branch.py --config "
                "<設定檔> --worktree <worktree>；合併 base 用 merge_base.py --worktree <worktree>（builder）；開 PR 用 open_pr.py "
                "--config <設定檔> --worktree <worktree> --title-file <標題檔> --body-file <描述檔>（builder）；送 review 用 "
                "post_review.py --pr <n> --head <審查對象的 40 位 SHA> --body-file <留言檔>（reviewer）；暫存寫到 <ws>/.box；"
                "GitHub 用政策允許的 gh 寫法")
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
_FIND_BAD = {"-exec", "-execdir", "-ok", "-okdir", "-delete", "-fprint", "-fprint0", "-fprintf", "-fls", "-files0-from"}
_FIND_LEAD_OPTS = {"-H", "-L", "-P"}
_FIND_OPT_O = re.compile(r"^-O\d+$")
_FIND_FILE_TESTS = {"-newer", "-anewer", "-cnewer", "-samefile"}
_FIND_NEWER_XY = re.compile(r"^-newer[aBcm][aBcm]$")
_FIND_NEWER_XT = re.compile(r"^-newer[aBcm]t$")
_FIND_VALUE_TESTS = {
    "-amin", "-atime", "-cmin", "-context", "-ctime", "-fstype", "-gid", "-group",
    "-ilname", "-iname", "-inum", "-ipath", "-iregex", "-iwholename", "-links", "-lname",
    "-maxdepth", "-mindepth", "-mmin", "-mtime", "-name", "-path", "-perm", "-printf",
    "-regex", "-regextype", "-size", "-type", "-uid", "-used", "-user", "-wholename", "-xtype",
}
_FIND_NOARG_TESTS = {
    "!", "(", ")", ",", "-a", "-and", "-d", "-daystart", "-depth", "-empty", "-executable", "-false",
    "-follow", "-help", "--help", "-ignore_readdir_race", "-ls", "-mount", "-noignore_readdir_race",
    "-nogroup", "-noleaf", "-not", "-nouser", "-nowarn", "-o", "-or", "-print", "-print0",
    "-prune", "-quit", "-readable", "-true", "-version", "--version", "-warn", "-writable", "-xdev",
}
_FIND_EXPANSION = re.compile(r"[$`]|\{.*(?:,|\.\.).*\}", re.S)
_REDIR_W = {">", ">>", ">|", "&>", "&>>", ">&"}
_REDIR_R = {"<", "<&"}
_DATA = {"<<", "<<-", "<<<"}
CONTROL_GLOBS = ("approvals-*.jsonl", "lead-*", "*.state.json", "*.result.json", "*.task.md", "*.schema.json",
                 "team-*.layout.*", "cleanup-*", "sandbox-image")
_RANK = {"allow": 0, "auto": 1, "escalate": 2, "deny": 3}
_HASH = re.compile(r"[0-9a-f]{16}")


def round_hash(box, agent):
    if not (box and isinstance(agent, str) and agent) or "/" in agent or os.sep in agent:
        return None
    try:
        with open(os.path.join(box, f"{agent}.state.json"), encoding="utf-8") as f:
            h = json.load(f).get("hash")
    except (OSError, ValueError, AttributeError):
        return None
    return h if isinstance(h, str) and _HASH.fullmatch(h) else None


def own_result(ctx, real, suffix="result.json"):
    agent, h = ctx.get("agent"), ctx.get("result_hash")
    if not (ctx.get("box") and isinstance(agent, str) and agent and "/" not in agent
            and os.sep not in agent and isinstance(h, str) and _HASH.fullmatch(h)):
        return False
    if real != os.path.join(policy._real(ctx["box"]), f"{agent}.{h}.{suffix}"):
        return False
    try:
        return os.stat(real).st_nlink <= 1
    except OSError:
        return True


def control_file(ctx, real):
    if not ctx.get("box"):
        return False
    box = policy._real(ctx["box"])
    if not policy._under(real, box):
        return False
    if real == box:
        return True
    if own_result(ctx, real):
        return False
    return any(fnmatch.fnmatch(seg, g) for seg in os.path.relpath(real, box).split(os.sep) for g in CONTROL_GLOBS)


def _res(verdict, rule, reason=""):
    return {"verdict": verdict, "rule": rule, "reason": reason}


def _major(rule, detail):
    if rule in dict(NON_MAJOR):
        return _nonmajor(rule, detail)
    desc = dict(MAJOR)[rule]
    return _res("escalate", rule, f"重大清單 {rule}（政策檔 herdr-tracks/policy.default.toml 未涵蓋，依 #305 上報）："
                                  f"{detail}；{desc}；{policy.POLICY_HINT}")


def _nonmajor(rule, detail):
    return _res("deny", rule, f"未涵蓋的非重大指令已拒絕，請自行改做法（{rule}；政策檔 herdr-tracks/policy.default.toml，#305）："
                              f"{detail}；{dict(NON_MAJOR)[rule]}；{ALTERNATIVES}；仍需要就在回報指出政策檔要補哪一條規則")


def _contract(rule, detail):
    return _res("deny", rule, f"違反 contract {rule}（{dict(CONTRACT)[rule]}）：{detail}")


def _tokens(seg, *, comments=True):
    try:
        lx = shlex.shlex(seg, posix=True, punctuation_chars=True)
        if not comments:
            lx.commenters = ""
        lx.whitespace_split = True
        return list(lx)
    except ValueError:
        return None


def _write_roles(pol):
    for r in pol["commands"]["allow"]:
        if r["rx"].match("touch x"):
            return set(r["roles"] or policy.ROLES)
    return set()


def _roots(pol, ctx, kinds):
    return policy._roots([p for k in kinds for p in pol["paths"][k]], ctx)


def _in(path, roots):
    return any(policy._under(path, r) for r in roots)


def _resolve(arg, cwd):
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


def _find_reads(args):
    for t in args:
        if _FIND_EXPANSION.search(t):
            return [], f"find 參數含變數或大括號展開：{t[:80]}"
    i = 0
    while i < len(args):
        t = args[i]
        if t in _FIND_LEAD_OPTS or _FIND_OPT_O.fullmatch(t):
            i += 1
        elif t == "-D":
            if i + 1 >= len(args):
                return [], "find 選項 -D 缺少參數"
            i += 2
        elif t == "--":
            i += 1
            break
        else:
            break
    reads = []
    while i < len(args):
        t = args[i]
        if (t.startswith("-") and t != "-") or t == "!":
            break
        reads.append(t)
        i += 1
    if not reads:
        reads.append(".")
    while i < len(args):
        t = args[i]
        if t in _FIND_BAD:
            return reads, "find 帶 -exec／-delete／-fprint 等動作"
        if t in _FIND_FILE_TESTS or _FIND_NEWER_XY.fullmatch(t):
            if i + 1 >= len(args):
                return reads, f"find 條件 {t[:40]} 缺少參數"
            reads.append(args[i + 1])
            i += 2
            continue
        if t in _FIND_VALUE_TESTS or _FIND_NEWER_XT.fullmatch(t):
            if i + 1 >= len(args):
                return reads, f"find 條件 {t[:40]} 缺少參數"
            i += 2
            continue
        if t in _FIND_NOARG_TESTS:
            i += 1
            continue
        return reads, f"find 含未知或未涵蓋的條件：{t[:40]}"
    return reads, None


_FIND_TOKEN = re.compile(
    r"""[();<>|&]+|(?:\\.|'[^']*'|"(?:\\.|[^"\\])*"|[^ \t\r\n();<>|&"'\\])+""",
    re.DOTALL,
)


def _find_redirects(body, toks):
    words = list(_FIND_TOKEN.finditer(body))
    if len(words) != len(toks):
        return None
    args = words[1:]
    redirects = set()
    for i, word in enumerate(args):
        raw = word.group()
        if raw in _REDIR_W | _REDIR_R | _DATA:
            redirects.add(i)
            if i and raw.startswith(("<", ">")) and args[i - 1].end() == word.start():
                if re.fullmatch("[0-9]+", args[i - 1].group()):
                    redirects.add(i - 1)
        elif raw[0] in "();<>|&":
            return None
    return redirects


def _targets(toks, prog, strict=True, redirects=frozenset(), *, explicit_redirects=False):
    reads, writes, pos, raw_args = [], [], [], []
    i = 0
    while i < len(toks):
        t = toks[i]
        nxt = toks[i + 1] if i + 1 < len(toks) else None
        if not explicit_redirects and (
                t in ("(", ")", "<(", ">(") or t.endswith("(") or t.startswith(")")):
            return reads, writes, "子 shell 或行程替換"
        if prog == "find" and i not in redirects:
            raw_args.append(t)
            i += 1
            continue
        if explicit_redirects and i not in redirects and t in _REDIR_W | _REDIR_R | _DATA:
            pos.append(t)
            i += 1
            continue
        if t in _DATA:
            i += 2
            continue
        if t in _REDIR_W or t in _REDIR_R:
            if nxt is None:
                return reads, writes, "重新導向沒有目標"
            if t in (">&", "<&") and re.fullmatch(r"\d+|-", nxt):
                i += 2
                continue
            (writes if t in _REDIR_W else reads).append(nxt)
            i += 2
            continue
        if re.fullmatch(r"\d+", t) and (prog == "find" or nxt in _REDIR_W | _REDIR_R):
            i += 1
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
        pos.append(t)
        i += 1
    if prog == "find":
        if strict and re.search(r"://", " ".join(raw_args)):
            return reads, writes, "參數含網址"
        find_reads, problem = _find_reads(raw_args)
        reads += find_reads
        return reads, writes, problem
    if strict and re.search(r"://", " ".join(pos)):
        return reads, writes, "參數含網址"
    if prog == "chmod" and pos:
        pos = pos[1:]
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
        reads += pos[1:]
    elif prog in ("echo", "printf", "test", "true", "false", "seq", "sleep", "date", "which", "basename", "dirname",
                  "tr", "pwd"):
        pass
    else:
        reads += pos
    return reads, writes, None


def _foreign_repo(toks, repo, require_repo=False):
    if not repo and not require_repo:
        return None
    want = (repo or "").lower()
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
    paths = _resolve(raw[2], None) if os.path.isabs(os.path.expanduser(raw[2])) else None
    wt = policy._real(ctx["worktree"]) if ctx.get("worktree") else None
    if not paths or len(paths) != 1 or not wt or not policy._under(paths[0], wt) or raw[3].startswith("-") \
            or raw[3] == "push":
        return None
    rest = "git " + " ".join(shlex.quote(t) for t in raw[3:])
    v, why = policy._segment(pol, role, rest, ctx, paths[0], False)
    if v == "deny":
        return _res("deny", "policy", why)
    if v == "allow":
        return _res("auto", "local", "自動放行（#305）：git -C 指向本 issue 的 worktree，去掉 -C 後政策允許")
    return _program(pol, role, rest, ctx)[0]


def _git_opt_values(toks):
    out = set()
    for i, t in enumerate(toks):
        if t in ("-C", "-c", "--git-dir", "--work-tree", "--namespace") and i + 1 < len(toks):
            out.add(toks[i + 1])
    return out


def _local(pol, role, body, ctx, cwd, policy_allowed, assigned=False):
    toks = _tokens(body)
    if not toks:
        return _major("unverifiable", "指令無法解析")
    if assigned and not policy_allowed:
        return _major("unverifiable", "指令前有環境變數設定（可改變程式行為）")
    prog = os.path.basename(toks[0])
    known = prog if prog in READ_ONLY | LOCAL_WRITE else ""
    redirects = _find_redirects(body, toks) if known == "find" else set()
    if redirects is None:
        return _major("unverifiable", "find 重新導向無法解析")
    reads, writes, problem = _targets(toks[1:], known, strict=not policy_allowed, redirects=redirects)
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
        writes = writes + reads
    return _check_paths(pol, role, ctx, reads, writes, cwd) or _res(
        "auto", "local", f"自動放行（#305）：{prog} 只影響本 issue 的 worktree 或 <box>，可還原、無對外寫入")


def _foreign_gh_env(segs, repo):
    exported = {}
    for seg in segs:
        try:
            tokens = shlex.split(seg)
        except ValueError:
            continue
        env = exported if tokens[:1] == ["export"] else exported.copy()
        for token in tokens:
            if token in ("env", "export"):
                continue
            if re.match(r"^[A-Za-z_]\w*=", token):
                key, value = token.split("=", 1)
                if key in ("GH_HOST", "GH_REPO"):
                    env[key] = value.lower()
                continue
            if os.path.basename(token) == "gh":
                host = env.get("GH_HOST")
                target = env.get("GH_REPO", "").rstrip("/")
                if host and host != "github.com":
                    return "GH_HOST"
                if target and target.removeprefix("github.com/") != (repo or "").lower():
                    return "GH_REPO"
            break
    return None


def classify(pol, role, cmd, ctx, cwd):
    cmd = policy.strip_pipefail(cmd)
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
    if balanced and ("GH_REPO" in cmd or "GH_HOST" in cmd):
        foreign = _foreign_gh_env(segs, ctx.get("repo"))
        if foreign:
            return _major("external_repo", f"{foreign} 指向本 issue 以外的 repo")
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
    names, body = policy._assignments(plain)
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
        inner = policy.shell_command(ctoks)
        if inner:
            nested = classify(pol, role, inner, ctx, cwd)
            if nested["verdict"] not in ("allow", "auto"):
                return nested
        if ctoks and os.path.basename(ctoks[0]) == "gh":
            writing = (len(ctoks) >= 3 and ctoks[1] in ("issue", "pr")
                       and ctoks[2] in ("comment", "review", "create", "edit", "close", "merge"))
            other = _foreign_repo(raw, ctx.get("repo"), require_repo=writing)
            if other:
                return _major("external_repo", f"指向 {other}，不是本 issue 的 repo")
        return _local(pol, role, body, ctx, cwd, True) or _res("allow", "policy")
    r, _prog = _program(pol, role, body, ctx)
    if r:
        return r
    return _local(pol, role, body, ctx, cwd, False, assigned=bool(names))
