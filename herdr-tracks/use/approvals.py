#!/usr/bin/env python3
"""核准提示處理（#205）：agent 在 herdr pane 內遇到核准提示時，只能由這支工具依政策判定後回應。

規則（沒有無條件批准的程式路徑）：
  - 指令提示：以 uncovered.classify 判定（角色＝發出提示的 agent 的角色；它先跑 policy.decide_command）：
    政策 allow 批准、deny 拒絕；政策未涵蓋的指令由程式分類（#305）——只影響本 issue worktree 或 <box>、可還原、
    無對外寫入 → 自動放行；違反 contract 或未涵蓋的非重大（無法判定、對外讀取…）→ 送 esc 拒絕並指向替代做法；
    只有固定的重大清單（uncovered.MAJOR）→ 不按任何鍵、上報
  - 讀取工作目錄外的提示：以 policy.decide_path(read) 判定，同上
  - 信任資料夾提示：永遠不代按，上報給使用者（信任記錄見 #168、#180）
  - 只會送出三種按鍵：y（codex 單次批准）、4（claude 單次批准，「Yes, but ask again next time」）、esc（拒絕）。
    永遠允許（codex 的 p、claude 的 1、2）與 Enter 一律不送；其他 tools 的原始碼不得自己送 send-keys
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
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # python -I 不含腳本目錄
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shared"))  # 共用程式（#287）
import herdr_drive  # noqa: E402
import policy  # noqa: E402
import report  # noqa: E402
import uncovered  # noqa: E402

ALLOWED_KEYS = {"y": "codex 單次批准", "4": "claude 單次批准（Yes, but ask again next time）", "esc": "拒絕"}
APPROVE_KEY = {"codex": "y", "claude": "4"}
REJECT_KEY = "esc"
TARGET_MAX = 120

_CODEX_Q = re.compile(r"Would you like to run the following command\?")
_CLAUDE_READ_Q = re.compile(r"Allow this read outside the working directories\?")
_TRUST_Q = re.compile(r"Quick safety check|Is this a project you created or one you trust|Yes, I trust this folder")
_OPTION = re.compile(r"^\s*(?:[›❯>]\s*)?\d+[.)]\s")
_PATH = re.compile(r"(/[^\s)\"']+|[A-Za-z]:[\\/][^\s)\"']*)")
_HOME = re.compile(r"(?:/home/[^/\s]+|/Users/[^/\s]+|[A-Za-z]:[\\/]+Users[\\/]+[^\\/\s]+)")


def parse_prompt(screen):
    """從 pane 畫面辨認核准提示；回傳 {"type": command|read_outside|trust, ...}，沒有提示回傳 None。"""
    text = screen or ""
    lines = text.splitlines()
    if _TRUST_Q.search(text):
        return {"type": "trust"}
    for i, ln in enumerate(lines):
        if _CODEX_Q.search(ln):
            cmd = ""
            started = False
            for nxt in lines[i + 1:]:
                if not started:
                    m = re.match(r"^\s*\$\s+(.*)$", nxt)
                    if m:
                        started = True
                        cmd = m.group(1).strip()
                    elif _OPTION.match(nxt):
                        break
                    continue
                if _OPTION.match(nxt):
                    break
                # 空行是指令內的段落分隔（多段落 commit 訊息），不是指令結束；一律讀到選項行為止（#222）
                if not nxt.strip():
                    cmd += "\n"
                else:
                    cmd += ("" if cmd.endswith("\n") or not cmd else " ") + nxt.strip()
            return {"type": "command", "command": cmd.strip()}
        if _CLAUDE_READ_Q.search(ln):
            window = lines[max(0, i - 6):i] + lines[i + 1:i + 4]
            for w in reversed(window):
                m = _PATH.search(w)
                if m:
                    return {"type": "read_outside", "path": m.group(1)}
            return {"type": "read_outside", "path": ""}
    return None


def classify_prompt(pol, role, prompt, ctx, cwd=None):
    """回傳 (approve|reject|escalate, 依據, 分類, 規則 id)。分類：policy（政策明確判定）、auto（自動放行）、
    contract（違反 contract 或未涵蓋的非重大，拒絕）、major（固定重大清單，上報）。"""
    t = prompt.get("type")
    if t == "trust":
        return "escalate", "信任資料夾提示一律由使用者處理（#168、#180），不代按", "major", "trust"
    if t == "command":
        cmd = prompt.get("command") or ""
        if not cmd.strip():
            return "reject", "解析不出提示中的指令（政策檔 herdr-tracks/policy.default.toml，#305）：非重大，送 esc 讓 agent 以完整、單純的寫法重試", "contract", "unverifiable"
        r = uncovered.classify(pol, role, cmd, ctx, cwd)
        v, why, rule = r["verdict"], r["reason"], r["rule"]
        if v == "allow":
            return "approve", why or "政策允許", "policy", rule
        if v == "auto":
            return "approve", why, "auto", rule
        if v == "deny":
            return "reject", why or "政策禁止", ("policy" if rule == "policy" else "contract"), rule
        return "escalate", why, "major", rule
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
    """回傳 (approve|reject|escalate, 依據)。approve 只來自政策明確 allow 或 #305 的自動放行（白名單、範圍內）。"""
    return classify_prompt(pol, role, prompt, ctx, cwd)[:2]


def _send(herdr, pane, key):
    """唯一送出按鍵的地方，且只接受 ALLOWED_KEYS。"""
    if key not in ALLOWED_KEYS:
        raise ValueError(f"不允許送出按鍵 {key!r}（只有 {', '.join(ALLOWED_KEYS)}）")
    herdr("pane", "send-keys", pane, key)


def _mask(text):
    t = herdr_drive.redact(text or "")
    t = _HOME.sub("~", t)
    if report._scan({"x": t}):
        t = "<已遮蔽>"
    t = " ".join(t.split())
    return t if len(t) <= TARGET_MAX else t[:TARGET_MAX] + "..."


def _now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _log(path, entry):
    if not path:
        return
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def _pane_of(herdr, agent):
    r = herdr("agent", "list")
    for a in (r.get("result") or {}).get("agents", []):
        if a.get("name") == agent:
            return a.get("pane_id")
    return None


def _read_screen(herdr, pane):
    r = herdr("pane", "read", pane, "--source", "visible")
    text = (r.get("raw") or (r.get("result") or {}).get("text", "")) if isinstance(r, dict) else ""
    if not text.strip():
        r = herdr("pane", "read", pane, "--source", "recent-unwrapped", "--lines", "80")
        text = (r.get("raw") or (r.get("result") or {}).get("text", "")) if isinstance(r, dict) else ""
    return text


def handle(pol, role, kind, agent, ctx, cwd, herdr, audit_file, now=None):
    """讀 agent 的 pane、辨認提示、依政策回應並寫稽核。回傳 {"action": approved|rejected|escalate|none, ...}。"""
    pane = _pane_of(herdr, agent)
    if not pane:
        return {"action": "none", "reason": f"找不到 agent {agent}"}
    prompt = parse_prompt(_read_screen(herdr, pane))
    if prompt is None:
        return {"action": "none", "reason": "畫面上沒有核准提示"}
    verdict, why, cls, rule = classify_prompt(pol, role, prompt, ctx, cwd)
    action = {"approve": "approved", "reject": "rejected", "escalate": "escalate"}[verdict]
    if verdict == "approve":
        key = APPROVE_KEY.get(kind)
        if key is None:
            verdict, action, why = "escalate", "escalate", f"{kind} 的批准按鍵沒有實測確認，不代按並上報"
            cls, rule = "major", "unverifiable"
        else:
            _send(herdr, pane, key)
    elif verdict == "reject":
        _send(herdr, pane, REJECT_KEY)
    target = prompt.get("command") or prompt.get("path") or ""
    verdict_name = "auto" if (action == "approved" and cls == "auto") else \
        {"approved": "allow", "rejected": "deny", "escalate": "uncovered"}[action]
    entry = {"ts": now or _now(), "role": role, "type": prompt["type"], "action": action, "verdict": verdict_name,
             "class": cls, "rule": rule, "target": _mask(target), "basis": _mask(why)}
    _log(audit_file, entry)
    return {"action": action, "type": prompt["type"], "target": entry["target"], "basis": entry["basis"]}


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
    """稽核紀錄 → 留言的「## 核准紀錄」段落；沒有紀錄回傳空字串。只寫角色，不寫 agent 名稱。"""
    es = _entries(path)
    if not es:
        return ""
    n = {"approved": 0, "rejected": 0, "escalate": 0}
    for e in es:
        n[e.get("action")] = n.get(e.get("action"), 0) + 1
    rows = ["| 時間 | 角色 | 類型 | 動作 | 依據 | 摘要 |", "|---|---|---|---|---|---|"]
    names = {"approved": "批准", "rejected": "拒絕", "escalate": "上報"}
    for e in es:
        cell = lambda k: _mask(str(e.get(k, ""))).replace("|", "\\|")  # noqa: E731
        rows.append(f"| {e.get('ts', '')} | {cell('role')} | {cell('type')} | {names.get(e.get('action'), cell('action'))} "
                    f"| {cell('basis')} | {cell('target')} |")
    return (f"## 核准紀錄\n共 {len(es)} 次：批准 {n['approved']}、拒絕 {n['rejected']}、上報 {n['escalate']}\n"
            + _auto_summary(es) + "\n" + "\n".join(rows) + "\n")


def _auto_summary(es):
    """#305 的自動判定摘要：程式對政策未涵蓋指令的分類（自動放行、contract 拒絕、重大清單上報）與各規則次數。"""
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
