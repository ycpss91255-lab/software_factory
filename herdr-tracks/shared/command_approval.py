import os
import re
import shlex

import policy
import uncovered
from path_rules import configured_paths, is_test_path


def test_writer_may_edit(ctx, real):
    wt = policy._real(ctx.get("worktree") or "")
    if not wt or not policy._under(real, wt):
        return True
    return is_test_path(os.path.relpath(real, wt).replace(os.sep, "/"), configured_paths())


TW_SCOPE = "寫測試的 tester 的 shell 指令只能寫 worktree 內的測試檔與 <box>（#433）"
_TW_PASS = {"env", "nohup", "command", "exec", "time"}
_TW_WRITERS = uncovered.LOCAL_WRITE | {"sed", "perl", "truncate", "dd"}
_SH_C = re.compile(r"^(?:\S*/)?(?:ba|da|z)?sh\s+-\w*c\w*\s+(\S.*)$")
_TW_REDIR = uncovered._REDIR_W | uncovered._REDIR_R


def test_writer_shell(pol, cmd, ctx, cwd):
    segs, balanced = policy._scan(policy._mask_data(cmd))
    if not balanced:
        return f"{TW_SCOPE}：指令含 $( )、反引號或未結束的引號，看不出寫入目標；請改成單純的指令"
    here = cwd
    for seg in segs:
        why, here = _tw_segment(pol, seg, ctx, here)
        if why:
            return why
    return None


def _tw_strip(toks):
    out, env = list(toks), False
    while out:
        t = out[0]
        if os.path.basename(t) in _TW_PASS:
            env = True
        elif not (re.match(r"^[A-Za-z_]\w*=", t) or (env and t.startswith("-"))):
            break
        out = out[1:]
    return out


def _tw_lead(toks):
    moved = []
    while toks:
        n = 1 if toks[0] in _TW_REDIR else 2 if len(toks) > 1 and toks[0].isdigit() and toks[1] in _TW_REDIR else 0
        if not n:
            break
        moved, toks = moved + toks[:n + 1], toks[n + 1:]
    return _tw_strip(toks or [":"]) + moved if moved else toks


def _tw_inplace(prog, args):
    flag = re.compile(r"^-[A-Za-z]*i|^--in-place" if prog == "sed" else r"^-[A-Za-z0-9]*i")
    if not any(flag.match(t) for t in args):
        return []
    pos, script, skip = [], False, False
    for t in args:
        if skip:
            skip = False
        elif t in ("-e", "-f", "--expression", "--file") or (prog == "perl" and re.fullmatch(r"-[A-Za-z0-9]*[eE]", t)):
            skip = script = True
        elif t.startswith(("--expression=", "--file=")):
            script = True
        elif not t.startswith("-") or t == "-":
            pos.append(t)
    return pos if script else pos[1:]


def _tw_segment(pol, seg, ctx, cwd):
    plain = policy._TOKEN_SUBST.sub("<tok>", seg)
    _, body = policy._assignments(plain)
    cd = re.match(r"^cd\s+(\S+)$", body)
    if cd:
        paths = uncovered._resolve(cd.group(1).strip("'\""), cwd)
        if not paths or len(paths) != 1:
            return f"{TW_SCOPE}：cd 的目標看不出實際位置：{cd.group(1)[:80]}", cwd
        return None, paths[0]
    wrapped = _SH_C.match(body)
    if wrapped:
        try:
            inner = shlex.split(wrapped.group(1))
        except ValueError:
            inner = []
        if len(inner) != 1:
            return f"{TW_SCOPE}：shell -c 的指令字串無法解析", cwd
        return test_writer_shell(pol, inner[0], ctx, cwd), cwd
    toks = _tw_lead(_tw_strip(uncovered._tokens(body) or []))
    if not toks:
        return f"{TW_SCOPE}：指令無法解析：{body[:80]}", cwd
    prog, args = os.path.basename(toks[0]), toks[1:]
    if prog in ("xargs", "parallel") and any(os.path.basename(t) in _TW_WRITERS for t in args):
        return f"{TW_SCOPE}：{prog} 把輸入交給寫檔程式，看不出寫入目標", cwd
    if prog == "find" and any(t in uncovered._FIND_BAD for t in args):
        return f"{TW_SCOPE}：find 帶 -exec／-delete 等動作，看不出寫入目標", cwd
    reads, writes, problem = uncovered._targets(args, prog if prog in uncovered.LOCAL_WRITE else "", strict=False)
    if problem:
        return f"{TW_SCOPE}：{problem}，看不出寫入目標", cwd
    if prog == "ln" or (prog == "cp" and any(t in ("-l", "--link") or re.fullmatch(r"-[A-Za-z]*l[A-Za-z]*", t)
                                             for t in args)):
        writes = writes + reads
    if prog in ("sed", "perl"):
        writes = writes + _tw_inplace(prog, args)
    if prog == "truncate":
        writes = writes + [t for i, t in enumerate(args) if not t.startswith("-")
                           and (i == 0 or args[i - 1] not in ("-s", "--size", "-r", "--reference"))]
    if prog == "dd":
        writes = writes + [t[3:] for t in args if t.startswith("of=")]
    for t in writes:
        why = _tw_target(pol, t, ctx, cwd)
        if why:
            return why, cwd
    return None, cwd


def _tw_target(pol, raw, ctx, cwd):
    if raw == "-" or policy._DEVICES.match(raw):
        return None
    paths = uncovered._resolve(raw, cwd)
    if not paths:
        return f"{TW_SCOPE}：寫入目標看不出實際位置：{raw[:80]}"
    for p in paths:
        if not test_writer_may_edit(ctx, p):
            return f"{TW_SCOPE}：{raw[:80]} 不是測試檔；實作由 builder 在綠燈階段處理"
        if uncovered.control_file(ctx, p):
            return f"{TW_SCOPE}：{raw[:80]} 是 <box> 的控制檔，只由工具寫入"
        if policy.decide_path(pol, p, "write", ctx)[0] != "allow":
            return f"{TW_SCOPE}：{raw[:80]} 不在本 issue 的 worktree 或 <box>"
    return None


def _rejection_reason(cmd, reason):
    segments = policy._split(cmd)
    words = (uncovered._tokens(segments[0]) or []) if len(segments) == 1 else []
    gh_commands = sum(word == "gh" and subcommand.isalpha() for word, subcommand in zip(words, words[1:]))
    if len(segments) > 1 or gh_commands > 1:
        return f"同一提示含多個指令，請拆成單一指令。{reason}"
    return reason


def classify_command(pol, role, cmd, ctx, cwd):
    if not cmd.strip():
        return "reject", "解析不出提示中的指令（政策檔 herdr-tracks/policy.default.toml，#305）：非重大，送 esc 讓 agent 以完整、單純的寫法重試", "contract", "unverifiable"
    r = uncovered.classify(pol, role, cmd, ctx, cwd)
    v, why, rule = r["verdict"], r["reason"], r["rule"]
    if v in ("allow", "auto") and "\n" in policy.strip_pipefail(cmd).strip():
        return "reject", "同一提示含多行指令，請拆成單一指令", "contract", "multiline"
    scope = test_writer_shell(pol, cmd, ctx, cwd) if role == "test_writer" and v != "deny" else None
    if scope:
        return "reject", _rejection_reason(cmd, scope), "contract", "test_writer_scope"
    if v == "allow":
        return "approve", why or "政策允許", "policy", rule
    if v == "auto":
        return "approve", why, "auto", rule
    if v == "deny":
        return "reject", _rejection_reason(cmd, why or "政策禁止"), ("policy" if rule == "policy" else "contract"), rule
    return "escalate", why, "major", rule
