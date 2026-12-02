#!/usr/bin/env python3
"""init 預先信任 workspace（#160）：claude／codex／agy 第一次在某資料夾啟動都會問「是否信任」。

預設只 dry-run，列出將修改的檔案與內容；加 --apply（明確同意）才寫入。
寫前備份（<檔>.bak-<戳>）、冪等（已信任就不動）、保留其他設定、不寫任何 token。
"""
import argparse
import datetime
import json
import os
import sys
import tempfile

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


def _norm(p):
    p = p.replace("\\", "/").rstrip("/")
    if len(p) > 1 and p[1] == ":":        # Windows 磁碟機代號：不分大小寫
        p = p.lower()
    return p or "/"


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


def state(kind, home, path):
    """trusted／untrusted／unknown（設定檔無法解析）。"""
    try:
        _, text = _read(home, kind)
        return "trusted" if any(_covers(r, path) for r in _trusted_paths(kind, text)) else "untrusted"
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
        if state(k, home, path) == "trusted":
            continue
        if k == "claude":
            prev = f'projects[{json.dumps(path)}].hasTrustDialogAccepted = true'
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


def apply(home, changes, stamp=None):
    """依 plan 寫入；原檔存在才備份。回傳實際修改的檔案清單。無法解析的原檔不覆蓋，丟 ValueError。"""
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
                d.setdefault("projects", {}).setdefault(path, {})["hasTrustDialogAccepted"] = True
            else:
                lst = d.setdefault("trustedWorkspaces", [])
                lst.append(path)
            new = json.dumps(d, ensure_ascii=False, indent=2) + "\n"
        if text is not None:
            _atomic_write(p + ".bak-" + stamp, text)
        _atomic_write(p, new)
        done.append(p)
    return done


def main(argv=None, out=print):
    ap = argparse.ArgumentParser(description="預先信任 workspace（預設 dry-run）")
    ap.add_argument("--path", required=True, help="要信任的絕對路徑（<name>_ws 或其 .worktree 的上層）")
    ap.add_argument("--kinds", default=",".join(KINDS), help="claude,codex,agy（逗號分隔）")
    ap.add_argument("--home", default=os.path.expanduser("~"))
    ap.add_argument("--apply", action="store_true", help="明確同意：實際寫入（寫前備份）")
    a = ap.parse_args(argv)
    if not (a.path.startswith("/") or (len(a.path) > 2 and a.path[1] == ":")):
        out("✗ --path 必須是絕對路徑")
        return 2
    try:
        ch = plan(a.home, a.path, [k for k in a.kinds.split(",") if k])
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
        for p in apply(a.home, ch):
            out(f"已寫入 {p}（原檔備份為 {os.path.basename(p)}.bak-*）")
    except ValueError as e:
        out(f"✗ 設定檔無法解析，未修改：{e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
