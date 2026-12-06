#!/usr/bin/env python3
"""init 預先信任 workspace（#160）：claude／codex／agy 第一次在某資料夾啟動都會問「是否信任」。

預設只 dry-run，列出將修改的檔案與內容；加 --apply（明確同意）才寫入。
寫前備份（<檔>.bak-<戳>）、冪等（已信任就不動）、保留其他設定、不寫任何 token。

角色分權（#180）：--role init（owner 一次性同意，只可信任 --ws 的工作區根與 src）、--role lead（只可管自己建立的
`<ws>/worktree/<issue>/<slug>`；舊結構 `.worktree/<名稱>` 只能移除）；其他角色一律拒絕（結束碼 2）。範圍由政策檔 [trust] 定義（policy.decide_trust）。
沒給 --role 且沒給 --auto-config 時視為 owner 手動執行（舊行為，不限路徑）；--auto-config 一律以 lead 執行。

信任範圍（#389）：實測 claude 與 codex 都以 git repo 根為信任單位，信任 <ws>/src 即涵蓋其 linked worktree，
所以這兩個 CLI 只寫 <ws> 與 <ws>/src（REPO_SCOPED）；agy 無法在不碰真實全域狀態下實測，維持逐一寫入 worktree
（WORKTREE_KINDS），清理時移除。寫入前的備份放工作區 <ws>/.herdr-tracks/backups/，不留在家目錄。
"""
import argparse
import datetime
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # python -I 不含腳本目錄（同 #340；#373）
import policy  # noqa: E402

try:
    import tomllib
except ImportError:                       # pragma: no cover
    tomllib = None

KINDS = ("claude", "codex", "agy")
FILES = {
    "claude": ".claude.json",
    "codex": os.path.join(".codex", "config.toml"),
    "agy": os.path.join(".gemini", "antigravity-cli", "settings.json"),
}
REPO_SCOPED = ("claude", "codex")   # 信任以 git repo 根為單位（#168 claude、#389 codex 實測），src 涵蓋 worktree
WORKTREE_KINDS = tuple(k for k in KINDS if k not in REPO_SCOPED)   # 未能實測涵蓋範圍：每個 worktree 各自寫入（#389）


def backup_dir(ws):
    """寫入前備份的位置（#389）：工作區內，不留在家目錄。"""
    return os.path.join(ws, ".herdr-tracks", "backups")


def ws_targets(ws):
    """init 寫入的信任位置（#389）：只有工作區根與 src。"""
    return [ws, os.path.join(ws, "src")]


def _wt_pattern(rec, ws):
    """rec 是 <ws>/worktree/<issue>/<slug> 恰好兩層（agy 逐一寫入 worktree 的合法位置）。"""
    r, w = _norm(rec), _norm(ws).rstrip("/")
    if not r.startswith(w + "/worktree/"):
        return False
    rest = r[len(w + "/worktree/"):].split("/")
    return len(rest) == 2 and all(rest)


def stray(kind, home, ws):
    """該工作區多餘的信任紀錄（#389）：<ws> 之下除了 src 的紀錄；agy 另允許 <ws>/worktree/<issue>/<slug>。
    設定檔無法解析丟 ValueError。"""
    _, text = _read(home, kind)
    src = os.path.join(ws, "src")
    out = []
    for r in _trusted_paths(kind, text):
        if not _covers(ws, r) or _same(r, ws) or _same(r, src):
            continue
        if kind in WORKTREE_KINDS and _wt_pattern(r, ws):
            continue
        out.append(r)
    return out


def _norm(p):
    p = p.replace("\\", "/").rstrip("/")
    if len(p) > 1 and p[1] == ":":        # Windows 磁碟機代號：不分大小寫
        p = p.lower()
    return p or "/"


def _is_win(path):
    return len(path) > 2 and path[1] == ":" and path[2] in "/\\"


def _claude_key(path):
    """claude 的專案 key：Windows 路徑用斜線形式（真實 .claude.json 的 key 絕大多數是斜線，#198）；POSIX 原樣。"""
    return path.replace("\\", "/") if _is_win(path) else path


def _utf8_stdio():
    """cp950 等非 UTF-8 的 stdout 印 ✓／✗ 會 UnicodeEncodeError；強制 UTF-8 並容錯，不因編碼中斷（#198）。"""
    for st in (sys.stdout, sys.stderr):
        try:
            st.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def _covers(rec, path):
    """記錄的路徑 rec 是 path 本身或其上層（以目錄邊界比對，/w/proj 不涵蓋 /w/proj_ws）。"""
    r, p = _norm(rec), _norm(path)
    return p == r or p.startswith(r.rstrip("/") + "/")


def _read(home, kind):
    p = os.path.join(home, FILES[kind])
    if not os.path.exists(p):
        return p, None
    with open(p, encoding="utf-8") as f:
        return p, f.read()


def _trusted_paths(kind, text):
    """回傳已信任的路徑清單；解析失敗丟 ValueError。"""
    if text is None:
        return []
    if kind == "claude":
        d = json.loads(text)
        return [k for k, v in (d.get("projects") or {}).items() if isinstance(v, dict) and v.get("hasTrustDialogAccepted") is True]
    if kind == "agy":
        d = json.loads(text)
        return [x for x in (d.get("trustedWorkspaces") or []) if isinstance(x, str)]
    d = tomllib.loads(text)
    return [k for k, v in (d.get("projects") or {}).items() if isinstance(v, dict) and v.get("trust_level") == "trusted"]


def _same(rec, path):
    return _norm(rec) == _norm(path)


def state(kind, home, path, strict=False):
    """trusted／untrusted／unknown（設定檔無法解析）。
    strict=True 只認「該路徑本身」有記錄：實測 claude 的信任不涵蓋子資料夾（#168），預檢與寫入都用嚴格比對。"""
    match = _same if strict else _covers
    try:
        _, text = _read(home, kind)
        return "trusted" if any(match(r, path) for r in _trusted_paths(kind, text)) else "untrusted"
    except (ValueError, OSError):
        return "unknown"


def _toml_str(s):
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def plan(home, path, kinds):
    """回傳要做的變更清單（只含尚未信任者）；不寫入任何檔案。"""
    out = []
    for k in kinds:
        if k not in KINDS:
            raise ValueError(f"不支援的 agent：{k}（可用：{', '.join(KINDS)}）")
        if state(k, home, path, strict=True) == "trusted":   # 上層有記錄不算（不涵蓋子資料夾）
            continue
        if k == "claude":
            prev = f'projects[{json.dumps(_claude_key(path))}].hasTrustDialogAccepted = true'
        elif k == "codex":
            prev = f'[projects.{_toml_str(path)}]\ntrust_level = "trusted"'
        else:
            prev = f'trustedWorkspaces += [{json.dumps(path)}]'
        out.append({"kind": k, "file": os.path.join(home, FILES[k]), "path": path, "preview": prev})
    return out


def _atomic_write(p, text):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(p), prefix=".trust-")
    with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    os.replace(tmp, p)


def _backup(bdir, p, stamp, text):
    """原檔備份到 bdir（#389：工作區內），檔名保留設定檔名以便辨認。"""
    _atomic_write(os.path.join(bdir, os.path.basename(p) + ".bak-" + stamp), text)


def apply(home, changes, stamp=None, *, backup_dir):
    """依 plan 寫入；原檔存在才備份到 backup_dir（工作區內，#389）。回傳實際修改的檔案清單。無法解析的原檔不覆蓋，丟 ValueError。"""
    stamp = stamp or datetime.datetime.now().strftime("%Y%m%d%H%M%S")
    done = []
    for c in changes:
        k, path = c["kind"], c["path"]
        p, text = _read(home, k)
        _trusted_paths(k, text)           # 先驗證可解析，失敗就不動這個檔
        if k == "codex":
            new = (text or "")
            if new and not new.endswith("\n"):
                new += "\n"
            new += ("\n" if new else "") + c["preview"] + "\n"
        else:
            d = json.loads(text) if text else {}
            if k == "claude":
                d.setdefault("projects", {}).setdefault(_claude_key(path), {})["hasTrustDialogAccepted"] = True
            else:
                lst = d.setdefault("trustedWorkspaces", [])
                lst.append(path)
            new = json.dumps(d, ensure_ascii=False, indent=2) + "\n"
        if text is not None:
            _backup(backup_dir, p, stamp, text)
        _atomic_write(p, new)
        done.append(p)
    return done


def _remove_toml_block(text, path):
    """從 codex 的 config.toml 移除 [projects."<path>"] 表；只動該表，其餘原樣保留。"""
    header = f"[projects.{_toml_str(path)}]"
    lines = text.splitlines(keepends=True)
    out, skipping, removed = [], False, False
    for ln in lines:
        st = ln.strip()
        if st == header:
            skipping, removed = True, True
            continue
        if skipping and st.startswith("["):
            skipping = False
        if skipping:
            continue
        out.append(ln)
    new = "".join(out)
    return (new.rstrip("\n") + "\n" if new.strip() else ""), removed


def unapply(home, path, kinds, stamp=None, *, backup_dir):
    """移除該路徑本身的信任記錄（只動精確相同的路徑，不動上層或其他路徑）。
    寫前備份；原檔無法解析就丟 ValueError 且不動。回傳實際修改的檔案。"""
    stamp = stamp or datetime.datetime.now().strftime("%Y%m%d%H%M%S")
    done = []
    for k in kinds:
        if k not in KINDS:
            raise ValueError(f"不支援的 agent：{k}（可用：{', '.join(KINDS)}）")
        p, text = _read(home, k)
        recs = _trusted_paths(k, text)
        if text is None or not any(_same(r, path) for r in recs):
            continue
        if k == "codex":
            new = text
            for r in [r for r in recs if _same(r, path)]:
                new, _ = _remove_toml_block(new, r)
        else:
            d = json.loads(text)
            if k == "claude":
                proj = d.get("projects") or {}
                for key in [x for x in proj if _same(x, path)]:
                    if isinstance(proj[key], dict):
                        proj[key].pop("hasTrustDialogAccepted", None)
                        if not proj[key]:
                            del proj[key]
            else:
                d["trustedWorkspaces"] = [x for x in d.get("trustedWorkspaces", []) if not (isinstance(x, str) and _same(x, path))]
            new = json.dumps(d, ensure_ascii=False, indent=2) + "\n"
        _backup(backup_dir, p, stamp, text)
        _atomic_write(p, new)
        done.append(p)
    return done


def _under(path, root):
    """path 在 root 之下（正規化後以目錄邊界比對，擋 .. 逃逸）。"""
    if ".." in path.replace("\\", "/").split("/"):
        return False
    r, p = _norm(root), _norm(path)
    return p.startswith(r.rstrip("/") + "/")


def _auto_settings(cfg_path):
    """讀設定檔的 [trust]／[workspace]：回傳 (auto_worktrees, roots, kinds)。"""
    with open(cfg_path, "rb") as f:
        cfg = tomllib.load(f)
    t = cfg.get("trust") or {}
    roots = t.get("roots")
    if not roots:   # 預設為整個工作區 ws_dir（#180）；能寫入哪些路徑由角色決定，不靠縮小 roots
        ws = (cfg.get("workspace") or {}).get("ws_dir")
        roots = [os.path.expanduser(ws)] if ws else []
    return bool(t.get("auto_worktrees", False)), [os.path.expanduser(r) for r in roots], list(t.get("kinds") or KINDS)


def _cfg_workspace(cfg_path):
    """設定檔的 [workspace]：回傳 ws_dir 或 None（worktree 目錄固定為 <ws>/worktree，#238；舊的 worktree_dir 設定不再生效）。"""
    with open(cfg_path, "rb") as f:
        w = tomllib.load(f).get("workspace") or {}
    ws = w.get("ws_dir")
    return os.path.expanduser(ws) if ws else None


def _authorize(role, path, ws, explicit, remove=False):
    """角色可否寫入或移除 path 的信任記錄；回傳 None 表示允許，否則回傳拒絕理由。"""
    if role == "init" and not explicit and not ws:
        return None                         # 舊行為：owner 手動執行，不限路徑
    if not ws:
        return f"角色 {role} 需要 --ws（或設定檔 [workspace] ws_dir）才能判定可信任的範圍"
    try:
        verdict, why = policy.decide_trust(policy.load(), role, path, {"ws": ws}, remove=remove)
    except (OSError, ValueError) as e:
        return f"讀不到政策檔：{e}"
    return None if verdict == "allow" else why


def main(argv=None, out=print):
    ap = argparse.ArgumentParser(description="預先信任 workspace（預設 dry-run）")
    ap.add_argument("--path", required=True, help="要信任的絕對路徑（<name>_ws、其 src，或 <name>_ws/worktree/<issue>/<slug>）")
    ap.add_argument("--kinds", default=",".join(KINDS), help="claude,codex,agy（逗號分隔）")
    ap.add_argument("--home", default=os.path.expanduser("~"))
    ap.add_argument("--apply", action="store_true", help="明確同意：實際寫入（寫前備份）")
    ap.add_argument("--remove", action="store_true", help="移除該路徑本身的信任記錄（預設 dry-run，加 --apply 才寫）")
    ap.add_argument("--role", help="寫入者角色：init（owner，信任工作區根與 src）、lead（只管自己的 worktree）；其他角色拒絕")
    ap.add_argument("--ws", help="<name>_ws 工作區根（角色範圍的基準；沒給時用 --auto-config 設定檔的 [workspace] ws_dir）")
    ap.add_argument("--auto-config", help="設定檔；其 [trust] auto_worktrees=true 且路徑在 roots 之下才寫入（建立 worktree 時用，#168）")
    a = ap.parse_args(argv)
    if not (a.path.startswith("/") or (len(a.path) > 2 and a.path[1] == ":")):
        out("✗ --path 必須是絕對路徑")
        return 2
    kinds = [k for k in a.kinds.split(",") if k]
    explicit = a.role is not None
    role = a.role or ("lead" if a.auto_config else "init")
    ws = os.path.expanduser(a.ws) if a.ws else None
    if a.auto_config:
        if role != "lead":
            out("✗ --auto-config 只能以 lead 角色執行（建立 worktree 時自動信任）")
            return 2
        try:
            auto, roots, kinds = _auto_settings(a.auto_config)
            cws = _cfg_workspace(a.auto_config)
        except (OSError, ValueError) as e:
            out(f"✗ 讀不到設定檔 [trust]：{e}")
            return 2
        ws = ws or cws
        if not auto:
            out(f"此路徑尚未信任：{a.path}（[trust] auto_worktrees 未開啟；agent 第一次啟動會卡在信任提示。"
                "要自動信任請在 init 時把 auto_worktrees 設為 true，或手動執行 trust.py --apply）")
            return 0
        if not any(_under(a.path, r) for r in roots):
            out(f"✗ {a.path} 不在 [trust] roots 之下，拒絕寫入")
            return 2
        a.apply = True                      # 設定檔的 auto_worktrees = true 即為使用者的明確同意
    denied = _authorize(role, a.path, ws, explicit or bool(a.auto_config), remove=a.remove)
    if denied:
        out(f"✗ {denied}")
        return 2
    if a.apply and not ws:
        out("✗ --apply 需要 --ws（或 --auto-config 設定檔的 [workspace] ws_dir）：寫入前的備份放在 <ws>/.herdr-tracks/backups/，不留在家目錄（#389）")
        return 2
    bdir = backup_dir(ws) if ws else None
    if a.remove:
        try:
            if not a.apply:
                out(f"dry-run：將移除 {a.path} 的信任記錄（{', '.join(kinds)}）；加 --apply 才會寫入（寫前備份）")
                return 0
            for p in unapply(a.home, a.path, kinds, backup_dir=bdir):
                out(f"已移除記錄 {p}（原檔備份在 {bdir}）")
        except ValueError as e:
            out(f"✗ {e}")
            return 1
        return 0
    if role == "lead":    # claude／codex 由 src 的信任涵蓋 worktree，不逐一寫入（#389）
        skipped = [k for k in kinds if k in REPO_SCOPED]
        kinds = [k for k in kinds if k not in REPO_SCOPED]
        if skipped:
            out(f"略過 {', '.join(skipped)}：信任以 git repo 為單位，<ws>/src 的信任已涵蓋 worktree，不寫入 worktree 紀錄（#389）")
    try:
        ch = plan(a.home, a.path, kinds)
    except ValueError as e:
        out(f"✗ {e}")
        return 2
    if not ch:
        out("✓ 全部已信任，無需修改")
        return 0
    for c in ch:
        out(f"- {c['kind']}：{c['file']}\n    {c['preview']}")
    if not a.apply:
        out("dry-run：未寫入任何檔案；確認後加 --apply 才會寫入（寫前備份）")
        return 0
    try:
        for p in apply(a.home, ch, backup_dir=bdir):
            out(f"已寫入 {p}（原檔備份在 {bdir}）")
    except ValueError as e:
        out(f"✗ 設定檔無法解析，未修改：{e}")
        return 1
    return 0


if __name__ == "__main__":
    _utf8_stdio()
    sys.exit(main())
