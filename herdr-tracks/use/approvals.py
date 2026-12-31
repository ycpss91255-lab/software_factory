#!/usr/bin/env python3
__doc__ = """核准提示處理（#205）：agent 在 herdr pane 內遇到核准提示時，只能由這支工具依政策判定後回應。

規則（沒有無條件批准的程式路徑）：
  - 指令提示：以 uncovered.classify 判定（角色＝發出提示的 agent 的角色；它先跑 policy.decide_command）：
    政策 allow 批准、deny 拒絕；政策未涵蓋的指令由程式分類（#305）——只影響本 issue worktree 或 <box>、可還原、
    無對外寫入 → 自動放行；違反 contract 或未涵蓋的非重大（無法判定、對外讀取…）→ 送 esc 拒絕並指向替代做法；
    只有固定的重大清單（uncovered.MAJOR）→ 不按任何鍵、上報
  - codex 檔案編輯提示（Would you like to make the following edits?，#346）：Destination 的每個寫入路徑解析成實際位置
    （含 `..` 與符號連結）後全部位於本 issue 的 worktree 或 <box> → 送 y（選 1，不選 don't ask again）；任一路徑在外、
    無法解析、屬於 <box> 控制檔（只有該 agent 自己這一輪的結果檔除外，#348）或角色不可寫 → esc 並給替代做法
  - 提示辨識在 approval_prompt.parse_prompt，herdr_drive.classify_block（lead_run 的 blocked 歸類）共用同一個函式
  - 讀取工作目錄外的提示：以 policy.decide_path(read) 判定，同上
  - 信任資料夾提示：永遠不代按，上報給使用者（信任記錄見 #168、#180）
  - 每次判定都追加一行稽核紀錄（JSON Lines，<box>/approvals-<issue>.jsonl）：時間、角色、類型、動作、判定、
    分類（policy／auto／contract／major）與規則 id、指令摘要（經 redact、去除家目錄、截斷）、依據；
    `audit_section()` 把紀錄整理成留言的「## 核准紀錄」段落與自動判定摘要（只寫角色，不寫 agent 名稱，#24）

命令列：approvals.py handle --agent <名稱> --kind codex|claude --role <角色> --worktree … --ws … --box … --cwd …
                            [--repo owner/name] [--policy 檔] [--audit-file 檔] [--machine 標籤]
  結束碼：0＝已批准、2＝已拒絕、3＝上報（沒有按鍵）、4＝畫面上沒有核准提示。stdout 第一行是 JSON 結果。
"""
import argparse
import datetime
import json
from collections import Counter
from itertools import product
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shared"))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "gates"))
import herdr_drive  # noqa: E402
import herdr_space  # noqa: E402
import team_layout  # noqa: E402
from approval_prompt import _PIPEFAIL_LINE, parse_prompt  # noqa: E402,F401
import policy  # noqa: E402
import report  # noqa: E402
from command_approval import classify_command, test_writer_may_edit, test_writer_shell  # noqa: E402,F401
import uncovered  # noqa: E402

ALLOWED_KEYS = {"y": "codex 單次批准", "4": "claude 單次批准（Yes, but ask again next time）", "esc": "拒絕"}
ALLOWED_KEYS["1"] = "agy 或 hook 指令單次批准"
APPROVE_KEY = {"codex": "y", "claude": "4", "agy": "1"}
REJECT_KEY = "esc"
TARGET_MAX = 120
GROW_STEP = 0.1
GROW_STEPS = 6
READ_TRIES = 3
READ_WAIT_S = 0.3
_sleep = time.sleep

_HOME = re.compile(r"(?:/home/[^/\s]+|/Users/[^/\s]+|[A-Za-z]:[\\/]+Users[\\/]+[^\\/\s]+)")


_EDIT_ALT = "改在本 issue 的 worktree 內修改，暫存與結果寫到 <ws>/.box；確實需要就在回報指出政策檔要補哪一條規則"


def _classify_edit(pol, role, paths, ctx, cwd):
    if not paths:
        return "reject", f"解析不出檔案編輯提示的寫入路徑（#346）：{_EDIT_ALT}", "contract", "unverifiable"
    writer = role in uncovered._write_roles(pol)
    for raw in paths:
        if re.search(r"[$`*?\[\]{}]", raw) or (raw.startswith("~") and not raw.startswith("~/")):
            return "reject", f"寫入路徑看不出實際位置（#346）：{raw[:80]}；{_EDIT_ALT}", "contract", "unverifiable"
        p = os.path.expanduser(raw)
        if not os.path.isabs(p):
            if not cwd:
                return "reject", f"相對寫入路徑沒有目前目錄可解析（#346）：{raw[:80]}；{_EDIT_ALT}", "contract", "unverifiable"
            p = os.path.join(cwd, p)
        real = policy._real(p)
        if uncovered.control_file(ctx, real):
            return "reject", f"{raw[:80]} 是 <box> 的控制檔，只由工具寫入（#346）：{_EDIT_ALT}", "contract", "control_file"
        if not (writer or uncovered.own_result(ctx, real) or uncovered.own_result(ctx, real, "comment.md")):
            return "reject", f"角色 {role} 不可寫檔（#346）：檔案編輯已拒絕", "contract", "role"
        if role == "test_writer" and not test_writer_may_edit(ctx, real):
            return "reject", (f"寫測試的 tester 只能改 worktree 內的測試檔（#426）：{raw[:80]} 不是測試檔；"
                              "實作由 builder 在綠燈階段處理"), "contract", "test_writer_scope"
        v, why = policy.decide_path(pol, real, "write", ctx)
        if v != "allow":
            return "reject", (f"寫入 {raw[:80]} 不在本 issue 的 worktree 或 <box>（#346）：{_EDIT_ALT}"
                              + (f"；{why}" if v == "deny" else "")), "contract", "outside_workspace"
    return "approve", "自動放行（#346）：檔案編輯的寫入路徑全部位於本 issue 的 worktree 或 <box>", "auto", "edit_local"


def _balanced_head(text):
    words = text.split(" ")
    for k in range(len(words), 0, -1):
        head = " ".join(words[:k]).strip()
        if head and policy._scan(policy._mask_data(head))[1]:
            return head
    return ""


def _quote_head(text):
    for i in range(len(text) - 1, -1, -1):
        if text[i] in "'\"":
            head = text[:i].strip()
            if head and policy._scan(policy._mask_data(head))[1]:
                return head
    return ""


def _classify_wraps(pol, role, cmd, ctx, cwd):
    lines = cmd.split("\n")
    gaps = [("\n", " ")] * (len(lines) - 1)
    if gaps and _PIPEFAIL_LINE.match(lines[0]):
        gaps[0] = ("\n",)
    if sum(len(gap) == 2 for gap in gaps) > 4:
        return "escalate", "無法確認的換行超過四處", "major", "ambiguous"
    result = None
    for separators in product(*gaps):
        candidate = "".join(line + sep for line, sep in zip(lines, separators)) + lines[-1]
        verdict = classify_command(pol, role, candidate, ctx, cwd)
        if result is None:
            result = verdict
        elif verdict[0] != result[0]:
            return "escalate", "畫面折行的不同解讀判定不一致", "major", "ambiguous"
    return result


def classify_prompt(pol, role, prompt, ctx, cwd=None):
    t = prompt.get("type")
    if t == "conflict":
        return "escalate", "核准提示的種類或版面有衝突", "major", "unverifiable"
    if prompt.get("pending_options"):
        return "escalate", "核准選項不完整或未選中單次批准", "major", "unverifiable"
    if prompt.get("agy") and not prompt["command"]:
        return "escalate", "agy 提示不完整或換行有歧義，請放大 pane 後重讀", "major", "ambiguous"
    if t == "terminal_input":
        return "reject", "禁止送出終端機輸入，請改用 git add <檔案> 或 git commit -m <訊息> 等非互動寫法", "contract", "terminal_input"
    if t == "trust":
        return "escalate", "信任資料夾提示不代按（#168、#180）：下層 pane 需要人介入屬規則或工具缺陷，lead 以 needs-coordinator 上報，由 coordinator 修正信任設定；不請使用者操作下層 pane（#380）", "major", "trust"
    if t == "command" and prompt.get("collapsed"):
        visible = prompt.get("visible") or ""
        for head in dict.fromkeys(h for h in (_balanced_head(visible), _quote_head(visible)) if h):
            r = uncovered.classify(pol, role, head, ctx, cwd)
            if r["verdict"] == "deny" and r["rule"] == "policy":
                return "reject", r["reason"] or "政策禁止", "policy", "policy"
        return "escalate", ("codex 的指令核准提示被收合（[… N lines] ^a view all），讀不到完整指令（#527）：不送按鍵，"
                            "避免 esc 後 agent 誤判為沙箱阻礙；把該 pane 調高並加寬（worker 欄至少 60 寬，#531、#557）、取消 tab 的 zoom 後以相同指令重跑"), "major", "collapsed"
    if t == "command" and prompt.get("ambiguous"):
        if prompt.get("claude_bash"):
            return "escalate", "Claude Bash 指令換行無法確認", "major", "ambiguous"
        return "escalate", ("codex 的指令核准提示在窄 pane 被硬切成多行，無法確定續行是否以空白相接（#536）：不送按鍵、不猜原指令；"
                            "把該 pane 加寬（worker 欄至少 60 寬，#531）後以相同指令重跑"), "major", "ambiguous"
    if t == "command":
        cmd = prompt.get("command") or ""
        if not prompt.get("claude_bash") and (prompt.get("unverified") or prompt.get("unchanged_wrap")):
            return _classify_wraps(pol, role, cmd, ctx, cwd)
        result = classify_command(pol, role, cmd, ctx, cwd)
        if prompt.get("claude_bash"):
            if result[0] == "approve":
                return "escalate", "政策允許，但 Claude Bash 沒有可用的單次批准鍵", "major", "unverifiable"
            return result
        if "\n" in cmd and result[0] == "reject" and not prompt.get("confirmed_breaks"):
            joined = classify_command(pol, role, cmd.replace("\n", " "), ctx, cwd)
            if joined[0] == "escalate":
                return joined
        return result
    if t == "edit" and prompt.get("collapsed"):
        return "escalate", ("codex 的檔案編輯提示被收合，暫時調高 pane 後仍讀不到寫入路徑（#513）：不送按鍵，避免 esc 後重試又被收合；"
                            "把該 pane 調高（至少 11 行）、取消 tab 的 zoom 後以相同指令重跑"), "major", "collapsed"
    if t == "edit":
        return _classify_edit(pol, role, prompt.get("paths") or [], ctx, cwd)
    if t == "read_outside":
        path = prompt.get("path") or ""
        if not path:
            return "reject", "解析不出提示中的路徑（#305）：非重大，送 esc 讓 agent 改讀工作區內的檔案", "contract", "unverifiable"
        v, why = policy.decide_path(pol, path, "read", ctx)
        if v == "allow":
            return "approve", why or "政策允許", "policy", "policy"
        if v == "deny":
            return "reject", why or "政策禁止", "policy", "policy"
        return "reject", f"可讀範圍以外，非重大，已拒絕（#305）：{why}", "contract", "outside_read"
    return "escalate", f"未知的提示類型：{t!r}", "major", "unverifiable"


def decide(pol, role, prompt, ctx, cwd=None):
    return classify_prompt(pol, role, prompt, ctx, cwd)[:2]


def _send(herdr, pane, key):
    if key not in ALLOWED_KEYS:
        raise ValueError(f"不允許送出按鍵 {key!r}（只有 {', '.join(ALLOWED_KEYS)}）")
    herdr("pane", "send-keys", pane, key)


def _mask(text, *, truncate=True):
    t = herdr_drive.redact(text or "")
    t = _HOME.sub("~", t)
    if report._scan({"x": t}):
        t = "<已遮蔽>"
    t = " ".join(t.split())
    return t if not truncate or len(t) <= TARGET_MAX else t[:TARGET_MAX] + "..."


def _now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _log(path, entry):
    if not path:
        return
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def _pane_of(herdr, agent, box=None, issue=None, ws=None):
    code = herdr_space.code_for(ws) or herdr_space.box_code(box)
    if code:
        box = box or os.path.join(ws, ".box")
        match = re.fullmatch(rf"{code}-i([0-9]+)-([a-z-]+?)(?:-r([0-9]+))?", agent)
        if not match or (issue is not None and str(issue) != match[1]):
            return None
        issue = int(match[1])
        slot = team_layout.role_of_agent(agent)
        if match[2] == "test-writer":
            slot = team_layout.slot_key("tester", int(match[3] or 1) + 1)
        if not slot:
            return None
    r = herdr("agent", "list")
    for a in (r.get("result") or {}).get("agents", []):
        if a.get("name") == agent and (not code or team_layout.registered(box, issue, a, slot)):
            return a.get("pane_id")
    return None


def _read_screen(herdr, pane):
    r = herdr("pane", "read", pane, "--source", "visible")
    text = (r.get("raw") or (r.get("result") or {}).get("text", "")) if isinstance(r, dict) else ""
    if not text.strip():
        r = herdr("pane", "read", pane, "--source", "recent-unwrapped", "--lines", "80")
        text = (r.get("raw") or (r.get("result") or {}).get("text", "")) if isinstance(r, dict) else ""
    return text


def _layout(r):
    if not isinstance(r, dict):
        return {}
    res = r.get("result") or {}
    return res.get("layout") or (res.get("neighbor") or {}).get("layout") or (res.get("resize") or {}).get("layout") or {}


def _ratios(layout):
    return {sp.get("id"): sp.get("ratio") for sp in layout.get("splits") or [] if isinstance(sp.get("ratio"), (int, float))}


def _moved(before, after):
    return sum(abs(after[k] - before[k]) for k in before if k in after)


def _collapsed_prompt(p):
    return p is not None and bool(p.get("collapsed"))


def _ambiguous_prompt(p):
    return p is not None and bool(p.get("ambiguous"))


def _unreadable_prompt(p):
    return _collapsed_prompt(p) or _ambiguous_prompt(p)


def _restore_command(original, current):
    if not current or current.get("type") != "command" or current.get("collapsed"):
        return original
    narrow = original["visible"]
    wide = current.get("visible") or current["command"]
    if narrow == wide:
        return original

    def gaps(text):
        result = {}
        removed = 0
        for match in re.finditer(r"\s+", text):
            result[match.start() - removed] = match.group()
            removed += len(match.group())
        return result

    left, right = gaps(narrow), gaps(wide)
    chars = re.sub(r"\s+", "", narrow)
    if chars != re.sub(r"\s+", "", wide):
        return original
    parts = []
    for i, char in enumerate(chars):
        x, y = left.get(i, ""), right.get(i, "")
        if x != y and "\n" not in (x, y):
            return original
        parts.extend((y if x == "\n" else x, char))
    command = "".join(parts)
    return dict(current, command=command, ambiguous="\n" in command)


def _grow_and_read(herdr, pane, kind, grow="up", back="down", unreadable=_collapsed_prompt, then=None, original=None):
    try:
        lay = _layout(herdr("pane", "layout", "--pane", pane))
        if lay.get("zoomed") is not False:
            return None
        nb = ((herdr("pane", "neighbor", "--direction", grow, "--pane", pane).get("result") or {})
              .get("neighbor") or {}).get("neighbor_pane_id")
    except Exception:  # noqa: BLE001
        return None
    if not nb:
        if grow == "left":
            return _grow_and_read(herdr, pane, kind, "right", "left", unreadable, then, original)
        return then() if then else None
    before = _ratios(lay)
    after = before
    unchanged = False
    try:
        for _ in range(GROW_STEPS):
            after = _ratios(_layout(herdr("pane", "resize", "--pane", pane, "--direction", grow,
                                          "--amount", str(GROW_STEP)))) or after
            for _ in range(READ_TRIES):
                _sleep(READ_WAIT_S)
                screen = _read_screen(herdr, pane)
                p = parse_prompt(screen, kind, preserve_lines=True)
                if original:
                    unchanged = p == original
                    p = _restore_command(original, p)
                    if not _moved(before, after):
                        continue
                elif grow in ("left", "right") and _ambiguous_prompt(p) and not _ambiguous_prompt(parse_prompt(screen, kind)):
                    p = {"type": "command", "command": p["visible"], "unverified": True}
                if p is None or not unreadable(p):
                    return then(p) if then and _ambiguous_prompt(p) else p
        if original and _moved(before, after):
            if not original.get("claude_bash") and _ambiguous_prompt(parse_prompt(screen, kind)):
                return None
            if p.get("command"):
                return dict(p, ambiguous=False, unverified=True)
            if unchanged:
                return dict(original, command=original["visible"], ambiguous=False, unchanged_wrap=kind == "codex")
        return None
    except Exception:  # noqa: BLE001
        return None
    finally:
        moved = round(_moved(before, after), 6)
        if moved > 0:
            try:
                herdr("pane", "resize", "--pane", nb, "--direction", back, "--amount", str(moved))
            except Exception:  # noqa: BLE001
                pass


def _notify_hook_rejection(herdr, pane, agent, reason):
    for _ in range(10):
        time.sleep(0.1)
        screen = _read_screen(herdr, pane)
        if screen.strip() and not parse_prompt(screen) and not any(
                line.rstrip() == " Do you want to proceed?" for line in screen.splitlines()):
            herdr_drive.prompt_agent(lambda argv: herdr(*argv), lambda: _read_screen(herdr, pane),
                                     agent, f"指令已拒絕。{reason}。請改用政策允許的做法繼續。")
            return


def handle(pol, role, kind, agent, ctx, cwd, herdr, audit_file, now=None, *, expected_screen=None, resolve=False,
           before_send=None):
    pane = _pane_of(herdr, agent, ctx.get("box"), ctx.get("issue"), ctx.get("ws"))
    if not pane:
        return {"action": "none", "reason": f"找不到 agent {agent}"}
    screen = _read_screen(herdr, pane)
    prompt = parse_prompt(screen, kind, preserve_lines=True)
    if expected_screen is not None:
        if expected_screen.strip() not in (screen.strip(), herdr_drive.redact(screen).strip()) or _collapsed_prompt(prompt):
            return {"action": "none", "reason": "提示已改變或無法辨識"}

    def widen(original=None):
        return _grow_and_read(herdr, pane, kind, "left", "right", _unreadable_prompt, original=original)

    if _collapsed_prompt(prompt):
        prompt = _grow_and_read(herdr, pane, kind, then=widen) or prompt
    elif _ambiguous_prompt(prompt):
        prompt = widen(prompt) or prompt
    if prompt is None:
        return {"action": "none", "reason": "畫面上沒有核准提示"}
    rctx = dict(ctx, agent=agent)
    if "result_hash" not in rctx:
        rctx["result_hash"] = uncovered.round_hash(ctx.get("box"), agent)
    verdict, why, cls, rule = classify_prompt(pol, role, prompt, rctx, cwd)
    if bool(prompt.get("agy")) != (kind == "agy"):
        verdict, why, cls, rule = "escalate", "提示與 agent 種類不符", "major", "unverifiable"
    elif (kind == "agy" or prompt.get("hook_reason")) and verdict != "escalate" and _read_screen(herdr, pane) != screen:
        verdict, why, cls, rule = "escalate", "提示已改變", "major", "unverifiable"
    if expected_screen is not None and ((not resolve and verdict != "approve") or _read_screen(herdr, pane) != screen):
        return {"action": "none", "reason": "未獲准或提示已改變"}
    action = {"approve": "approved", "reject": "rejected", "escalate": "escalate"}[verdict]
    key = None
    if verdict == "approve":
        key = "1" if prompt.get("hook_reason") else APPROVE_KEY.get(kind)
        if prompt["type"] == "edit" and kind != "codex":
            key = None
        if key is None:
            verdict, action, why = "escalate", "escalate", f"{kind} 的批准按鍵沒有實測確認，不代按並上報"
            cls, rule = "major", "unverifiable"
    elif verdict == "reject":
        key = REJECT_KEY
        if prompt.get("hook_reason"):
            why = f"{prompt['hook_reason']}。{why}"
    if key is not None:
        if before_send is not None:
            before_send(action)
        _send(herdr, pane, key)
    target = prompt.get("command") or prompt.get("path") or " ".join(prompt.get("paths") or [])
    if prompt["type"] == "conflict":
        target = prompt.get("visible", "")
    verdict_name = "auto" if (action == "approved" and cls == "auto") else \
        {"approved": "allow", "rejected": "deny", "escalate": "uncovered"}[action]
    audit_type = "command" if prompt.get("agy") else prompt["type"]
    entry = {"ts": now or _now(), "role": role, "type": audit_type, "action": action, "verdict": verdict_name,
             "class": cls, "rule": rule, "target": _mask(target), "basis": _mask(why)}
    _log(audit_file, entry)
    if action == "rejected" and prompt.get("hook_reason"):
        _notify_hook_rejection(herdr, pane, agent, _mask(why, truncate=False))
    result = {"action": action, "type": prompt["type"], "target": entry["target"], "basis": entry["basis"]}
    if prompt.get("agy") and action == "escalate":
        result.update(pane=pane, reason=_mask(prompt["reason"], truncate=False), target=_mask(target, truncate=False))
        result["basis"] = f"{result['basis']}（pane {pane}，{result['reason']}）"
    return result


def reject_superseded(herdr, agent, role=None, audit_file=None, now=None, kind=None):
    box = os.path.dirname(audit_file) if audit_file else None
    pane = _pane_of(herdr, agent, box)
    if not pane:
        return None
    prompt = parse_prompt(herdr_drive.strip_input_box(_read_screen(herdr, pane)), kind)
    if prompt is None or prompt.get("pending_options") or prompt.get("type") not in ("command", "edit", "terminal_input"):
        return None
    _send(herdr, pane, REJECT_KEY)
    target = prompt.get("command") or prompt.get("path") or " ".join(prompt.get("paths") or [])
    _log(audit_file, {"ts": now or _now(), "role": role or "", "type": prompt["type"], "action": "rejected",
                      "verdict": "deny", "class": "contract", "rule": "superseded", "target": _mask(target),
                      "basis": "任務內容已改變，舊任務的核准提示被新任務取代：送 esc 拒絕（不批准）後交派新任務（#535）"})
    return prompt


def _entries(path):
    out = []
    try:
        with open(path, encoding="utf-8") as f:
            for ln in f:
                if ln.strip():
                    try:
                        out.append(json.loads(ln))
                    except ValueError:
                        continue
    except OSError:
        return []
    return out


def audit_section(path):
    es = _entries(path)
    if not es:
        return ""
    total = Counter()
    roles = {}
    for e in es:
        action = e.get("action")
        total[action] += 1
        roles.setdefault(e.get("role") or "未指定", Counter())[action] += 1

    def counts(n):
        return f"批准 {n['approved']}、拒絕 {n['rejected']}、上報 {n['escalate']}"

    rows = [f"- {_mask(role)}：{counts(n)}" for role, n in sorted(roles.items())]
    return (f"## 核准紀錄\n共 {len(es)} 次：{counts(total)}\n"
            + _auto_summary(es) + "\n" + "\n".join(rows) + "\n")


def _auto_summary(es):
    auto = [e for e in es if e.get("class") in ("auto", "contract", "major")]
    if not auto:
        return ""
    k = {c: sum(1 for e in auto if e.get("class") == c) for c in ("auto", "contract", "major")}
    by = {}
    for e in auto:
        key = (e.get("class"), str(e.get("rule", "")))
        by[key] = by.get(key, 0) + 1
    names = {"auto": "自動放行", "contract": "拒絕", "major": "上報"}
    parts = [f"{names[c]}／{_mask(r).replace('|', '')} {n}" for (c, r), n in sorted(by.items())]
    return (f"自動判定：自動放行 {k['auto']}、拒絕 {k['contract']}、上報 {k['major']}（{'；'.join(parts)}）\n")


def main(argv=None, herdr=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    h = sub.add_parser("handle")
    h.add_argument("--agent", required=True)
    h.add_argument("--kind", required=True, choices=sorted(APPROVE_KEY))
    h.add_argument("--role", required=True)
    h.add_argument("--cwd")
    h.add_argument("--policy")
    h.add_argument("--audit-file")
    h.add_argument("--machine")
    h.add_argument("--repo")
    for k in ("worktree", "box", "ws", "skill", "config-dir"):
        h.add_argument(f"--{k}")
    a = ap.parse_args(argv)
    ctx = {k: v for k, v in (("worktree", a.worktree), ("box", a.box), ("ws", a.ws), ("skill", a.skill),
                             ("config_dir", a.config_dir), ("repo", a.repo)) if v}
    if herdr is None:
        herdr_drive.MACHINE = a.machine
        herdr = herdr_drive.herdr
    res = handle(policy.load(a.policy), a.role, a.kind, a.agent, ctx, a.cwd, herdr, a.audit_file)
    print(json.dumps(res, ensure_ascii=False))
    return {"approved": 0, "rejected": 2, "escalate": 3, "none": 4}[res["action"]]


if __name__ == "__main__":
    sys.exit(main())
