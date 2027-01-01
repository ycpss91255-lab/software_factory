#!/usr/bin/env python3
__doc__ = """操作邊界政策（#161）：agent 可以做與禁止做的路徑與指令，由一份政策檔定義，hook 與預檢都以它為準。

判定結果三種：allow（明確允許）、deny（明確禁止，附理由）、uncovered（政策沒涵蓋＝視為禁止並上報，不猜）。
deny 先於 allow；複合指令（; && || | 換行）取最嚴格的一段。
這是「以指令文字判斷」的輔助防線：真正的保護在伺服器端（ruleset、merge queue、帳號權限），
重新導向與 tee 的目標只放行 <ws>/.box 與 /dev/null 等裝置（#303）；沙箱見 #154。

介面（#157 的 hook 與預檢使用）：
    pol = policy.load(path=None)                       # 預設讀 herdr-tracks/policy.default.toml
    policy.decide_path(pol, path, "read"|"write", ctx) -> (verdict, reason)
    policy.decide_command(pol, role, cmd, ctx, cwd=None, env_has_token=False) -> (verdict, reason)
    policy.summary(pol) -> 一行摘要（預檢顯示用）
ctx：{"worktree", "box", "ws", "skill", "config_dir"}，缺的鍵對應的路徑根會被略過。

命令列：policy.py check-command --role builder --cwd <路徑> [--policy 檔] [--worktree …] "<指令>"
        結束碼 0＝allow、2＝deny、3＝uncovered；理由寫到 stderr。
"""
import argparse
import fnmatch
import getopt
import glob
import itertools
import os
import re
import shlex
import subprocess
import sys
import tomllib

ROLES = ("coordinator", "admin", "lead", "supervisor", "builder", "tester", "reviewer", "researcher", "test_writer")
GO_TEST_ROLES = frozenset({"test_writer", "builder", "tester"})
TRUST_ROLES = ("init",) + ROLES
HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT = os.path.join(HERE, "..", "policy.default.toml")

POLICY_HINT = ("不要請人手動核准單一指令：改用政策允許的寫法，或在回報中指出政策檔"
               "（預設 herdr-tracks/policy.default.toml，或設定檔 [policy] file）要補哪一條規則")
_TOKEN_SUBST = re.compile(r"\$\(\s*gh\s+auth\s+token\s+--user\s+[\w.@-]+\s*\)")
_ASSIGN_PREFIX = re.compile(r"([A-Za-z_][A-Za-z_0-9]*)(\+?=)")
_ASSIGN_VALUE = re.compile(
    r"""(?:<tok>|'[^']*'|"\$[A-Za-z_][A-Za-z_0-9]*"|"""
    r""""[^"$\x60\\]*"|[^\s'"$\x60\\<>~*?{}\[\]()]*)(?:[ \t]+|$)"""
)


def _assignments(seg):
    names = []
    pos = 0
    while match := _ASSIGN_PREFIX.match(seg, pos):
        value = _ASSIGN_VALUE.match(seg, match.end())
        if match[2] == "+=" or not value:
            break
        names.append(match[1])
        pos = value.end()
    return names, seg[pos:]


_GH_RESOURCE = re.compile(r"^gh\s+(?:api|pr|issue|repo|release|run|workflow|label|gist|project|ruleset|search|"
                          r"secret|variable|cache|codespace|org|status)\b")


RULE_SCOPES = ("ws_box", "compound")


def _rules(table, kind):
    out = []
    for i, r in enumerate(table.get(kind, [])):
        if not isinstance(r, dict) or not isinstance(r.get("pattern"), str):
            raise ValueError(f"commands.{kind}[{i}] 需要字串 pattern")
        try:
            rx = re.compile(r["pattern"])
        except re.error as e:
            raise ValueError(f"commands.{kind}[{i}] 的 pattern 不是合法正規表示式：{e}")
        roles = r.get("roles")
        if roles is not None:
            bad = [x for x in roles if x not in ROLES]
            if not isinstance(roles, list) or bad:
                raise ValueError(f"commands.{kind}[{i}] 的 roles 含未知角色：{bad or roles}（可用：{', '.join(ROLES)}）")
        if kind == "deny" and not (isinstance(r.get("reason"), str) and r["reason"].strip()):
            raise ValueError(f"commands.deny[{i}] 必須有 reason（擋下時要說明原因）")
        scope = r.get("scope")
        if scope is not None and (scope not in RULE_SCOPES or (scope == "ws_box" and "path" not in rx.groupindex)):
            raise ValueError(f"commands.{kind}[{i}] 的 scope 只能是 {', '.join(RULE_SCOPES)}，ws_box 的 pattern 要有具名群組 path")
        out.append({"rx": rx, "pattern": r["pattern"], "reason": r.get("reason", ""), "roles": roles, "scope": scope})
    return out


def config_file(cfg):
    pf = (cfg.get("policy") or {}).get("file")
    return os.path.abspath(os.path.expanduser(pf)) if pf else None


COMMON_CHECKS = ["scope", "gates", "reversible", "external_writes"]
LEAD_CHECKS = {
    "strengthen_tests": COMMON_CHECKS + ["tests_only", "test_count", "assertions", "skip", "red_names", "replay"],
    "stash_builder": COMMON_CHECKS + ["worktree", "restore", "no_push"],
}


def load(path=None):
    path = path or DEFAULT
    with open(path, "rb") as f:
        try:
            raw = tomllib.load(f)
        except tomllib.TOMLDecodeError as e:
            raise ValueError(f"政策檔不是合法 TOML：{e}")
    if raw.get("version") != 1:
        raise ValueError(f"不支援的政策版本：{raw.get('version')!r}（目前只支援 1）")
    prefixes = raw.get("allowed_env_prefixes", [])
    if not isinstance(prefixes, list) or not all(isinstance(name, str) for name in prefixes):
        raise ValueError("allowed_env_prefixes 必須是字串清單")
    paths = raw.get("paths", {})
    for k in ("write", "read", "deny", "deny_write"):
        v = paths.get(k, [])
        if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
            raise ValueError(f"paths.{k} 必須是字串清單")
    trust = raw.get("trust", {})
    if not isinstance(trust, dict):
        raise ValueError("[trust] 必須是表")
    for role, pats in trust.items():
        if role not in TRUST_ROLES:
            raise ValueError(f"[trust] 含未知角色：{role}（可用：{', '.join(TRUST_ROLES)}）")
        if not isinstance(pats, list) or not all(isinstance(x, str) for x in pats):
            raise ValueError(f"[trust].{role} 必須是字串清單")
    herdr = raw.get("herdr", {})
    if not isinstance(herdr, dict):
        raise ValueError("[herdr] 必須是表")
    hcfg = {"unrestricted": [], "scoped": ["tab", "pane", "agent"], "untargeted": ["list", "current"]}
    for k in herdr:
        if k not in hcfg:
            raise ValueError(f"[herdr] 含未知的鍵：{k}（可用：{', '.join(hcfg)}）")
        if not isinstance(herdr[k], list) or not all(isinstance(x, str) for x in herdr[k]):
            raise ValueError(f"[herdr].{k} 必須是字串清單")
        hcfg[k] = list(herdr[k])
    bad = [x for x in hcfg["unrestricted"] if x not in ROLES]
    if bad:
        raise ValueError(f"[herdr].unrestricted 含未知角色：{bad}（可用：{', '.join(ROLES)}）")
    trust_rm = raw.get("trust_remove", {})
    if not isinstance(trust_rm, dict):
        raise ValueError("[trust_remove] 必須是表")
    for role, pats in trust_rm.items():
        if role not in TRUST_ROLES:
            raise ValueError(f"[trust_remove] 含未知角色：{role}（可用：{', '.join(TRUST_ROLES)}）")
        if not isinstance(pats, list) or not all(isinstance(x, str) for x in pats):
            raise ValueError(f"[trust_remove].{role} 必須是字串清單")
    cmds = raw.get("commands", {})
    rules = raw.get("lead_whitelist", {})
    if not isinstance(rules, dict):
        raise ValueError("lead_whitelist 必須是表")
    whitelist = {name: rule for name, rule in rules.items()
                 if name in LEAD_CHECKS and rule == {"script": "lead_decision.py", "checks": LEAD_CHECKS[name]}}
    return {"version": 1, "source": path, "herdr": hcfg, "lead_whitelist": whitelist,
            "allowed_env_prefixes": prefixes,
            "paths": {k: list(paths.get(k, [])) for k in ("write", "read", "deny", "deny_write")},
            "trust": {k: list(v) for k, v in trust.items()},
            "trust_remove": {k: list(v) for k, v in trust_rm.items()},
            "commands": {"deny": _rules(cmds, "deny"), "allow": _rules(cmds, "allow")}}


def summary(pol):
    p, c = pol["paths"], pol["commands"]
    return (f"路徑：可寫 {len(p['write'])}、可讀 {len(p['read'])}、禁止 {len(p['deny'])}；"
            f"指令：allow {len(c['allow'])} 條、deny {len(c['deny'])} 條")


def _tnorm(p):
    p = p.replace("\\", "/")
    while "//" in p:
        p = p.replace("//", "/")
    return p.rstrip("/") or "/"


def _seg_match(exp, target):
    es, ts = exp.split("/"), target.split("/")
    if len(es) != len(ts):
        return False
    for e, t in zip(es, ts):
        if e == "*":
            if t in ("", ".", "*"):
                return False
        elif e != t:
            return False
    return True


def _fmt(pat, ctx):
    if "{target}" in pat and "target" not in ctx and ctx.get("ws"):
        import target
        ctx = dict(ctx, target=target.path(ctx["ws"]))
    return pat.format(**ctx)


def decide_trust(pol, role, path, ctx, remove=False):
    pats = list(pol.get("trust", {}).get(role) or [])
    if remove:
        pats += list(pol.get("trust_remove", {}).get(role) or [])
    if not pats:
        return "deny", f"角色 {role} 不可寫入信任記錄（只有 init 與 lead 可以，範圍見政策檔 [trust]）"
    if ".." in path.replace("\\", "/").split("/"):
        return "deny", f"{path} 含 ..，拒絕"
    target = _tnorm(path)
    for pat in pats:
        try:
            exp = _tnorm(_fmt(pat, ctx))
        except KeyError:
            continue
        if _seg_match(exp, target):
            return "allow", ""
    return "deny", (f"角色 {role} 不可信任 {path}（範圍見政策檔 [trust]；lead 只管自己的 worktree，"
                    "路徑必須是 <ws>/worktree/<issue>/<slug> 恰好兩層；init 只信任工作區根與 src）")


def _real(p):
    return os.path.realpath(os.path.expanduser(p))


def _roots(patterns, ctx):
    out = []
    for pat in patterns:
        try:
            out.append(_real(_fmt(pat, ctx)))
        except KeyError:
            continue
    return out


def _under(path, root):
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def decide_path(pol, path, mode, ctx):
    if mode not in ("read", "write"):
        raise ValueError(f"mode 只能是 read 或 write：{mode!r}")
    real = _real(path)
    pp = pol["paths"]
    for r in _roots(pp["deny"], ctx):
        if _under(real, r):
            return "deny", f"{path} 屬於禁止存取的位置（金鑰、CLI 登入與設定檔）"
    if mode == "write":
        for r in _roots(pp["deny_write"], ctx):
            if _under(real, r):
                return "deny", (f"{path} 禁止直接寫入：main 的工作樹請在該 issue 的 worktree 修改並走 PR；"
                                "<ws>/.herdr-tracks 是 init 的設定與標記，只能由使用者經 init／guided.py 寫入（#242）")
        if any(_under(real, r) for r in _roots(pp["write"], ctx)):
            return "allow", ""
        return "uncovered", f"{path} 不在可寫範圍（只限該 issue 的 worktree 與任務暫存目錄）；請上報"
    if any(_under(real, r) for r in _roots(pp["write"] + pp["read"], ctx)):
        return "allow", ""
    return "uncovered", f"{path} 不在可讀範圍；請上報"


_ESCAPED_QUOTE = re.compile(r"'(?:[^'\\]|\\[^'])*\\'")


def _scan(cmd):
    segs, _seps, balanced = _scan_seps(cmd)
    if not balanced:
        segs += [s for s in _scan_seps(cmd, shell="sh")[0] if s not in segs]
    return [s.strip() for s in segs if s.strip()], balanced


_DOLLAR_QUOTE = re.compile(r"\$(?:\\\n)*(\$|'(?:[^'\\]|\\.)*')", re.S)


def _ambiguous_segments(cmd, shell):
    if _hash_continuations(cmd):
        return True
    q, i = None, 0
    word_start = True
    parameter_depth = 0
    while i < len(cmd):
        ch = cmd[i]
        if ch == "\\" and q != "'" and i + 1 < len(cmd):
            if cmd[i + 1] != "\n":
                word_start = False
            i += 2
            continue
        if q:
            if ch == q:
                q = None
        elif ch in "'\"":
            q = ch
        elif cmd.startswith("$$", i):
            i += 1
        elif cmd.startswith("${", i):
            parameter_depth += 1
        elif ch == "}" and parameter_depth:
            parameter_depth -= 1
        elif ch == "#" and word_start and not parameter_depth:
            end = cmd.find("\n", i)
            if end == -1:
                end = len(cmd)
            if cmd[end - 1] == "\\":
                return True
            i = end
            continue
        elif shell in ("sh", "dash") and cmd.startswith("&>", i):
            return True
        word_start = not q and ch in " \t\n;|&<>()"
        i += 1
    return False


def _scan_seps(cmd, continued=None, shell=None, *, dollar_parts=None):
    for_prefixes = dollar_parts is not None
    segs, seps, buf, q, i, subst, unclear = [], [], [], None, 0, False, False
    while i < len(cmd):
        ch = cmd[i]
        if for_prefixes and not q and ch == "$":
            if cmd.startswith(("$'", '$"'), i):
                dollar_parts.add(len(segs))
            if match := _DOLLAR_QUOTE.match(cmd, i):
                buf.append("$$" if match[1] == "$" else shlex.quote(match[1][1:-1]))
                i = match.end()
                continue
        if for_prefixes and not q and ch == "#" and (not buf or buf[-1] in " \t()<>|&"):
            i = cmd.find("\n", i)
            if i == -1:
                break
            continue
        if q is None and cmd.startswith(("<(", ">("), i):
            subst = True
        elif q not in ("'", "$'") and (cmd.startswith("$(", i) or ch == "`"):
            subst = True
        if ch == "\\" and q != "'" and i + 1 < len(cmd):
            if cmd[i + 1] != "\n" or q == "$'":
                buf.append(ch + cmd[i + 1])
            elif continued is not None:
                continued.add(len(segs))
            i += 2
            continue
        if q:
            buf.append(ch)
            if ch == q[-1]:
                q = None
        elif ch in "'\"":
            q = ch
            dollars = len(list(itertools.takewhile("$".__eq__, reversed(buf))))
            if not for_prefixes and ch == "'" and dollars % 2:
                unclear = unclear or bool(_ESCAPED_QUOTE.match(cmd, i))
                if shell not in ("sh", "dash"):
                    q = "$'"
            buf.append(ch)
        elif ch == "\n" or ch == ";":
            segs.append("".join(buf)); buf = []
            seps.append(ch)
        elif (ch == "&" and ((buf and buf[-1] in "<>") or cmd.startswith(">", i + 1))) or (ch == "|" and buf and buf[-1] == ">"):
            buf.append(ch)
        elif ch in "&|":
            segs.append("".join(buf)); buf = []
            if i + 1 < len(cmd) and cmd[i + 1] == ch:
                i += 1
                ch += ch
            seps.append(ch)
        else:
            buf.append(ch)
        i += 1
    segs.append("".join(buf))
    ambiguous = not for_prefixes and (unclear or _ambiguous_segments(cmd, shell))
    return segs, seps, q is None and not subst and not ambiguous


_HEREDOC = re.compile(
    r"""((?:[^#'"\\<\x60]|'[^']*'|"[^"\\$\x60]*")*?)"""
    r"""(("?)\$\(cat[ \t]+)?<<(-?)[ \t]*'(\w+)'([ \t][^<\n]*)?\n"""
)


def _mask_heredoc(cmd):
    header = _HEREDOC.match(cmd)
    if not header:
        return cmd
    prefix, message, quote, dash, marker, suffix = header.groups()
    _, balanced = _scan(_TOKEN_SUBST.sub("<tok>", prefix))
    if not balanced or (message and suffix):
        return cmd
    indent = r"\t*" if dash else ""
    end = re.compile(rf"^{indent}{marker}$", re.M).search(cmd, header.end())
    if not end:
        return cmd
    rest = cmd[end.end():]
    if message:
        close = re.match(r"\n[ \t]*\)", rest)
        if not close:
            return cmd
        return prefix + quote + "<msg>" + rest[close.end():]
    return prefix + " HEREDOC" + (suffix or "") + rest


def _mask_data(cmd):
    if "<<" in cmd:
        cmd = _mask_heredoc(cmd)
    return _TOKEN_SUBST.sub("<tok>", cmd)


def _split(cmd):
    return _scan(_mask_data(cmd))[0]


_PIPEFAIL = re.compile(r"^\s*set\s+-o\s+pipefail[ \t]*(?:;|&&|\n)\s*(?=\S)")
_TEST_RUN = re.compile(r"^(?:python3?(?:\s+-[IB]+)*\s+-m\s+(?:unittest|pytest)|pytest"
                       r"|python3?\s+-I\s+\S*/\.herdr-tracks/app/use/role_remote\.py)\b")
_TEST_FILTER = re.compile(r"^(?:rg|grep|tail)\b")


def strip_pipefail(cmd):
    m = _PIPEFAIL.match(cmd)
    if not m:
        return cmd
    rest = cmd[m.end():]
    segs, seps, balanced = _scan_seps(_mask_data(rest))
    segs = [x.strip() for x in segs]
    if not balanced or not all(segs) or any(x != "|" for x in seps):
        return cmd
    if not _TEST_RUN.match(_assignments(segs[0])[1]):
        return cmd
    if not all(_TEST_FILTER.match(x) for x in segs[1:]):
        return cmd
    return rest


_GH_GLOBAL = re.compile(r"^(?:-R|--repo)$|^(?:-R|--repo)=")


def _canon_tokens(seg, env_names=None):
    try:
        toks = shlex.split(seg)
    except ValueError:
        return None
    i = 0
    while i < len(toks) and (toks[i] == "env" or _ASSIGN_PREFIX.match(toks[i])):
        if env_names is not None and toks[i] != "env":
            env_names.append(_ASSIGN_PREFIX.match(toks[i])[1])
        i += 1
    toks = toks[i:]
    if toks and os.path.basename(toks[0]) == "gh":
        out, j = ["gh"], 1
        while j < len(toks) and _GH_GLOBAL.match(toks[j]):
            j += 1 if "=" in toks[j] else 2
        toks = out + toks[j:]
    return toks


def _canon(seg):
    toks = _canon_tokens(seg)
    return seg if toks is None else " ".join(toks)


def _rm_paths(body, cwd):
    try:
        toks = shlex.split(body)
    except ValueError:
        return None
    args = [t for t in toks[1:] if not t.startswith("-") or t == "-"]
    out = []
    for a in args:
        if re.search(r"[$`{]", a) or (a.startswith("~") and a != "~" and not a.startswith("~/")):
            return None
        p = os.path.expanduser(a)
        p = p if os.path.isabs(p) else os.path.join(cwd or "", p)
        out.extend(sorted(glob.glob(p)) or [p] if re.search(r"[*?\[]", p) else [p])
    return out


_HERDR_ID = re.compile(r"^w\d+:\w+$")
_HERDR_NAME = re.compile(r"^i(\d+)(?:-[\w.-]+)?$")


NO_RETURN_REASON = ("lead 與 issue team 不回傳 coordinator（#371）：完成與上報只寫到 forge（交接留言與狀態標籤），"
                    "coordinator 需要時自己查 forge；不得以 herdr 傳訊給 coordinator")


def _herdr_issue(name, code):
    scoped = re.fullmatch(r"([a-z0-9]{1,5})-i(\d+)-[a-z0-9-]+", name)
    if scoped:
        return int(scoped[2]) if scoped[1] == code else -1
    old = _HERDR_NAME.match(name)
    if old:
        return -1 if code and "-" in name else int(old[1])
    return None


def _no_coordinator_message(toks, issue, own_ids, code=None):
    if toks[1:3] == ["agent", "prompt"]:
        target = next((t for t in toks[3:] if not t.startswith("-")), None)
        if target is None:
            return None
        if not (_herdr_issue(target, code) == int(issue) or (_HERDR_ID.match(target) and target in own_ids)):
            return f"agent prompt 的對象 {target[:40]!r} 不是自己 issue 的 agent；{NO_RETURN_REASON}"
    if toks[1:3] == ["pane", "run"] and any(re.search(r"\bherdr\b", t) for t in toks[3:]):
        return f"pane run 內不得再呼叫 herdr；{NO_RETURN_REASON}"
    return None


def _tool(rel):
    import tool_paths
    return tool_paths.tool(rel)


SPACE_CONSENT = "建立 space 需使用者同意，請使用者自行在 init tab 回答"
DISPATCH_DUTY = ("只有 coordinator 角色可以派工（dispatch、expand、topic，以及無法確認不會派工的 watch），"
                 "請交由 coordinator 處理：在交接留言或上報寫明要派的 issue 編號與原因（#1150、#1152）。"
                 "監看單一 issue 請直接寫 watch --issue <編號>，不設定 HERDR_TRACKS 變數、不含 shell 展開")
_DISPATCH_TEXT = re.compile(r"coordinator\.py\W+(dispatch|expand|topic|watch)\b")


def may_change_role(command):
    text = re.sub(r"""\\\n|['"\\]""", "", command)
    return "HERDR_TRACKS" in text or re.search(r"[$`{]", text) is not None


def _single_issue_watch(segment):
    lexer = shlex.shlex(segment.replace("\\\n", ""), posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    try:
        words = list(lexer)
    except ValueError:
        return False
    start = next((i for i, (script, action) in enumerate(zip(words, words[1:]))
                  if os.path.basename(script) == "coordinator.py" and action == "watch"), None)
    if start is None:
        return False
    args = list(itertools.takewhile(lambda word: not set(word) & set("<>"), words[start + 2:]))
    return any(re.fullmatch(r"--issue=[0-9]+", word) or word == "--issue" and re.fullmatch(r"[0-9]+", value)
               for word, value in itertools.zip_longest(args, args[1:], fillvalue=""))


def dispatches(words, segment, role_uncertain=False):
    actions = {"dispatch", "expand", "topic"}
    if role_uncertain and not _single_issue_watch(segment):
        actions.add("watch")
    if words is None:
        return any(action in actions for action in _DISPATCH_TEXT.findall(segment))
    if not words or not re.fullmatch(r"python[\d.]*|coordinator\.py", os.path.basename(words[0])):
        return False
    return any(os.path.basename(script) == "coordinator.py" and action in actions
               for script, action in zip(words, words[1:]))


INVESTIGATE_DUTY = ("coordinator 不查已開工 issue 的根因，也不讀 PR 改動，請交由 lead 處理："
                    "需要進度時只讀狀態、標籤與留言（gh issue view <n> --json state,labels,comments）（#1150）")
_GH_VALUE_OPTIONS = {"-R", "--repo", "--json", "-q", "--jq", "-t", "--template", "-H", "--header", "-X", "--method",
                     "--cache", "--hostname", "-p", "--preview", "--color"}
_API_ITEM = re.compile(r"(?:^|/)repos/[^/]+/[^/]+/(issues|pulls)/([^/]+)(/files)?/?$")
_PROGRESS_PATH = (r"\.(?:state|state_reason|labels|assignees|milestone|comments|sub_issues_summary|number|title|"
                  r"created_at|updated_at|closed_at|html_url)(?:\.\w+|\[\d*\])*")
_PROGRESS_JQ = re.compile(rf"\s*{_PROGRESS_PATH}(?:\s*,\s*{_PROGRESS_PATH})*\s*")


def _started(number, ctx):
    box = ctx.get("box") or (os.path.join(ctx["ws"], ".box") if ctx.get("ws") else None)
    if not box:
        return False
    if number.isdecimal():
        return os.path.exists(os.path.join(box, f"lead-{number}.state.json"))
    return bool(glob.glob(os.path.join(glob.escape(box), "lead-*.state.json")))


def investigates(words, ctx):
    if not words or os.path.basename(words[0]) != "gh":
        return False
    args, options = [], {}
    rest = iter(words[1:])
    for word in rest:
        flag, attached, value = word.partition("=")
        if flag in _GH_VALUE_OPTIONS:
            options.setdefault(flag, []).append(value if attached else next(rest, ""))
        elif not word.startswith("-"):
            args.append(word)
    if args[:2] == ["pr", "diff"]:
        return True
    if args[:2] == ["issue", "view"]:
        fields = ",".join(options.get("--json", [])).split(",")
        if "body" not in fields and (options.get("--json") or {"-c", "--comments"}.intersection(words)):
            return False
        number = re.sub(r"^#|^https?://\S*/issues/|[?#/].*$", "", args[2]) if len(args) > 2 else ""
        return _started(number, ctx)
    if args[:1] == ["api"] and len(args) > 1:
        item = _API_ITEM.search(re.split(r"[?#]", args[1])[0])
        if item and item[1] == "issues":
            filters = options.get("-q", []) + options.get("--jq", [])
            if filters and all(_PROGRESS_JQ.fullmatch(text) for text in filters):
                return False
            return _started(item[2], ctx)
        headers = options.get("-H", []) + options.get("--header", [])
        return bool(item and (item[3] or any(re.search(r"diff|patch", header) for header in headers)))
    return False


SCRIPT_DUTY = ("coordinator 不改派工腳本，請交由 lead 派 builder 修改："
               "先在 issue 寫明現象與原因，由團隊在 worktree 修改並開 PR（#1150）")
_DISPATCH_SCRIPT = re.compile(r"/(?:herdr-tracks|herdr_tracks|\.herdr-tracks/app)/use/")


def edits_dispatch_script(path, cwd):
    full = os.path.abspath(os.path.join(cwd or "", os.path.expanduser(path)))
    return any(_DISPATCH_SCRIPT.search(candidate) for candidate in (full, _real(full)))


def shell_command(words):
    if not words:
        return None
    shell = os.path.basename(words[0])
    if shell not in {"bash", "sh", "zsh", "dash", "script"}:
        return None
    options = iter(words[1:])
    for option in options:
        if option == "--":
            break
        if option.startswith("--command="):
            return option.partition("=")[2]
        if option == "--command":
            return next(options, None)
        if shell == "script":
            match = re.match(r"^-[^-c]*c(.*)$", option, re.S)
            if match:
                return match[1] or next(options, None)
        elif option in {"-o", "+o", "-O", "+O", "--rcfile", "--init-file"}:
            next(options, None)
        elif not option.startswith(("-", "+")):
            break
        elif not option.startswith("--") and "c" in option[1:]:
            return next(options, None)
    return None


def mentions_space_creation(command):
    text = re.sub(r"\\\r?\n", "", command).lower()
    for candidate in (text, re.sub(r"""['"\\]""", "", text)):
        if "herdr" in candidate and re.search(r"\bworkspace\s+create\b", candidate):
            return True
    return False


def creates_space(words, depth=0):
    inner = shell_command(words)
    if inner and depth < 12:
        return any(creates_space(_canon_tokens(seg), depth + 1) for seg in _split(inner))
    if not words or os.path.basename(words[0]) != "herdr":
        return False
    args = words[1:]
    while args and args[0].startswith("-"):
        args = args[2 if args[0] == "--machine" else 1:]
    return args[:1] == ["workspace"] and len(args) > 1 and re.split(r"[<>]", args[1])[0] == "create"


def _prompt_args(tokens):
    args = []
    remaining = iter(tokens)
    for token in remaining:
        if token == "--wait":
            continue
        if token in ("--until", "--timeout"):
            value = next(remaining, "")
            if not value or value.startswith("-"):
                return []
        else:
            args.append(token)
    return args


def _herdr(pol, role, toks, ctx):
    cfg = pol["herdr"]
    if role in cfg["unrestricted"]:
        return None
    issue = str(ctx.get("issue") or "")
    if not issue.isdigit():
        return "deny", "herdr 指令需要 HERDR_TRACKS_ISSUE（自己的 issue 編號）才能判定範圍，沒有設定一律拒絕；請上報"
    scope = f"herdr 指令只限自己 issue（HERDR_TRACKS_ISSUE={issue}）的 tab、pane、agent"
    if len(toks) < 2 or toks[1] not in cfg["scoped"]:
        return "deny", f"{scope}；伺服器、workspace 與其他子命令只有 {'、'.join(cfg['unrestricted']) or '無'} 可用"
    if toks[1] in ("tab", "pane") and len(toks) > 2 and toks[2] == "close":
        return "deny", (f"{scope}；{toks[1]} close 只由 lead 在 PR 關閉後自動整組關閉（lead_run.py）與 coordinator 執行，agent 不自行關閉 tab 或 pane；"
                        f"要放棄 issue 請用 python3 -I {_tool('use/lead_run.py')} --config <設定檔> --issue <n> --slug <slug> --ws <ws> --cwd <cwd> --abandon \"<原因>\"，"
                        "它會記錄原因並整組關閉（只允許 PR 已關閉未合併或尚無 PR）")
    own_ids = set(ctx.get("herdr_ids") or ())
    import herdr_space
    code = herdr_space.code_for(ctx.get("ws"))
    if toks[1:3] == ["agent", "prompt"]:
        toks = toks[:3] + _prompt_args(toks[3:])
    no_return = _no_coordinator_message(toks, issue, own_ids, code)
    if no_return:
        return "deny", f"{scope}；{no_return}"
    if toks[1:3] == ["agent", "prompt"]:
        args = toks[3:]
        if len(args) != 2 or args[1].splitlines() != [args[1]]:
            return "deny", "agent prompt 須將訊息寫成單行、單一參數"
        if not re.search(r"(?<![\w/])https://(?:github\.com/[\w.-]+/[\w.-]+/(?:issues|pull)"
                         r"|gitlab\.com/(?:[\w.-]+/){2,}-/(?:issues|merge_requests))/\d+\b", args[1]):
            return "deny", "agent prompt 須附 GitHub 或 GitLab 的 issue、PR 或留言連結"
    own = foreign = 0
    for t in toks[2:]:
        if re.search(r"[$`]", t) and not re.search(r"\s", t):
            foreign += 1
            continue
        t = t.split("=", 1)[1] if t.startswith("--") and "=" in t else t
        target_issue = _herdr_issue(t, code)
        if _HERDR_ID.match(t):
            ok = t in own_ids
        elif target_issue is not None:
            ok = target_issue == int(issue)
        else:
            continue
        own, foreign = own + ok, foreign + (not ok)
    if foreign:
        return "deny", f"{scope}；這個指令含他人 issue 的 tab、pane 或 agent"
    verb = toks[2] if len(toks) > 2 else ""
    if verb not in cfg["untargeted"] and not own:
        return "deny", f"{scope}；{toks[1]} {verb} 需要明確指定自己的 tab／pane／agent（標籤 i{issue}、名稱 i{issue}-…，或自己的 pane id）"
    return None


_WALK_CAP = 5000


def _rm_protected(path, ctx):
    real = _real(path)
    hint = "；禁止直接執行 git worktree remove，請由流程透過 cleanup.py 清理"
    if ctx.get("worktree") and real == _real(ctx["worktree"]):
        return f"rm 不得指向 worktree 根{hint}"
    if os.path.basename(real) == ".git":
        return f"rm 不得刪除 .git{hint}"
    if os.path.isdir(real):
        seen = 0
        for _, dirs, files in os.walk(real):
            if ".git" in dirs or ".git" in files:
                return f"rm 不得刪除含 .git 檔的目錄（那是另一個 checkout 或 worktree）{hint}"
            seen += 1
            if seen > _WALK_CAP:
                return "目錄太大，無法確認其中沒有 .git，視為禁止；請縮小範圍"
    return None


_REDIRECT_OPS = (">", ">>", ">|", "&>", "&>>", ">&")
_DEVICES = re.compile(r"^/dev/(?:null|stdout|stderr|fd/\d+)$")
REDIRECT_BOX = "輸出請寫到 <ws>/.box（政策檔 herdr-tracks/policy.default.toml，#303）"
REDIRECT_WT = "改檔請用 CLI 內建的編輯功能（codex 為 apply_patch，claude 為 Edit）（政策檔 herdr-tracks/policy.default.toml，#303）"


def _write_targets(seg):
    lex = shlex.shlex(seg.replace("<tok>", "TOK").replace("<msg>", "MSG"), posix=False, punctuation_chars=True)
    lex.whitespace_split = True
    try:
        toks = list(lex)
    except ValueError:
        return []
    out = []
    for i, t in enumerate(toks):
        if t not in _REDIRECT_OPS:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if t == ">&" and re.match(r"^(?:\d+|-)$", nxt):
            continue
        try:
            parts = shlex.split(nxt)
        except ValueError:
            return None
        if len(parts) != 1:
            return None
        out.append(parts[0])
    words = _canon_tokens(seg)
    if words and os.path.basename(words[0]) == "tee":
        out += [w for w in words[1:] if not w.startswith("-")]
    return out


def _redirect(pol, seg, ctx, cwd):
    targets = _write_targets(seg)
    if targets is None:
        return "deny", f"{REDIRECT_BOX}：無法解析重新導向或 tee 的目標，請寫明確的路徑"
    box = ctx.get("box") or (os.path.join(ctx["ws"], ".box") if ctx.get("ws") else None)
    for t in targets:
        if _DEVICES.match(t):
            continue
        if re.search(r"[$`*?\[{]", t) or (t.startswith("~") and t != "~" and not t.startswith("~/")) or not t:
            return "deny", f"{REDIRECT_BOX}：重新導向目標含變數、萬用字元或 ~user，無法判定：{t[:60]}"
        p = os.path.expanduser(t)
        if not os.path.isabs(p):
            if not cwd:
                return "deny", f"{REDIRECT_BOX}：相對路徑的重新導向目標無法判定（沒有工作目錄）：{t[:60]}"
            p = os.path.join(cwd, p)
        v, why = decide_path(pol, p, "write", ctx)
        if v == "deny":
            return "deny", why
        if box and _under(_real(p), _real(box)):
            continue
        if ctx.get("worktree") and _under(_real(p), _real(ctx["worktree"])):
            return "deny", f"{REDIRECT_WT}：不得以 >、>> 或 tee 改寫 worktree 內的檔案 {t[:60]}；輸出記錄請寫到 <ws>/.box"
        return "deny", (f"{REDIRECT_BOX}：重新導向或 tee 的目標 {t[:60]} 不在 <ws>/.box；不寫 /tmp 等其他位置，"
                        "只看結果可接 2>&1 | tail -n <行數>")
    return None


def _in_ws_box(path, ctx, cwd):
    try:
        parts = shlex.split(path)
    except ValueError:
        return True
    if len(parts) != 1 or re.search(r"[$`*?\[{]", parts[0]) or (parts[0].startswith("~") and not parts[0].startswith("~/")):
        return True
    p = os.path.expanduser(parts[0])
    if not os.path.isabs(p):
        if not cwd:
            return True
        p = os.path.join(cwd, p)
    real = _real(p)
    box = ctx.get("box") or (os.path.join(ctx["ws"], ".box") if ctx.get("ws") else None)
    roots = [_real(r) for r in (ctx.get("worktree"), ctx.get("ws")) if r]
    if not box and not roots:
        return ".box" in real.split(os.sep)
    if box and _under(real, _real(box)):
        return True
    return any(_under(real, r) and ".box" in os.path.relpath(real, r).split(os.sep) for r in roots)


def _deny_hit(r, plain, canon, ctx, cwd):
    if r["scope"] == "compound":
        return False
    if r["scope"] is None:
        return bool(r["rx"].search(plain) or r["rx"].search(canon))
    return any(_in_ws_box(m.group("path"), ctx, cwd) for text in (plain, canon) for m in r["rx"].finditer(text))


def _interactive_git_option(option):
    return (option.startswith("--patc") and "--patch".startswith(option)
            or option.startswith("--intera") and "--interactive".startswith(option)
            or option.startswith("--e") and "--edit".startswith(option))


def _config_write(args):
    operands = []
    query = False
    for arg in args:
        if arg == "--":
            operands.extend(args)
            break
        if arg in ("--file", "-f", "--blob", "--type", "--default", "--comment"):
            next(args, None)
        elif arg.startswith("-"):
            option = arg.split("=", 1)[0]
            if re.match(r"^-[lz]*e", option) or any(flag.startswith(option) for flag in (
                "--add", "--replace-all", "--unset", "--unset-all", "--rename-section",
                "--remove-section", "--edit",
            )):
                return True
            if option.startswith("--get"):
                query = True
        else:
            operands.append(arg)
    if query or operands and operands[0] in ("get", "list"):
        return False
    return len(operands) > 1 or operands == ["edit"]


_SHELL_QUOTED = r"""(?:'[^']*'|"(?:[^"\\]|\\.)*"|\\.)"""
_GIT_TOKEN = re.compile(
    rf"""(?P<operator>[<>&|]+)|(?:{_SHELL_QUOTED}|[^\s<>&|'"\\])+""",
    re.S,
)


def _shell_expands(raw):
    unquoted = re.sub(_SHELL_QUOTED, "", raw, flags=re.S)
    if raw.startswith("~") or re.search(r"[$`]|\{.*(?:,|\.\.).*\}", unquoted):
        return True
    for match in re.finditer(_SHELL_QUOTED, raw, re.S):
        if match[0].startswith('"') and re.search(r"[$`]", re.sub(r"\\.", "", match[0], flags=re.S)):
            return True
    return False


def _git_arguments(body):
    def quoted_word(match):
        token = match[0]
        if not token.startswith('"'):
            return token
        return re.sub(r"\\.", lambda pair: pair[0][1] if pair[0][1] in "$`" else pair[0], token, flags=re.S)

    def join_lines(match):
        token = match[0]
        if token.startswith("'"):
            return token
        return re.sub(r"\\.", lambda pair: "" if pair[0] == "\\\n" else pair[0], token, flags=re.S)

    if "\\\n" in body:
        body = re.sub(_SHELL_QUOTED, join_lines, body, flags=re.S)
    words = []
    redirect = False
    expands = False
    for token in _GIT_TOKEN.finditer(body):
        if token["operator"]:
            redirect = True
        elif redirect:
            redirect = False
        else:
            raw = token[0]
            words.append(re.sub(_SHELL_QUOTED, quoted_word, raw, flags=re.S))
            expands = expands or _shell_expands(raw)
    return _canon_tokens(" ".join(words)), expands


_ADD_OPTIONS = {"-v", "--verbose", "-n", "--dry-run", "-f", "--force", "-N", "--intent-to-add"}


def _broad_add(args, cwd, worktree):
    options = True
    has_path = False
    for arg in args:
        if options and arg == "--":
            options = False
        elif options and arg.startswith("-"):
            if arg not in _ADD_OPTIONS:
                return True
        else:
            has_path = True
            if arg.startswith(":") or any(c in arg for c in "*?["):
                return True
            if not arg or arg.endswith("/") or os.path.basename(arg) in (".", ".."):
                return True
            path = os.path.join(cwd or "", arg)
            if not os.path.isabs(path) or os.path.isdir(path):
                return True
            if worktree:
                root, target = _real(worktree), _real(path)
                if target == root or not _under(target, root):
                    return True
    return not has_path


def _git_restriction(body, cwd, worktree, add_blocked):
    toks, expands = _git_arguments(body)
    if not toks:
        return None
    args = iter(toks[1:])
    for subcommand in args:
        if subcommand == "-C":
            cwd = os.path.join(cwd or "", next(args, ""))
        elif subcommand in ("-c", "--git-dir", "--work-tree", "--namespace"):
            next(args, None)
        elif not subcommand.startswith("-"):
            break
    else:
        return None
    if subcommand == "config" and _config_write(args):
        return "禁止寫入 git config"
    if subcommand == "add":
        if add_blocked:
            return "前置指令可能改變暫存路徑，請分成兩次執行，單獨執行 git add <檔案>"
        if expands or _broad_add(args, cwd, worktree):
            return "請使用 git add <檔案> 明列路徑，不得整批或互動式暫存。切換目錄請用 git -C 指定絕對路徑或以 && 串接 cd"
        return None
    if subcommand != "commit":
        return None
    commit_hint = "禁止互動式提交，請改用 git commit -m <訊息> 或 git commit -F <檔案>"
    needs_editor = True
    for arg in args:
        if arg == "--":
            break
        option = arg.split("=", 1)[0]
        if (_interactive_git_option(option) or option == "--reedit-message"
                or re.match(r"^-[asvqinobz]*[epc]", arg)):
            return commit_hint
        if arg in ("--no-edit", "--dry-run", "--short", "--porcelain", "--long"):
            needs_editor = False
        if option in ("--message", "--file", "--reuse-message") or re.match(r"^-[asvqinob]*[mFC]", arg):
            needs_editor = False
            if arg in ("--message", "--file", "--reuse-message") or re.fullmatch(r"-[asvqinob]*[mFC]", arg):
                next(args, None)
    if subcommand == "commit" and needs_editor:
        return commit_hint
    return None


_GIT_SINGLE = r"'[^']*'"
_GIT_DOUBLE = r'"(?:[^"$`\\]|\\[^\n]|\$(?="))*"'
_GIT_WRAPPER = re.compile(rf"""(?:{_GIT_SINGLE}|"[^"\\]*"|\\[^\n]|[^'"\\])+""")
_GIT_BARE = r"[\w./:@%+=,^-]|\\[^\n]|(?<=[\w^~}])~|[@^]\{(?![^}]*\.\.)[\w./:+-]*\}"
_GIT_FIXED = re.compile(rf"(?:\d*(?:>>?|<)(?:&\d)?)?(?:{_GIT_BARE}|{_GIT_SINGLE}|{_GIT_DOUBLE})*")
_GIT_VAR = r"\$(?:[A-Za-z_]\w*|\{[A-Za-z_]\w*\})"
_GIT_VALUE = rf'(?:[^"$`\\\n]|{_GIT_VAR}|\$(?="))*'
_GIT_OPTION = r"--?[A-Za-z][\w-]*="
_GIT_SCALAR = re.compile(rf'(?:{_GIT_OPTION}"|"{_GIT_OPTION}){_GIT_VALUE}"')


def _git_expansion_error(raw, word=""):
    raw = raw.strip(" \t")
    if "<msg>" not in raw and "<tok>" not in raw:
        if _GIT_FIXED.fullmatch(raw):
            return None
        if word and not word.startswith("--output=") and _GIT_SCALAR.fullmatch(raw):
            return None
    if "\\\n" in raw:
        return "git 指令不可使用續行，請寫成一行"
    if raw.endswith("$"):
        return '請用雙引號保留行尾錨點，例如 --grep="fix$"'
    if re.search(r"[*?\[]", raw):
        return '請替萬用字元樣式加上引號，例如 "*.py"'
    return 'git 參數含不安全的展開，請使用固定文字或 --format="$fmt" 等雙引號純量變數'


def _git_words(body):
    lexer = shlex.shlex(body, posix=True)
    lexer.whitespace_split = True
    lexer.commenters = ""
    start = 0
    for word in lexer:
        end = lexer.instream.tell()
        yield word, body[start:end].strip(" \t")
        start = end


def _git_plain_path(target, raw):
    return (re.fullmatch(r"[\w./@%+,:=-]+", target)
            and raw in (target, f"'{target}'", f'"{target}"'))


def _git_output(pol, role, toks, ctx, body, outer_error):
    if not toks or os.path.basename(toks[0]) != "git":
        return None
    words = _git_words(body)
    for word, _ in words:
        if word == toks[0]:
            break
    verb, verb_raw = next(words, ("", ""))
    while verb == "-C":
        _, directory_raw = next(words, ("", ""))
        outer_error = outer_error or _git_expansion_error(directory_raw)
        verb, verb_raw = next(words, ("", ""))
    if not re.fullmatch(r"[a-z-]+", verb_raw):
        return "deny", "請直接寫出 Git 子命令，不使用引號、展開或重新導向"
    if verb in ("worktree", "branch"):
        hint = "工作樹與分支請由流程透過 cleanup.py 清理"
        for arg, raw in words:
            if outer_error or _git_expansion_error(raw):
                return "deny", hint
            if verb == "worktree":
                if re.match(r"^(?:remove|prune)(?:[<>]|$)", arg):
                    return "deny", hint
                break
            if arg == "--":
                break
            if arg == "--sort":
                next(words, None)
                continue
            if re.match(r"^-[a-zA-Z]*[dD]", arg) or (arg.startswith("--d") and "--delete".startswith(arg)):
                return "deny", hint
        return None
    if verb == "stash":
        action, action_raw = next(words, (None, None))
        if action is None:
            return None
        if not re.fullmatch(r"[a-z-]+", action_raw):
            return "deny", "請直接寫出 git stash 動作，不使用引號、展開或重新導向"
        if action not in ("show", "list"):
            return None
    elif not re.match(r"^(?:diff|log|show|rev-list|blame)(?:-|$)", verb):
        return None
    if outer_error:
        return "deny", outer_error
    hint = "請指定可寫的明確路徑；搜尋樣式可用 --grep=--output=…，檔名可用 ./--output=…"
    args = list(words)
    for i, (arg, raw) in enumerate(args):
        error = _git_expansion_error(raw, arg)
        if error and not arg.startswith("--output="):
            return "deny", error
        if arg == "--output":
            target, target_raw = args[i + 1] if i + 1 < len(args) else ("", "")
            if re.match(r"^\d*(?:>|<|&>)", target_raw):
                return "deny", "輸出選項後不可緊接重新導向，請改用 --output=<路徑>"
        elif arg.startswith("--output="):
            target = arg.partition("=")[2]
            if raw in (f"'{arg}'", f'"{arg}"'):
                target_raw = target
            else:
                target_raw = raw.removeprefix("--output=")
        else:
            continue
        if not target:
            return "deny", f"git --output：{hint}"
        if not _git_plain_path(target, target_raw):
            return "deny", "git --output 請改用不含特殊字元的真實路徑"
        if target != os.path.realpath(target):
            return "deny", "git --output 只接受絕對路徑，請改用解析後的真實路徑"
        verdict, why = decide_path(pol, target, "write", ctx)
        if verdict != "allow":
            return "deny", f"{why}；{hint}"
        if ctx.get("box") and _under(_real(target), _real(ctx["box"])):
            continue
        if not any(r["rx"].match("touch x") and (r["roles"] is None or role in r["roles"])
                   for r in pol["commands"]["allow"]):
            return "deny", f"角色 {role} 只能將 git --output 寫入 .box"
    return None


def _repo_command(seg, ctx, cwd):
    root = ctx.get("repo_root") or ctx.get("worktree")
    if not cwd or not root:
        return False
    root = _real(root)
    if not _under(_real(cwd), root):
        return False
    node = re.fullmatch(r"node\s+(?:--test\s+)?([\w./-]+)", seg)
    if node:
        path = node[1]
        target = os.path.realpath(os.path.join(cwd, path))
        return (not path.startswith("-") and _under(target, root)
                and os.path.isfile(target)
                and re.fullmatch(r"(?:test[-_].+|.+[._-](?:test|spec)|test)\.[cm]?js",
                                 os.path.basename(target)) is not None)
    if not re.fullmatch(r"git\s+(?:fetch|ls-remote)(?:\s+[\w./-]+)+", seg):
        return False
    _, action, *args = seg.split()
    flags = {"-q", "--quiet"}
    if action == "fetch":
        flags.update({"-p", "--prune", "--tags", "--no-tags", "--dry-run"})
    else:
        flags.update({"-h", "--heads", "--branches", "--tags", "--refs", "--exit-code"})
    while args and args[0] in flags:
        args.pop(0)
    if not args or any(arg.startswith("-") for arg in args):
        return False
    remote = args[0]
    if not re.fullmatch(r"[\w][\w.-]*", remote):
        return False
    try:
        result = subprocess.run(["git", "remote", "get-url", remote], cwd=cwd,
                                capture_output=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0 and bool(result.stdout.strip())


def _configured_go_command():
    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    import go_runner
    try:
        return go_runner.configured_go_command()
    except (OSError, ValueError):
        return None


def _shell_expansion(body, *, allow_redirects=False):
    quote = None
    chars = iter(body)
    for ch in chars:
        if ch == quote:
            quote = None
        elif quote == "'":
            continue
        elif ch == "\\":
            next(chars, None)
        elif ch in "$`":
            return True
        elif not quote:
            if ch in "'\"":
                quote = ch
            elif ch in "{}*?[" or (not allow_redirects and ch in "<>"):
                return True
    return False


def _go_test_decision(role, names, body, cwd, worktree):
    try:
        raw_toks = shlex.split(body)
    except ValueError:
        return None
    if raw_toks[-1:] == ["2>&1"]:
        raw_toks = raw_toks[:-1]
        body = body.rstrip().removesuffix("2>&1")
    if not raw_toks:
        return None
    go_cmd = _configured_go_command()
    if raw_toks[:2] == ["go", "test"]:
        args = raw_toks[2:]
    elif go_cmd and raw_toks[:len(go_cmd)] == go_cmd:
        args = raw_toks[len(go_cmd):]
    else:
        return None
    if role not in GO_TEST_ROLES:
        return "deny", f"角色 {role} 不可執行 Go 測試或設定的 Go 包裝指令"
    if names:
        return "deny", "Go 測試與包裝指令不得帶環境變數前綴"
    if _shell_expansion(body):
        return "deny", "Go 測試與包裝指令不得使用 shell 展開，正規表示式請用單引號"
    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    import go_runner
    try:
        packages = go_runner.validate_go_test_args(args)
    except ValueError as exc:
        return "deny", str(exc)
    root = _real(worktree) if worktree else None
    if not cwd or not root or not _under(_real(cwd), root):
        return "deny", "Go 測試須在該 issue 的 worktree 內執行"
    for package in packages:
        if not _under(_real(os.path.join(cwd, package)), root):
            return "deny", f"Go 套件超出 worktree：{package}"
    return "allow", ""


_SEARCH_FLAGS = (
    "ignore-case fixed-strings line-number word-regexp line-regexp invert-match files-with-matches "
    "files-without-match only-matching count quiet with-filename no-filename text no-messages "
    "byte-offset line-buffered null null-data after-context= before-context= context= max-count= regexp= file= "
)
_READERS = {
    "grep": ("abcEFGHiIhLlnoPqrsRTUVvwxyzZA:B:C:d:D:e:f:m:", _SEARCH_FLAGS +
             "extended-regexp basic-regexp perl-regexp recursive dereference-recursive directories= "
             "include= exclude= exclude-dir= exclude-from= label= binary-files= devices= group-separator= "
             "no-group-separator initial-tab no-ignore-case binary silent unix-byte-offsets color? colour?"),
    "rg": (".0abcFhHiIlLnNoPpqsSuUVvwxzA:B:C:d:e:E:f:g:G:j:m:M:r:T:t:", _SEARCH_FLAGS +
           "no-ignore-files ignore-files ignore-dot ignore-exclude ignore-global ignore-parent ignore-vcs "
           "ignore ignore-file-case-insensitive no-ignore-file-case-insensitive ignore-messages no-ignore-messages "
           "one-file-system stop-on-nonmatch glob-case-insensitive no-pre no-crlf no-auto-hybrid-regex "
           "pcre2-unicode unicode auto-hybrid-regex binary require-git messages pre-glob= hyperlink-format= "
           "maxdepth= no-binary no-one-file-system no-include-zero no-trim no-column no-byte-offset no-stats "
           "no-json no-text no-multiline no-multiline-dotall no-fixed-strings no-invert-match no-search-zip "
           "no-encoding no-block-buffered no-line-buffered no-max-columns-preview no-sort-files "
           "no-glob-case-insensitive glob-not= max-bytes= pcre2-version generate= "
           "hidden files no-ignore no-heading heading smart-case follow pcre2 glob= iglob= type= type-not= "
           "max-depth= ignore-file= replace= color= stats trim column case-sensitive no-line-number multiline "
           "multiline-dotall crlf no-ignore-vcs no-ignore-parent unrestricted count-matches include-zero json "
           "vimgrep passthru sort= sortr= colors= max-columns= max-filesize= threads= encoding= engine= type-add= "
           "type-clear= path-separator= field-match-separator= field-context-separator= context-separator= "
           "no-config type-list no-hidden no-follow no-ignore-dot no-ignore-global no-ignore-exclude no-unicode "
           "no-require-git no-mmap mmap debug trace block-buffered pretty max-columns-preview search-zip "
           "sort-files no-filename no-context-separator no-pcre2-unicode regex-size-limit= dfa-size-limit="),
    "cat": ("AbEenstTuv", "show-all number-nonblank show-ends number squeeze-blank show-tabs show-nonprinting"),
    "head": ("qvzc:n:", "bytes= lines= quiet silent verbose zero-terminated"),
    "tail": ("fFqvzc:n:s:", "bytes= lines= follow? pid= retry quiet silent verbose zero-terminated sleep-interval= "
             "max-unchanged-stats= use-polling debug"),
    "wc": ("clLmw", "bytes chars lines max-line-length words files0-from= total= debug"),
    "uniq": ("cdDiuzf:s:w:", "count repeated ignore-case unique zero-terminated skip-fields= skip-chars= "
             "check-chars= all-repeated? group?"),
    "sort": ("bcCdfghimMnRrsuVzk:o:S:t:T:", "field-separator= key= numeric-sort reverse unique stable "
             "version-sort human-numeric-sort month-sort general-numeric-sort random-sort check? check-silent "
             "dictionary-order ignore-case ignore-leading-blanks ignore-nonprinting debug merge batch-size= "
             "files0-from= random-source= parallel= buffer-size= temporary-directory= output= sort= zero-terminated"),
    "ls": ("aAbBcCdDfFgGhHikLlmNnopqQrRsStuUvWxXZ1I:w:T:", "all almost-all directory human-readable "
           "full-time hyperlink? width= tabsize= no-group numeric-uid-gid author inode size context quoting-style= "
           "hide-control-chars ignore-backups file-type indicator-style= dereference-command-line block-size= "
           "si kibibytes zero dired literal escape quote-name show-control-chars dereference "
           "dereference-command-line-symlink-to-dir "
           "recursive reverse ignore= hide= color? format= sort= time= time-style= group-directories-first classify?"),
    "stat": ("Lftc:", "dereference file-system format= printf= terse cached="),
    "file": ("bcdEhikLlNnprSsvzZ0f:F:m:e:P:", "brief mime mime-type mime-encoding files-from= magic-file= "
             "extension apple exclude-quiet= keep-going no-buffer no-pad print0 raw uncompress uncompress-noreport "
             "no-sandbox special-files checking-printout debug "
             "separator= exclude= parameter= dereference no-dereference preserve-date"),
    "date": ("RuId:f:r:", "date= file= reference= iso-8601? rfc-email rfc-3339= utc uct universal debug"),
    "tree": ("adflxDFpugsiACnrtvJSQhL:I:P:o:", "gitfile= gitignore filelimit= dirsfirst depthfirst "
             "noreport prune sort= charset= matchdirs ignore-case fromfile"),
    "diff": ("abBcdEeHilnNPpqrsTtuwyZC:D:F:I:L:S:U:W:x:X:", "recursive brief paginate unified? context? exclude= "
             "width= left-column normal report-identical-files show-c-function expand-tabs tabsize= initial-tab "
             "suppress-blank-empty minimal horizon-lines= speed-large-files ignore-tab-expansion "
             "ignore-trailing-space strip-trailing-cr text suppress-common-lines ed rcs show-function-line= "
             "unidirectional-new-file ignore-file-name-case no-ignore-file-name-case starting-file= ifdef= "
             "changed-group-format= unchanged-group-format= old-group-format= new-group-format= line-format= "
             "old-line-format= new-line-format= unchanged-line-format= "
             "exclude-from= ignore-matching-lines= label= ignore-case ignore-all-space ignore-space-change "
             "ignore-blank-lines no-dereference new-file from-file= to-file= side-by-side color?"),
    "sed": ("Enrsuzf:e:", "quiet silent regexp-extended file= expression= separate unbuffered null-data"),
}
_FILE_OPTIONS = {
    "grep": "-f --file --exclude-from", "rg": "-f --file --ignore-file", "sed": "-f --file",
    "file": "-f -m --files-from --magic-file", "date": "-f -r --file --reference",
    "diff": "-X --exclude-from --from-file --to-file", "tree": "--gitfile",
    "sort": "--files0-from --random-source", "wc": "--files0-from",
}


_FILENAME_LISTS = {
    "sort": ("--files0-from",),
    "wc": ("--files0-from",),
    "file": ("--files-from", "-f"),
    "tree": ("--fromfile",),
}
_UNKNOWN_LIST = "無法確認檔名清單中的讀取目標"


def _conservative_targets(cmd, args, pending):
    candidates = set(args)
    for arg in args:
        if cmd == "file" and ":" in arg:
            candidates.update(arg.partition("=")[2].split(":") if "=" in arg else arg.split(":"))
        if not arg.startswith("-"):
            continue
        if arg.startswith("--"):
            name = arg.partition("=")[0]
            if name != "--" and any(option.startswith(name) for option in _FILENAME_LISTS.get(cmd, ())):
                pending.append(_UNKNOWN_LIST)
            programs = {"rg": ("--pre", "--hostname-bin"), "sort": ("--compress-program",)}
            if name != "--" and any(option.startswith(name) for option in programs.get(cmd, ())):
                raise getopt.GetoptError("無法確認外部程式的讀取目標")
        if "=" in arg:
            candidates.add(arg.partition("=")[2])
        if arg.startswith("--"):
            continue
        if cmd == "file" and "f" in arg[1:]:
            pending.append(_UNKNOWN_LIST)
        for index, flag in enumerate(arg[1:-1], 2):
            if index > 128:
                raise getopt.GetoptError("無法判定過長的選項組合")
            value = arg[index:]
            candidates.add(value)
            if cmd == "file" and flag == "m":
                candidates.update(value.split(":"))
            if not flag.isalnum():
                break
    recursive = cmd in ("diff", "grep", "ls", "rg", "tree")
    if recursive and not any(not arg.startswith("-") for arg in args):
        candidates.add(".")
    return [], sorted(candidates), recursive, recursive


def _reader_targets(cmd, args, pending, patterns):
    short, long = _READERS[cmd]
    if cmd in ("diff", "grep"):
        short += "0123456789"
    flags = long.split() + ["help", "version"]
    normalized = []
    for arg in args:
        if cmd == "date" and re.fullmatch(r"-[uR]*I(?:date|hours|minutes|seconds|ns)", arg):
            arg = arg[:arg.index("I") + 1]
        if arg.startswith("--") and arg[2:].partition("=")[0] + "?" in flags:
            arg = arg.partition("=")[0]
        if cmd in ("head", "tail", "grep") and re.fullmatch(r"-\d+", arg):
            arg = ("-C" if cmd == "grep" else "-n") + arg[1:]
        normalized.append(arg)
    try:
        options, paths = getopt.gnu_getopt(normalized, short, [flag.rstrip("?") for flag in flags])
    except getopt.GetoptError:
        return _conservative_targets(cmd, args, pending)
    recursive = cmd in ("rg", "tree")
    follow = cmd == "diff"
    pattern = cmd in ("grep", "rg", "sed")
    inputs = []
    for option, value in options:
        if option in _FILENAME_LISTS.get(cmd, ()):
            pending.append(_UNKNOWN_LIST)
        if cmd == "diff" and option == "--no-dereference":
            follow = False
        if (cmd, option) in {("ls", "-L"), ("ls", "--dereference"),
                             ("grep", "-R"), ("grep", "--dereference-recursive"),
                             ("rg", "-L"), ("rg", "--follow"), ("tree", "-l")}:
            follow = True
        if option in _FILE_OPTIONS.get(cmd, "").split():
            inputs.extend(value.split(":") if cmd == "file" and option in ("-m", "--magic-file") else [value])
        if option in ("-e", "--regexp", "--expression", "-f", "--file", "--files"):
            pattern = False
        if option in ("--recursive", "--dereference-recursive") or (cmd, option) in {
            ("grep", "-r"), ("grep", "-R"), ("diff", "-r"), ("ls", "-R")
        }:
            recursive = True
        if cmd == "grep" and option in ("-d", "--directories") and "recurse".startswith(value):
            recursive = True
    if pattern and paths:
        expression = paths.pop(0)
        if re.search(r"\{[^{}]*(?:,|\.\.)[^{}]*\}", expression):
            pending.append("搜尋樣式展開可能增加讀取目標")
        if glob.has_magic(expression):
            patterns.append(expression)
    if cmd == "date":
        paths = [path for path in paths if not path.startswith("+")]
    return inputs, paths or (["."] if recursive else []), recursive, follow


def _unsafe_links(directory, roots, recursive):
    pending = [directory]
    seen = set()
    try:
        while pending:
            current = pending.pop()
            if current in seen:
                continue
            seen.add(current)
            with os.scandir(current) as entries:
                for entry in entries:
                    target = entry.path
                    if entry.is_symlink():
                        target = _real(target)
                        if any(_under(target, root) or _under(root, target) for root in roots):
                            return True
                    if recursive and entry.is_dir():
                        pending.append(target)
    except OSError:
        return True
    return False


_GIT_READ_OPTIONS = {
    "diff": ("O", "GSI", "BCMU"),
    "blame": ("S", "L", "MC"),
    "grep": ("fO", "ABCem", ""),
}
_GIT_BLOCKED_LONG = ("--no-index", "--contents", "--ext-diff", "--output", "--open-files-in-pager")
_GIT_GREP_VALUES = ("--after-context", "--before-context", "--context", "--max-count",
                    "--max-depth", "--threads")
_GIT_DIFF_TEXT = frozenset((
    "--ignore-matching-lines", "--anchored", "--line-prefix", "--src-prefix", "--dst-prefix",
    "--word-diff-regex",
))


def _git_checked_operands(verb, args):
    blocked, required, optional = _GIT_READ_OPTIONS[verb]
    targets = []
    positions = set()
    pattern = verb == "grep"
    tokens = enumerate(args)
    for position, arg in tokens:
        if arg == "--":
            if pattern:
                next(tokens, None)
            for position, arg in tokens:
                positions.add(position)
                targets.append(arg)
            break
        if arg.startswith("--"):
            name, equal, value = arg.partition("=")
            if any(option.startswith(name) for option in _GIT_BLOCKED_LONG):
                return None, positions
            if verb == "diff" and name in _GIT_DIFF_TEXT:
                if not equal:
                    next(tokens, None)
                continue
            if equal:
                targets.append(value)
            elif verb == "grep" and name in _GIT_GREP_VALUES:
                targets.append(next(tokens, (0, ""))[1])
        elif arg.startswith("-") and arg != "-":
            for index, flag in enumerate(arg[1:], 2):
                if flag in blocked:
                    return None, positions
                if flag in required or flag in optional:
                    if (verb == "diff" and flag in "GSI") or (verb == "grep" and flag == "e"):
                        pattern = False
                        if index == len(arg):
                            next(tokens, None)
                    else:
                        targets.append(arg[index:] or (next(tokens, (0, ""))[1] if flag in required else ""))
                    break
                if verb == "diff" and arg[index:index + 1] in ("/", ".", "~"):
                    targets.append(arg[index:])
                    break
        elif pattern:
            pattern = False
            continue
        else:
            positions.add(position)
        targets.append(arg)
    return targets, positions


def _glob_candidates(word, base, roots):
    base = base or ""
    prefix = os.path.dirname(re.split(r"[*?\[]", word, maxsplit=1)[0]).translate(_READ_RESTORE)
    directory = _real(os.path.join(base, prefix))
    if any(_under(directory, root) for root in roots):
        return None
    found = ["/" if word.startswith("/") else ""]
    for part in _READ_BRACKET.sub("?", word).split("/"):
        if not glob.has_magic(part):
            found = [os.path.join(parent, part.translate(_READ_RESTORE)) for parent in found]
            continue
        match = re.compile(fnmatch.translate(part.translate(_READ_GLOB))).match
        dots = (".", "..") if part.startswith(".") else ()
        matched = []
        for parent in found:
            try:
                names = os.listdir(os.path.join(base, parent) or ".")
            except OSError:
                continue
            matched.extend(os.path.join(parent, name) for name in (*names, *dots) if match(name))
        found = matched
    found.append(word.translate(_READ_RESTORE))
    return [path for path in found if os.path.lexists(os.path.join(base, path))]


_GLOB_DENIED = "萬用字元的搜尋目錄在禁止存取的位置"


def _git_read_guard(pol, args, ctx, cwd, words):
    shell_cwd = cwd
    while args[:1] == ["-C"] and len(args) >= 2:
        cwd = os.path.join(cwd or "", args[1])
        args = args[2:]
    if not args or args[0] not in _GIT_READ_OPTIONS:
        return None
    verb, *operands = args
    roots = _roots(pol["paths"]["deny"], ctx)
    expanded = []
    targets, positions = _git_checked_operands(verb, operands)
    for position, (word, _) in enumerate(words, len(operands) - len(words)):
        fixed_refs = re.sub(r"[@^]\{(?![^}]*\.\.)[\w./:+-]*\}", "", word)
        magic = glob.has_magic(word)
        if re.search(r"[$\x60{}]", fixed_refs):
            return "deny", "Git 讀取參數含無法確認的展開"
        if not magic:
            continue
        if not shell_cwd and not os.path.isabs(word):
            return "deny", "無法判定讀取目標的工作目錄"
        if position not in positions:
            if _glob_candidates(word, shell_cwd, roots) != []:
                return "deny", "Git 搜尋樣式或選項會展開成檔名，請替樣式加上引號"
            continue
        for base in {shell_cwd, cwd}:
            matches = _glob_candidates(word, base, roots)
            if matches is None:
                return "deny", _GLOB_DENIED
            if "--" not in operands[:position] and any(match.startswith("-") for match in matches):
                return "deny", "萬用字元匹配的檔名會被當成 Git 選項"
            expanded.extend(matches)
    if targets is None:
        return "deny", "Git 選項可存取外部檔案或執行外部程式"
    for target in targets + expanded:
        path = os.path.join(cwd or "", target)
        if not target or not os.path.exists(path):
            continue
        real = _real(path)
        if any(_under(real, root) or _under(root, real) for root in roots):
            return "deny", "Git 讀取範圍含禁止存取的位置"
    return None


_READ_LITERAL = str.maketrans("$\x60{}*?[]~", "\x02\x03\x04\x05\x06\x07\x08\x0b\x0e")
_READ_RESTORE = {value: chr(key) for key, value in _READ_LITERAL.items()}
_READ_GLOB = {key: glob.escape(value) for key, value in _READ_RESTORE.items()}
_READ_BRACKET = re.compile(r"\[[!^]?\]?(?:\[[:.=][^\[\]/]*[:.=]\]|[^\]/])*\]")
_READ_EXPANSION = re.compile(r"(?:\\\n)*[A-Za-z0-9_{(@*#?$!-]")
_READ_DOLLAR_QUOTE = re.compile(r"""(?:\\\n)*['"]""")


def _read_words(body, outer_error):
    words = []
    word = []
    raw = []
    quote = None
    ansi = False
    i = 0
    while i < len(body):
        char = body[i]
        if not quote and char == "#" and not raw:
            i = body.find("\n", i)
            if i < 0:
                break
            continue
        if not quote and char in " \t\n<>":
            if raw:
                words.append(("".join(word), "".join(raw)))
                word.clear()
                raw.clear()
            if char == "\n":
                words.append((char, None))
                i += 1
            elif char in "<>":
                end = i + 1
                while end < len(body) and body[end] in "<>":
                    end += 1
                words.append((body[i:end], None))
                i = end
            else:
                i += 1
            continue
        i += 1
        if char in "'\"" and (not quote or quote == char):
            ansi = not quote and char == "'" and word[-1:] == ["$"]
            quote = None if quote else char
            raw.append(char)
            continue
        escaped = char == "\\" and (quote != "'" or ansi)
        if escaped:
            if i == len(body):
                return None
            if body[i] == "\n":
                i += 1
                continue
            if not quote or ansi or body[i] in '"\\$\x60':
                raw.append(char)
                char = body[i]
                i += 1
            else:
                escaped = False
        literal = escaped or (quote and not outer_error and (quote == "'" or char not in "$\x60"))
        if not literal and char == "$":
            home = re.match(r"HOME(?!\w)|\{HOME\}", body[i:])
            if home:
                i += len(home[0])
                raw.append("x")
                word.append(os.path.expanduser("~").translate(_READ_LITERAL))
                continue
            literal = not (_READ_EXPANSION.match(body, i) or not quote and _READ_DOLLAR_QUOTE.match(body, i))
        if not literal and char == "~" and not raw and (i == len(body) or body[i] in "/ \t\n<>"):
            raw.append("x")
            word.append(os.path.expanduser("~").translate(_READ_LITERAL))
            continue
        raw.append(char)
        word.append(char.translate(_READ_LITERAL) if literal else char)
    if quote:
        return None
    if raw:
        words.append(("".join(word), "".join(raw)))
    return words


def _read_guard(pol, words, ctx, cwd):
    if ("\n", None) in words:
        start = 0
        for index, token in enumerate(words):
            if token == ("\n", None):
                denied = _read_guard(pol, words[start:index], ctx, cwd)
                if denied:
                    return denied
                start = index + 1
        words = words[start:]
    args, inputs, git_words = [], [], []
    tokens = iter(words)
    for word, raw in tokens:
        if raw is None:
            if word in ("<", "<>"):
                inputs.append(next(tokens, ("", None))[0])
            elif word in ("<<", "<<<"):
                next(tokens, None)
            continue
        args.append(word)
        git_words.append((word, raw))
    cmd = args.pop(0) if args else ""
    recursive = False
    follow = False
    paths = []
    patterns = []
    if cmd == "git":
        denied = _git_read_guard(pol, [arg.translate(_READ_RESTORE) for arg in args], ctx, cwd, git_words)
        if denied:
            return denied
    elif cmd in _READERS:
        try:
            files, paths, recursive, follow = _reader_targets(cmd, args, ctx["pending_reads"], patterns)
        except getopt.GetoptError:
            return "deny", "無法解析選項與讀取目標"
        inputs.extend(files)
    elif re.search(r"[$\x60{}*?\[]", cmd):
        paths = args
        recursive = True
        ctx["pending_reads"].append("指令名稱含無法判定的展開")
    if not inputs and not paths and not patterns:
        return None
    roots = _roots(pol["paths"]["deny"], ctx)
    for target in inputs + paths + patterns:
        path = target
        if not path or re.search(r"[$\x60{]|^~(?!/|$)", path):
            ctx["pending_reads"].append("讀取目標含無法判定的展開")
            continue
        path = os.path.expanduser(path)
        if not cwd and not os.path.isabs(path):
            return "deny", "無法判定讀取目標的工作目錄"
        if glob.has_magic(path):
            matches = _glob_candidates(path, cwd, roots)
            if matches is None:
                return "deny", _GLOB_DENIED
        else:
            matches = [path.translate(_READ_RESTORE)]
        for match in matches:
            real = _real(os.path.join(cwd or "", match))
            if any(_under(real, root) or recursive and _under(root, real) for root in roots):
                return "deny", "讀取範圍含禁止存取的位置（金鑰、CLI 登入與設定檔）"
            if follow and os.path.isdir(real) and _unsafe_links(real, roots, recursive):
                return "deny", "跟隨連結時命中禁止位置或無法確認目標"
    return None


def _apply_pending_reads(result, pending):
    if result[0] == "allow" and pending:
        return "deny", pending[0]
    return result


def _unittest_suite(args):
    discover = bool(args) and args[0].lower() == "discover"
    parser = argparse.ArgumentParser(add_help=False, exit_on_error=False)
    for flag, long in (("-q", "--quiet"), ("-v", "--verbose"), ("-f", "--failfast"),
                       ("-b", "--buffer"), ("-c", "--catch")):
        parser.add_argument(flag, long, action="store_true")
    parser.add_argument("--locals", action="store_true")
    parser.add_argument("-k")
    parser.add_argument("--durations")
    if discover:
        for flag, name in (("-s", "start-directory"), ("-p", "pattern"), ("-t", "top-level-directory")):
            dest = name.split("-")[0]
            parser.add_argument(flag, "--" + name, dest=dest)
            parser.add_argument(dest, nargs="?", default=argparse.SUPPRESS)
        args = args[1:]
    else:
        parser.add_argument("targets", nargs="*")
    try:
        opts, extra = parser.parse_known_args(args)
    except argparse.ArgumentError:
        return True
    if extra:
        return True
    if not discover:
        return not opts.targets
    return not opts.pattern or any(c in opts.pattern for c in "*?[")


def _pytest_parser():
    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False, exit_on_error=False)
    for flag in (
        "-q", "-v", "-x", "-s", "-l", "--quiet", "--verbose", "--collect-only", "--co",
        "--disable-warnings", "--lf", "--last-failed", "--ff", "--failed-first", "--exitfirst",
        "--showlocals", "--strict-markers", "--no-header", "--no-summary", "--cache-clear",
        "--strict", "--strict-config", "--nf", "--new-first", "--sw", "--stepwise",
        "--sw-skip", "--stepwise-skip", "--sw-reset", "--stepwise-reset", "--full-trace",
        "--pdb", "--trace", "--setup-show", "--setup-only", "--setup-plan", "--noconftest",
        "--keep-duplicates", "--runxfail", "--collect-in-virtualenv", "--continue-on-collection-errors",
        "--doctest-modules", "--doctest-ignore-import-errors", "--doctest-continue-on-failure",
        "--trace-config", "--no-showlocals", "--xfail-tb", "--no-fold-skipped", "--force-short-summary",
        "--disable-plugin-autoload",
    ):
        parser.add_argument(flag, action="store_true")
    for option in (
        "-k", "-m", "-c", "-p", "-n", "-r", "-W", "--ignore", "--ignore-glob", "--deselect",
        "--maxfail", "--rootdir", "--confcutdir", "--basetemp", "--junitxml", "--junit-xml",
        "--durations", "--tb", "--capture", "--log-file", "--color", "--import-mode",
        "--log-level", "--log-cli-level", "--log-file-level", "--log-file-mode", "--log-auto-indent",
        "--log-disable", "--durations-min", "--verbosity", "--show-capture", "--code-highlight",
        "--max-warnings", "--report-chars", "--lfnf", "--last-failed-no-failures", "--junit-prefix",
        "--junitprefix", "--pdbcls", "--doctest-report", "--doctest-glob", "--assert", "--config-file",
        *(f"--log{channel}-{field}" for channel in ("", "-cli", "-file") for field in ("format", "date-format")),
    ):
        parser.add_argument(option)
    parser.add_argument("-o", "--override-ini", action="append", default=[])
    return parser


_PYTEST_PARSER = _pytest_parser()


def _pytest_suite(args):
    if any(arg.startswith("@") for arg in args):
        return True
    try:
        opts, remaining = _PYTEST_PARSER.parse_known_args(args)
    except argparse.ArgumentError:
        return True
    if any(value.partition("=")[0].strip() == "addopts" for value in opts.override_ini):
        return True
    targets = []
    tokens = iter(remaining)
    for token in tokens:
        if token == "--":
            targets.extend(tokens)
            break
        if not re.match(r"^--[^=\s]+=", token):
            targets.append(token)
    return not targets or any(not re.fullmatch(r"(?!-)[^*?\[]+\.py(?:::.+)?", t) for t in targets)


_SUITE_TOKEN = re.compile(
    r"""(?P<redirect>&>>?|\d*(?:<<<|<<-?|<>|<&|>>|>&|>\||[<>]))"""
    r"""|(?:[^ \t\n<>&'"\\]|\\.|'[^']*'|"(?:[^"\\]|\\.)*")+""", re.S)


def _suite_words(body):
    tokens = iter(_SUITE_TOKEN.finditer(body))
    words = []
    for token in tokens:
        if token["redirect"]:
            next(tokens, None)
        elif token[0] != "HEREDOC":
            words.append(token[0])
    return _canon_tokens(" ".join(words))


_REMOVE_COMMENT = "請移除註解後再執行相關的單一測試檔，完整測試由最後把關執行。"
_BLOCKED_RUNNERS = {"test-all", "py.test", "nose", "nose2", "nosetests", "tox", "nox", "coverage"}


def _blocked_runner(path):
    directory, name = os.path.split(os.path.normpath(path))
    return name in _BLOCKED_RUNNERS or (
        name == "__main__.py" and os.path.basename(directory) in {"unittest", "pytest"}
    )


def _unknown_runner(words, body):
    if "<" in body or ">" in body or "HEREDOC" in body:
        words = _suite_words(body)
    if not words:
        return False
    names = [words[0]]
    if re.fullmatch(r"(?:ba|da|z)?sh|python[\d.]*", os.path.basename(words[0])):
        for i, arg in enumerate(words[1:], 1):
            if re.fullmatch(r"-\w*c", arg):
                break
            if arg == "-m":
                names.extend(words[i + 1:i + 2])
                break
            if re.search(r"[$`]", arg) or not arg.startswith("-"):
                names.append(arg)
                break
    return any(re.search(r"[$`]", name) for name in names)


def _local_suite(words, body, pytest_addopts):
    if "<" in body or ">" in body or "HEREDOC" in body:
        words = _suite_words(body)
    if not words:
        return False
    program, args = os.path.basename(words[0]), words[1:]
    if _blocked_runner(words[0]):
        return True
    if program in {"bash", "sh", "dash", "zsh"} or re.fullmatch(r"python[\d.]*", program):
        for i, arg in enumerate(args):
            if arg == "-c":
                return False
            if arg == "-m":
                if i + 1 >= len(args):
                    return False
                module = args[i + 1]
                program, args = module.partition(".")[0], args[i + 2:]
                if program in _BLOCKED_RUNNERS or module.split(".")[:2] == ["py", "test"]:
                    return True
                break
            if not arg.startswith("-"):
                return _blocked_runner(arg)
        else:
            return False
    if program not in {"pytest", "unittest"}:
        return False
    if _shell_expansion(body, allow_redirects=True):
        return True
    if program == "pytest":
        return pytest_addopts or _pytest_suite(args)
    return _unittest_suite(args)


REMOTE_TEST_ROLES = frozenset({"builder", "tester", "test_writer", "reviewer", "researcher"})


def _remote_test_configured():
    config = os.environ.get("HERDR_TRACKS_CONFIG")
    if not config:
        return False
    try:
        with open(config, "rb") as stream:
            return tomllib.load(stream).get("remote_test") is not None
    except (OSError, ValueError):
        return False


def _test_arguments(words):
    program, args = os.path.basename(words[0]), words[1:]
    if re.fullmatch(r"python[\d.]*", program):
        while args and not (module := re.fullmatch(r"-[bBdEiIOPqRsSuvx]*m(.*)", args[0])):
            if not args[0].startswith("-") or args[0] == "-c":
                return None
            args = args[2 if args[0] in ("-X", "-W") else 1:]
        args = [*filter(None, [module[1]]), *args[1:]] if args else []
        if not args:
            return None
        program, args = args[0].partition(".")[0], args[1:]
    return (program, args) if program in ("unittest", "pytest") else None


def _module_file(name, cwd):
    if name.endswith(".py"):
        return name
    parts = name.split(".")
    for end in range(len(parts), 0, -1):
        path = os.path.join(*parts[:end]) + ".py"
        if os.path.isfile(os.path.join(cwd, path)):
            return path
    return None


def _test_selection(program, args, cwd):
    if program == "pytest":
        opts, rest = _PYTEST_PARSER.parse_known_args(args)
        targets = [arg.split("::")[0] for arg in rest if not arg.startswith("-")]
        return targets[0] if len(targets) == 1 else None, [opts.k] if opts.k else []
    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False, exit_on_error=False)
    parser.add_argument("-k", action="append", default=[])
    parser.add_argument("-s", "--start-directory", dest="start")
    parser.add_argument("-p", "--pattern")
    parser.add_argument("-t", "--top-level-directory")
    parser.add_argument("--durations")
    opts, rest = parser.parse_known_args(args)
    targets = [arg for arg in rest if not arg.startswith("-")]
    if targets[:1] == ["discover"]:
        start, pattern = [*targets[1:3], None, None][:2]
        pattern = opts.pattern or pattern
        return pattern and os.path.join(opts.start or start or ".", pattern), opts.k
    return _module_file(targets[0], cwd) if len(targets) == 1 and cwd else None, opts.k


def _issue_worktree(ws, path):
    if not ws or not path:
        return None
    parts = os.path.relpath(path, os.path.join(ws, "worktree")).split(os.sep)
    return os.path.join(ws, "worktree", *parts[:2]) if len(parts) > 1 and os.pardir not in parts else None


def _remote_test_command(program, args, ctx, cwd, origin):
    ws = ctx.get("ws")
    try:
        name, patterns = _test_selection(program, args, cwd)
    except argparse.ArgumentError:
        name, patterns = None, []
    target = None
    if name and (cwd or os.path.isabs(name)) and not re.search(r"[*?\[$`]", name):
        target = os.path.normpath(os.path.join(cwd or "", name))
    root = ctx.get("worktree") or _issue_worktree(ws, cwd) or _issue_worktree(ws, target)
    inside = root and origin and _under(os.path.normpath(origin), os.path.normpath(root))
    path = "<測試檔>" if inside or not root else f"{shlex.quote(root)}/<測試檔>"
    if target and root and target.endswith(".py") and _under(target, os.path.normpath(root)):
        path = shlex.quote(os.path.relpath(target, root) if inside else target)
    entry = shlex.quote(os.path.join(ws, ".herdr-tracks", "app", "use", "role_remote.py")) if ws else _tool("use/role_remote.py")
    filters = "".join(f" -k {shlex.quote(pattern)}" for pattern in patterns)
    return f"python3 -I {entry} --file {path}{filters}"


def remote_test_denial(cmd, ctx, cwd, depth=0, origin=None):
    if depth > 12 or not re.search(r"unittest|pytest", cmd) or not _remote_test_configured():
        return None
    origin = origin or cwd
    for segment in _split(cmd):
        words = _suite_words(segment)
        if not words:
            continue
        if words[0] == "cd":
            target = words[1] if len(words) == 2 else ""
            known = cwd and target and target != "-" and not re.search(r"[$`*?\[{]", target)
            cwd = os.path.normpath(os.path.join(cwd, os.path.expanduser(target))) if known else None
            continue
        inner = shell_command(words)
        if inner:
            denial = remote_test_denial(inner, ctx, cwd, depth + 1, origin)
            if denial:
                return denial
            continue
        found = _test_arguments(words)
        if found:
            return ("已設定遠端測試機，不得直接在本機執行 unittest 或 pytest。請改用："
                    + _remote_test_command(*found, ctx, cwd, origin) + "（#1227）")
    return None


_SHELL_COMMAND = re.compile(r"^(?:\S*/)?(?P<shell>(?:ba|da|z)?sh)\s+-\w*c\w*\s+(\S.*)$", re.S)


_CD_FIXED = re.compile(r"""(?:~(?=/|$))?(?![-~#])[^\s'"\\$\x60{*?\[;&|<>()]*|(['"])(?![-~])[^\s'"\\$\x60]+\1""")


def _cd_target(body):
    match = re.match(r"^cd\s+(?:(?:-P|--)\s+(?!-))?(\S+)$", body)
    if not match:
        return None, False
    return os.path.expanduser(match[1].strip("'\"")), _CD_FIXED.fullmatch(match[1]) is not None


def _segment(pol, role, seg, ctx, cwd, env_has_token, outer_error=None):
    if "pending_reads" not in ctx:
        ctx = dict(ctx, pending_reads=[])
        result = _segment(pol, role, seg, ctx, cwd, env_has_token, outer_error)
        return _apply_pending_reads(result, ctx["pending_reads"])
    if re.search(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]", seg):
        outer_error = "git 指令含控制字元，請移除後再執行"
        ctx = dict(ctx, quote_error=outer_error)
    plain = _TOKEN_SUBST.sub("<tok>", seg)
    names, body = _assignments(plain)
    if {"HERDR_TRACKS_ROLE", "HERDR_TRACKS_ISSUE", "HERDR_TRACKS_AGENT"}.intersection(names):
        ctx = dict(ctx, cleanup_identity_changed=True)
    has_token = env_has_token or "GH_TOKEN" in names
    canon = _canon(plain)
    normalized = "".join(f"{name}= " for name in names) + body
    for r in pol["commands"]["deny"]:
        if r["roles"] is not None and role not in r["roles"]:
            continue
        if _deny_hit(r, plain, canon, ctx, cwd) or (names and _deny_hit(r, normalized, body, ctx, cwd)):
            return "deny", r["reason"]
    env_names = names.copy()
    htoks = _canon_tokens(body, env_names)
    if "PYTEST_ADDOPTS" in env_names:
        ctx = dict(ctx, pytest_addopts=True)
    if ctx.get("hash_present") and _unknown_runner(htoks, body):
        return "deny", _REMOVE_COMMENT
    if role in {"builder", "test_writer"} and _local_suite(htoks, body, ctx.get("pytest_addopts", False)):
        return "deny", ("完整測試由最後把關執行，請只跑相關的單一測試檔，discover 用 -p 指定檔名。"
                        "測試指令政策見 herdr-tracks/policy.default.toml，單檔限制見 shared/policy.py（#850）。")
    if role != "coordinator" and dispatches(htoks, seg, ctx.get("role_uncertain", False)):
        return "deny", DISPATCH_DUTY
    if role == "coordinator" and investigates(htoks, ctx):
        return "deny", INVESTIGATE_DUTY
    if role == "coordinator" and any(edits_dispatch_script(target, cwd) for target in _write_targets(seg) or []):
        return "deny", SCRIPT_DUTY
    if role in ("reviewer", "tester") and re.match(r"^python3?\s+(?:-I\s+)?\S*accept\.py\s+--replay\s", canon):
        if HERE not in sys.path:
            sys.path.insert(0, HERE)
        from replay_config import checked_config, dispatched_config
        words = canon.split()
        try:
            box = words[words.index("--box") + 1]
            worktree = words[words.index("--worktree") + 1]
            if box != ctx.get("box") or worktree != ctx.get("worktree"):
                return "deny", "重跑須使用派工指定的工作樹與 box"
            supplied = words[words.index("--config") + 1] if "--config" in words else None
            expected = ctx.get("config") or dispatched_config(box, worktree)
            checked_config(expected, supplied)
        except (IndexError, ValueError, OSError) as exc:
            return "deny", f"重跑設定檔核對失敗：{exc}"
    redirected = _redirect(pol, seg, ctx, cwd)
    if redirected:
        return redirected
    if _ASSIGN_PREFIX.match(body):
        remaining = body
        try:
            for _, raw in _git_words(body):
                match = _ASSIGN_PREFIX.match(raw)
                if not match:
                    break
                has_token = has_token or (match[1] == "GH_TOKEN" and match[2] == "=")
                remaining = remaining[len(raw):].lstrip(" \t")
        except ValueError:
            remaining = ""
        if remaining and remaining != body:
            result = _segment(pol, role, remaining, ctx, cwd, has_token, outer_error)
            if result[0] == "deny":
                return result
        return "uncovered", "環境變數請使用固定文字或完整單引號"
    if _GH_RESOURCE.match(body) and not has_token:
        return "deny", "gh 指令必須明確帶帳號：GH_TOKEN=$(gh auth token --user <帳號>) gh …，不依賴 active 帳號"
    tgt, _ = _cd_target(body)
    if tgt is not None:
        if cwd and any(_under(_real(os.path.join(cwd, tgt)), r) for r in _roots(pol["paths"]["write"], ctx)):
            return "allow", ""
        return "uncovered", f"cd 只允許切到可寫範圍內的路徑：{body.split(None, 1)[1][:80]}；請上報"
    wrapped = _SHELL_COMMAND.match(body)
    if wrapped:
        ctx = dict(ctx, shell=wrapped["shell"])
        raw = wrapped.group(2)
        try:
            toks = shlex.split(raw)
        except ValueError:
            return "uncovered", "shell -c 的指令字串無法解析，視為禁止，請上報"
        if len(toks) != 1:
            return "uncovered", "shell -c 後面有多餘參數，視為禁止，請上報"
        if names:
            ctx = dict(ctx, repo_commands_blocked=True)
        error = outer_error or _git_expansion_error(raw)
        if "\\" in raw and not _GIT_WRAPPER.fullmatch(raw):
            error = "雙引號包裝的指令不可含反斜線，請改用單引號包裝或直接執行"
            result = decide_command(pol, role, toks[0], ctx, cwd, has_token, error)
            return result if result[0] == "deny" else ("uncovered", error)
        return decide_command(pol, role, toks[0], ctx, cwd, has_token, error)
    inside_wt = bool(cwd) and any(_under(_real(cwd), r) for r in _roots(pol["paths"]["write"], ctx))
    if re.match(r"^git\s+(?:reset\s+--hard|clean\s+-\w*[fdx])", body) and not inside_wt:
        return "deny", "git reset --hard 與 git clean 只允許在該 issue 的 worktree 內執行（不得動 src 或其他位置）"
    if re.match(r"^(?:rm|rmdir)\b", body):
        paths = _rm_paths(body, cwd)
        if not paths:
            return "deny", "無法判定 rm 的目標路徑，視為禁止"
        for p in paths:
            v, why = decide_path(pol, p, "write", ctx)
            if v != "allow":
                return "deny", f"rm 只能刪除可寫範圍內的路徑：{why}"
            why = _rm_protected(p, ctx)
            if why:
                return "deny", why
    if htoks and ctx.get("cleanup_identity_changed"):
        script = htoks[0]
        if re.fullmatch(r"python[\d.]*", os.path.basename(script)):
            script = next((arg for arg in htoks[1:] if not arg.startswith("-")), "")
        if os.path.basename(script) == "cleanup.py":
            return "deny", "執行 cleanup.py 不得以環境變數前綴改寫角色、代理標記或負責的 issue"
    output = _git_output(pol, role, htoks, ctx, body, outer_error)
    if output:
        return output
    words = _read_words(body, ctx.get("quote_error", outer_error))
    if words:
        for directory in ctx.get("read_dirs", (cwd,)):
            denied = _read_guard(pol, words, ctx, directory)
            if denied:
                return denied
    if re.match(r"^(?:node\b|git\s+(?:fetch|ls-remote)\b)", body):
        command = re.sub(r"[ \t]+2>&1\Z", "", seg)
        if ctx.get("repo_commands_blocked") or not _repo_command(command, ctx, cwd):
            return "deny", "node 只允許庫內測試檔，Git 查詢與擷取只允許已設定的遠端名稱和指定選項"
    if re.match(r"^git\s+remote\b", body) and not re.fullmatch(r"git\s+remote\s+-v(?:[ \t]+2>&1)?", body):
        return "deny", "只允許 git remote -v 列出遠端"
    if creates_space(htoks):
        return "deny", SPACE_CONSENT
    if htoks and os.path.basename(htoks[0]) == "git":
        worktree = ctx.get("worktree")
        restriction = _git_restriction(body, ctx.get("go_cwd", cwd or worktree), worktree,
                                       ctx.get("add_prefix", {}).get("blocked", False))
        if restriction:
            return "deny", restriction
    if htoks is None and re.match(r"^herdr\b", body):
        return "deny", "herdr 指令無法解析，視為禁止"
    if htoks is None:
        return "uncovered", "請補齊引號或移除結尾的反斜線"
    if htoks and htoks[0] == "herdr":
        scoped = _herdr(pol, role, htoks, ctx)
        if scoped:
            return scoped
    go_decision = _go_test_decision(role, names, body, ctx.get("go_cwd", cwd), ctx.get("worktree"))
    if go_decision:
        return go_decision
    for r in pol["commands"]["allow"]:
        if (r["roles"] is None or role in r["roles"]) and r["rx"].match(body):
            return "allow", ""
    return "uncovered", (f"政策沒有涵蓋，視為禁止（角色 {role}；政策檔 herdr-tracks/policy.default.toml）：{body[:80]}；"
                         f"{POLICY_HINT}")


def _compound_deny(pol, role, segs):
    for r in pol["commands"]["deny"]:
        if r["scope"] != "compound" or not (r["roles"] is None or role in r["roles"]):
            continue
        for seg in segs:
            plain = _TOKEN_SUBST.sub("<tok>", seg)
            if r["rx"].search(plain) or r["rx"].search(_canon(plain)):
                return r["reason"]
    return None


def _raw_protected_read(pol, cmd, ctx, cwd):
    cmd = re.sub(r"""(?m)(?<!\S)#[^'"$\x60{}\\\n]*$""", "", cmd)
    if re.match(r"git\s+(?:grep|diff)\b", cmd):
        cmd = re.sub(r"(?<!\S)\\(?:~|\$HOME)(?=/)", "literal", cmd)
    quote = None
    for char in cmd:
        if char == quote:
            quote = None
        elif not quote and char in "'\"":
            quote = char
        elif quote != "'" and char in "$\x60{}#\\":
            break
    else:
        return False
    plain = cmd.replace("\\\n", "").translate(str.maketrans("", "", "'\"\\"))
    home = os.path.expanduser("~")
    plain = re.sub(r"(?:~|\$HOME|\$\{HOME\})(?=/)", lambda _: home, plain)
    if cwd:
        plain = re.sub(r"(?<![\w./])(?:\.\./)+", lambda m: os.path.abspath(os.path.join(cwd, m[0])).rstrip("/") + "/", plain)
    return any(re.search(re.escape(root) + r"(?=$|[/\s,;|&<>(){}\x60])", plain)
               for root in _roots(pol["paths"]["deny"], ctx))


_PREFIX_WORD = re.compile(
    r"""(?P<redirect>(?:\d+|\{\w+\})?(?:&>>?|<<<|<<-?|<>|>>|[<>]&|>\||[<>]))"""
    r"""|(?P<group>[()])|(?P<word>(?:[^ \t'"\\<>()]|\\.|'[^']*'|"(?:[^"\\]|\\.)*")+)"""
    r"""|(?P<invalid>[^ \t])""", re.S
)


_COMMENT = re.compile(r"(?<![^\s;|&()<>])#[^\n]*")
_SINGLE_QUOTED = re.compile(r"'[^']*'")
_BACKTICK_BODY = re.compile(r"(?:[^`\\]|\\.)*(?=`)", re.S)
_MAX_SUBSTITUTIONS = 100


def _closing(text, i, end):
    if end == "`":
        match = _BACKTICK_BODY.match(text, i)
        return match.end() if match else -1
    while i < len(text):
        ch = text[i]
        if ch == end:
            return i
        if ch == "\\":
            i += 2
            continue
        bare = end != '"'
        if bare and (match := _COMMENT.match(text, i)):
            i = match.end()
            continue
        if text.startswith("$(", i):
            i = _closing(text, i + 2, ")")
        elif ch == "`":
            i = _closing(text, i + 1, "`")
        elif bare and (match := _DOLLAR_QUOTE.match(text, i)):
            i = match.end() - 1
        elif bare and ch == "'":
            i = text.find("'", i + 1)
        elif bare and ch in '("':
            i = _closing(text, i + 1, ")" if ch == "(" else ch)
        if i < 0:
            return -1
        i += 1
    return -1


def _extract_substitutions(text, arithmetic=False):
    if text.count("(") + text.count("`") > _MAX_SUBSTITUTIONS:
        return text, []
    openers = () if arithmetic else ("<(", ">(", "((")
    bodies, kept, quoted, i = [], [], False, 0
    while i < len(text):
        ch = text[i]
        literal = None if quoted else (
            _COMMENT.match(text, i) or _DOLLAR_QUOTE.match(text, i) or _SINGLE_QUOTED.match(text, i))
        if ch == "\\" or literal:
            end = literal.end() if literal else i + 2
            kept.append(text[i:end])
            i = end
            continue
        if ch == "`" or text.startswith("$(", i) or not quoted and text.startswith(openers, i):
            start = i + (1 if ch in "`(" else 2)
            end = _closing(text, start, "`" if ch == "`" else ")")
            if end < 0:
                kept.append(text[i:] if quoted else "")
                break
            body = text[start:end]
            if ch in "$(" and body.startswith("(") and _closing(body, 1, ")") == len(body) - 1:
                bodies += _extract_substitutions(body[1:-1], arithmetic=True)[1]
            elif ch == "(":
                kept.append(ch)
                i += 1
                continue
            else:
                bodies.append(re.sub(r"\\([\\$`])", r"\1", body) if ch == "`" else body)
            kept.append("()" if ch == "(" else "SUBST")
            i = end + 1
            continue
        if ch == '"':
            quoted = not quoted
        kept.append(ch)
        i += 1
    return "".join(kept), bodies


def _unlisted_prefix(cmd, allowed):
    if "=" not in cmd:
        return None
    text = _TOKEN_SUBST.sub("TOKEN", _mask_heredoc(cmd) if "<<" in cmd else cmd)
    text, bodies = _extract_substitutions(text)
    for body in bodies:
        if name := _unlisted_prefix(body, allowed):
            return name
    dollar_parts = set()
    parts = _scan_seps(text, dollar_parts=dollar_parts)[0]
    commands = []
    for index, part in enumerate(parts):
        words = []
        target = array = False
        pending = None
        previous = ""
        for token in _PREFIX_WORD.finditer(part):
            raw = token[0]
            if token.lastgroup == "invalid":
                break
            if array:
                array = raw != ")"
                continue
            if token.lastgroup == "redirect":
                target = True
            elif target:
                target = False
            elif token.lastgroup == "group":
                if raw == "(" and previous.endswith("="):
                    array = True
                    previous = ""
                    continue
                if words:
                    commands.append(words)
                    words = []
                pending = None
            elif not words and not pending and raw in {"if", "then", "elif", "else", "while", "until", "do",
                                                        "{", "}", "!", "time", "-p", "--", "coproc"}:
                continue
            elif not words and (match := _ASSIGN_PREFIX.match(raw)):
                previous = raw
                if match[1] not in allowed:
                    pending = pending or match[1]
            else:
                if pending:
                    return pending
                if not words and index in dollar_parts:
                    plain = re.sub(r"""\\\n|\$?['"]|\\""", "", raw)
                    for word in re.split(r"[\s;&|()]+", plain):
                        if (match := _ASSIGN_PREFIX.match(word)) and match[1] not in allowed:
                            return match[1]
                words.append(raw)
        if words:
            commands.append(words)
    for words in commands:
        try:
            inner = shell_command(shlex.split(" ".join(words)))
        except ValueError:
            continue
        if inner and (name := _unlisted_prefix(inner, allowed)):
            return name
    return None


def prefix_denial(pol, cmd, denial=""):
    name = _unlisted_prefix(cmd, pol["allowed_env_prefixes"])
    reason = f"前置環境變數 {name} 未列入允許清單"
    if not name or reason in denial:
        return denial
    return f"{denial}；{reason}" if denial else reason


_SCRIPT_EXPANSION = re.compile(r"[$?*\[{~`]")


def _join_shell_lines(seg):
    if "\\\n" not in seg:
        return seg
    result = []
    quote = None
    chars = iter(seg)
    for char in chars:
        if char == "\\" and quote != "'":
            following = next(chars, "")
            if following != "\n":
                result.append(char + following)
            continue
        if char == quote:
            quote = None
        elif quote is None and char in ("'", '"'):
            quote = char
        result.append(char)
    return "".join(result)


_SHELL_LITERAL = r"""'(?:[^']*)'|"(?:\\.|[^"\\])*"|\\."""
_INIT_REDIRECT = re.compile(
    rf"""(?:{_SHELL_LITERAL})|(?P<redirect>(?:(?<!\S)[0-9]+)?(?:&>>?|>>|>\||>&|<&|<>|[<>])"""
    rf"""[ \t]*(?![-\s])(?:{_SHELL_LITERAL}|[^\s<>&|'"\\])+)"""
)


def _init_invocations(seg, depth=0, expanded_redirect=False):
    seg = _join_shell_lines(seg)
    if ">" in seg or "<" in seg:
        expanded_redirect = expanded_redirect or any(
            match["redirect"] and _SCRIPT_EXPANSION.search(match["redirect"])
            for match in _INIT_REDIRECT.finditer(seg)
        )
        seg = _INIT_REDIRECT.sub(lambda match: " " if match["redirect"] else match[0], seg)
    lexer = shlex.shlex(seg, posix=True, punctuation_chars="<>&|")
    lexer.whitespace_split = True
    lexer.commenters = ""
    words = []
    try:
        words.extend(lexer)
    except ValueError:
        if not expanded_redirect:
            return
    while words and re.match(r"^[A-Za-z_]\w*=", words[0]):
        words.pop(0)
    if not words or depth > 12:
        return
    inner = shell_command(words)
    if inner:
        for seg in _split(inner):
            yield from _init_invocations(seg, depth + 1, expanded_redirect)
        return
    program = os.path.basename(words[0])
    if program in {"env", "nohup", "time", "nice", "sudo", "exec", "command", "setsid", "timeout", "xargs", "stdbuf"}:
        for i, word in enumerate(words[1:], 1):
            if re.fullmatch(r"python[\d.]*|(?:ba|da|z)?sh|init\.py", os.path.basename(word)):
                yield from _init_invocations(shlex.join(words[i:]), depth + 1, expanded_redirect)
                break
        return
    if re.fullmatch(r"python[\d.]*", program):
        words = words[1:]
        while words and words[0].startswith("-"):
            if words[0] in ("-c", "-m"):
                return
            words = words[2 if words[0] in ("-X", "-W") else 1:]
        if words and _SCRIPT_EXPANSION.search(words[0]):
            yield words, expanded_redirect
            return
    if words and (os.path.basename(words[0]) == "init.py" or "init" in words[0].split("/")[:-1]):
        yield words, expanded_redirect


def _read_only_init(args):
    tokens = iter(args)
    for token in tokens:
        if token in ("--help", "-h", "--json"):
            continue
        option, attached, value = token.partition("=")
        if option not in ("--ws", "--only", "--home", "--base", "--config"):
            return False
        if not attached:
            value = next(tokens, "")
        if not value or value.startswith("-") or "\n" in value:
            return False
        if option in ("--ws", "--config", "--home") and value.startswith("~/"):
            value = value[2:]
        if _SCRIPT_EXPANSION.search(value):
            return False
    return True


def _init_denial(words, delegated):
    if _SCRIPT_EXPANSION.search(words[0]):
        return "Python 腳本路徑不得使用 shell 展開"
    if os.path.basename(words[0]) != "init.py":
        if any(_SCRIPT_EXPANSION.search(word) for word in words[1:]):
            return "init 參數不得使用 shell 展開"
        return None
    if delegated or _read_only_init(words[1:]):
        return None
    return "agent 只可使用已知唯讀參數。請使用者在終端機執行互動模式 python3 -I <clone>/herdr-tracks/init/init.py --ws <ws>"


def _upgrade_base(ctx):
    ws = ctx.get("ws")
    clone = ctx.get("skill")
    if not clone:
        import tool_paths
        source = tool_paths.source_root()
        clone = os.path.dirname(source) if source else None
    if not ws or not clone:
        return None
    return ["python3", "-I", os.path.join(clone, "herdr-tracks", "init", "init.py"), "--ws", ws]


def _fixed_upgrade(role, cmd, ctx):
    base = _upgrade_base(ctx)
    if role != "coordinator" or not base:
        return False
    if cmd == shlex.join(base + ["--delegated-upgrade"]):
        return True
    try:
        words = shlex.split(cmd)
    except ValueError:
        return False
    if len(words) != len(base) + 3:
        return False
    config = words[-2]
    if cmd != shlex.join(base + ["--config", config, "--delegated-upgrade"]) or not os.path.isabs(config):
        return False
    real, root = os.path.realpath(config), os.path.realpath(ctx["ws"])
    return real != root and _under(real, root)


def _upgrade_denial(ctx):
    base = _upgrade_base(ctx)
    line = shlex.join(base) if base else "python3 -I <clone>/herdr-tracks/init/init.py --ws <ws>"
    return ("委託升級只允許 coordinator 使用固定指令，建立、撤回與還原限使用者在終端機操作。"
            f"coordinator 可用的指令：{line} --delegated-upgrade\n"
            f"需要指定設定檔時：{line} --config <工作區內設定檔的絕對路徑> --delegated-upgrade")


def _mentions_upgrade(cmd):
    plain = cmd.translate(str.maketrans("", "", "'\"\\\r\n"))
    return re.search(r"(?:delegated|grant|revoke|restore)-upgrade", plain)


_LITERAL_QUERY = re.compile(
    r"""(?:grep|git)(?:[ \t]+(?:[\w./:@%+=,-]+|'[^'\r\n]*'|"[^"$`\\\r\n]*"))+[ \t]*"""
)


def _hash_continuations(cmd):
    if "#" not in cmd or "\\" not in cmd:
        return []
    joined = cmd.replace("\\\n", "")
    if "$" not in joined and "`" not in joined:
        return []
    lines = cmd.split("\n")
    starts = []
    for i, line in enumerate(lines):
        if "#" not in line or not line.endswith("\\"):
            continue
        if i + 1 < len(lines) and re.fullmatch(r"[^#$`]*\s\$\$#\\", line):
            continue
        starts.append(i + 1)
    return starts


def decide_command(pol, role, cmd, ctx, cwd=None, env_has_token=False, outer_error=None):
    if role not in ROLES:
        raise ValueError(f"未知角色：{role!r}（可用：{', '.join(ROLES)}）")
    remote = remote_test_denial(cmd, ctx, cwd) if role in REMOTE_TEST_ROLES else None
    if remote:
        return "deny", remote
    if role in {"builder", "test_writer"} and "#" in cmd:
        runner_text = cmd.replace("\\\n", "").translate(str.maketrans("", "", "'\"\\"))
        if re.search(r"(?<!\S)#", cmd) and re.search(r"\b(?:unittest|pytest|test-all)\b", runner_text):
            return "deny", _REMOVE_COMMENT
        ctx = dict(ctx, hash_present=True)
    delegated = False
    if _mentions_upgrade(cmd):
        delegated = _fixed_upgrade(role, cmd, ctx)
        if not delegated and not _LITERAL_QUERY.fullmatch(cmd):
            return "deny", _upgrade_denial(ctx)
    cmd = strip_pipefail(cmd)
    if _raw_protected_read(pol, cmd, ctx, cwd):
        return "deny", "指令原文含特殊字元及禁止讀取的位置"
    if "add_prefix" not in ctx:
        ctx = dict(ctx, add_prefix={"blocked": False})
    if may_change_role(cmd):
        ctx = dict(ctx, role_uncertain=True)
    worst = ("allow", "")
    ctx = dict(ctx, pending_reads=[], quote_error=outer_error)
    rank = {"allow": 0, "uncovered": 1, "deny": 2}
    visible = _mask_heredoc(cmd) if "<<" in cmd else cmd
    starts = _hash_continuations(visible)
    if starts:
        worst = ("uncovered", "井字號續行與展開符號使切段有歧義")
        lines = visible.split("\n")
        for start, end in zip(starts, starts[1:] + [len(lines)]):
            tail = _join_shell_lines("\n".join(lines[start:end]))
            if ctx.get("shell") in ("sh", "dash"):
                tail = _INIT_REDIRECT.sub(lambda m: ";" if (m["redirect"] or "").startswith("&>") else m[0], tail)
            for seg in _split(tail):
                result = _segment(pol, role, seg, ctx, cwd, env_has_token, outer_error)
                if result[0] == "deny":
                    return result
    masked = _TOKEN_SUBST.sub("<tok>", visible)
    continued = set()
    parts, seps, balanced = _scan_seps(masked, continued, ctx.get("shell"))
    segs = [s.strip() for s in parts if s.strip()]
    if not balanced:
        worst = ("uncovered", "指令的引號不平衡、含指令展開（$( ) 或反引號）、heredoc 未結束或切段有歧義，無法逐段判斷；視為禁止，請上報")
    if "<<" in masked:
        worst = ("uncovered", "請分開執行並使用單一 heredoc，結束標記單獨一行")
    compound = _compound_deny(pol, role, segs) if len(segs) > 1 else None
    if compound:
        return "deny", compound
    for i, part in enumerate(parts):
        seg = part.strip(" \t")
        if not seg:
            continue
        error = "git 指令不可使用續行，請寫成一行" if i in continued else outer_error
        v, why = _segment(pol, role, seg, ctx, cwd, env_has_token, error)
        if v == "deny":
            worst = (v, why)
            break
        body = _assignments(_TOKEN_SUBST.sub("<tok>", seg))[1]
        for words, expanded_redirect in _init_invocations(seg):
            if expanded_redirect:
                return "deny", prefix_denial(pol, cmd, "init 重導向目標必須為固定文字，不得含 shell 展開")
            denial = _init_denial(words, delegated)
            if denial:
                return "deny", prefix_denial(pol, cmd, denial)
        if re.match(r"^cd\s", body):
            go_cwd = ctx.get("go_cwd", cwd)
            target = re.fullmatch(r"""cd\s+(['"]?)([\w./-]+)\1""", seg)
            chained = v == "allow" and seps[i:i+1] == ["&&"] and all(s == "&&" for s in seps[:i])
            previous = ctx.get("read_dirs", (cwd,))
            read_target, fixed = _cd_target(seg)
            if fixed and all(previous):
                moved = {_real(os.path.join(base, read_target)) for base in previous}
                if not chained:
                    moved.update(previous)
                ctx = dict(ctx, read_dirs=moved if len(moved) <= 64 else (None,))
            else:
                ctx = dict(ctx, read_dirs=(None,))
            if chained and go_cwd and target and target[2] != "-":
                ctx = dict(ctx, go_cwd=os.path.normpath(os.path.join(go_cwd, target[2])))
            else:
                ctx = dict(ctx, go_cwd=None)
                ctx["add_prefix"]["blocked"] = True
            cd = re.fullmatch(r"cd\s+(?:(?:-P|--)\s+)?(/[\w./-]+)", seg)
            if chained and cd:
                cwd = cd[1]
            else:
                ctx = dict(ctx, repo_commands_blocked=True)
        elif v != "allow" or not (_SHELL_COMMAND.match(seg) or
                                  re.match(r"^git\s+(?:add|status|diff|log)(?:\s|$)", seg)):
            ctx["add_prefix"]["blocked"] = True
        if rank[v] > rank[worst[0]]:
            worst = (v, why)
    worst = _apply_pending_reads(worst, ctx["pending_reads"])
    reason = prefix_denial(pol, cmd, worst[1] if worst[0] == "deny" else "")
    return ("deny", reason) if reason else worst


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check-command")
    c.add_argument("command")
    c.add_argument("--role", required=True)
    c.add_argument("--cwd")
    c.add_argument("--policy")
    c.add_argument("--env-has-token", action="store_true")
    for k in ("worktree", "box", "ws", "skill", "config-dir"):
        c.add_argument(f"--{k}")
    a = ap.parse_args(argv)
    ctx = {k: v for k, v in (("worktree", a.worktree), ("box", a.box), ("ws", a.ws), ("skill", a.skill),
                             ("config_dir", a.config_dir)) if v}
    v, why = decide_command(load(a.policy), a.role, a.command, ctx, a.cwd, a.env_has_token)
    print(v)
    if why:
        print(why, file=sys.stderr)
    return {"allow": 0, "deny": 2, "uncovered": 3}[v]


if __name__ == "__main__":
    sys.path.insert(0, HERE)
    sys.exit(main())
