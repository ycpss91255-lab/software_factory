#!/usr/bin/env python3
import argparse
import datetime
import json
import os
import re
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import policy  # noqa: E402
import removed_keys  # noqa: E402
import target  # noqa: E402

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
REPO_SCOPED = ("claude", "codex")
WORKTREE_KINDS = tuple(k for k in KINDS if k not in REPO_SCOPED)


def backup_dir(ws):
    return os.path.join(ws, ".herdr-tracks", "backups")


WS_ONLY = ("codex",)


def ws_targets(ws):
    return [ws, target.path(ws)]


def ws_kinds(ws, path):
    return list(KINDS) if _same(path, ws) else [k for k in KINDS if k not in WS_ONLY]


def _wt_pattern(rec, ws):
    r, w = _norm(rec), _norm(ws).rstrip("/")
    if not r.startswith(w + "/worktree/"):
        return False
    rest = r[len(w + "/worktree/"):].split("/")
    return len(rest) == 2 and all(rest)


def stray(kind, home, ws, *, repo=None):
    _, text = _read(home, kind)
    src = repo or target.path(ws)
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
    if len(p) > 1 and p[1] == ":":
        p = p.lower()
    return p or "/"


def _is_win(path):
    return len(path) > 2 and path[1] == ":" and path[2] in "/\\"


def _claude_key(path):
    return path.replace("\\", "/") if _is_win(path) else path


def _utf8_stdio():
    for st in (sys.stdout, sys.stderr):
        try:
            st.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def _covers(rec, path):
    r, p = _norm(rec), _norm(path)
    return p == r or p.startswith(r.rstrip("/") + "/")


def _read(home, kind):
    p = os.path.join(home, FILES[kind])
    if not os.path.exists(p):
        return p, None
    with open(p, encoding="utf-8") as f:
        return p, f.read()


def _trusted_paths(kind, text):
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
    match = _same if strict else _covers
    try:
        _, text = _read(home, kind)
        return "trusted" if any(match(r, path) for r in _trusted_paths(kind, text)) else "untrusted"
    except (ValueError, OSError):
        return "unknown"


def _toml_str(s):
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def plan(home, path, kinds):
    out = []
    for k in kinds:
        if k not in KINDS:
            raise ValueError(f"不支援的 agent：{k}（可用：{', '.join(KINDS)}）")
        if state(k, home, path, strict=True) == "trusted":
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


def _backup(bdir, p, stamp, text, writer=_atomic_write):
    writer(os.path.join(bdir, os.path.basename(p) + ".bak-" + stamp), text)


def apply_hooks(home, changes, backup_dir, *, backup_writer=_atomic_write):
    if not changes:
        return
    path, original = _read(home, "codex")
    text = original or ""
    expected = tomllib.loads(text)
    state = expected.setdefault("hooks", {}).setdefault("state", {})
    for key, digest in changes.items():
        header = f"[hooks.state.{_toml_str(key)}]"
        value = f'trusted_hash = "{digest}"'
        if key not in state:
            text += f"\n{header}\n{value}\n"
        else:
            literal = f"[hooks.state.'{key}']"
            pattern = r"(?m)^[ \t]*(?:" + re.escape(header) + "|" + re.escape(literal) + r")[ \t]*(?:#.*)?$"
            match = re.search(pattern, text)
            if not match:
                raise ValueError(header)
            tail = text[match.end():]
            if "trusted_hash" in state[key]:
                tail = re.sub(r'''(?m)^([ \t]*trusted_hash\s*=\s*)["'][^"'\n]*["']''',
                              lambda m: m[1] + _toml_str(digest), tail, count=1)
            else:
                tail = "\n" + value + tail
            text = text[:match.end()] + tail
        state.setdefault(key, {})["trusted_hash"] = digest
    if tomllib.loads(text) != expected:
        raise ValueError(path)
    if original is not None:
        _backup(backup_dir, path, datetime.datetime.now().strftime("%Y%m%d%H%M%S%f"), original, backup_writer)
    _atomic_write(path, text)


def apply(home, changes, stamp=None, *, backup_dir, backup_writer=_atomic_write):
    stamp = stamp or datetime.datetime.now().strftime("%Y%m%d%H%M%S")
    done = []
    for c in changes:
        k, path = c["kind"], c["path"]
        p, text = _read(home, k)
        _trusted_paths(k, text)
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
            _backup(backup_dir, p, stamp, text, backup_writer)
        _atomic_write(p, new)
        done.append(p)
    return done


def _remove_toml_block(text, path):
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
    if ".." in path.replace("\\", "/").split("/"):
        return False
    r, p = _norm(root), _norm(path)
    return p.startswith(r.rstrip("/") + "/")


def _auto_settings(cfg_path):
    with open(cfg_path, "rb") as f:
        cfg = tomllib.load(f)
    t = cfg.get("trust") or {}
    roots = t.get("roots")
    if not roots:
        ws = (cfg.get("workspace") or {}).get("ws_dir")
        roots = [os.path.expanduser(ws)] if ws else []
    return bool(t.get("auto_worktrees", False)), [os.path.expanduser(r) for r in roots], list(t.get("kinds") or KINDS)


def _cfg_workspace(cfg_path, out=print):
    with open(cfg_path, "rb") as f:
        w = tomllib.load(f).get("workspace") or {}
    for key, message in removed_keys.removed_workspace_keys(w):
        out(f"⚠ 警告：設定檔 [workspace] {key} {message}")
    ws = w.get("ws_dir")
    return os.path.expanduser(ws) if ws else None


def _authorize(role, path, ws, explicit, remove=False):
    if role == "init" and not explicit and not ws:
        return None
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
            cws = _cfg_workspace(a.auto_config, out)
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
        a.apply = True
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
    if role == "lead":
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
