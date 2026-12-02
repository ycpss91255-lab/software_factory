#!/usr/bin/env python3
"""唯讀預檢：herdr + agent CLI + forge 帳號 + 遠端機器（SSH 金鑰）。不修改任何東西。
用法：preflight.py [config.toml]    結束碼 0=全過、1=有失敗"""
import json, os, shutil, subprocess, sys, tomllib

SSHQ = ["-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=8"]
def run(cmd, timeout=15):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
        return p.returncode, p.stdout.strip(), p.stderr.strip()
    except Exception as e:
        return 99, "", str(e)


def collect(cfg, run=run, which=shutil.which):
    """回傳 [(ok, 名稱, 細節, 補法)]。run／which 可注入，方便測試。"""
    rows = []

    def add(ok, name, detail="", fix=""):
        rows.append((ok, name, detail, fix))

    # herdr
    if which("herdr"):
        rc, out, _ = run(["herdr", "--version"])
        add(True, "herdr 已安裝", out)
        rc, out, err = run(["herdr", "agent", "list"])
        add(rc == 0, "herdr server 可連線", "" if rc == 0 else err[:80], "啟動 herdr 並確認在 herdr pane 內（HERDR_ENV=1）")
    else:
        add(False, "herdr 已安裝", "", "安裝 herdr")
    # agent CLIs
    need = set(cfg.get("roles", {"x": "claude"}).values()) | {"claude"}
    for k in sorted(need):
        add(bool(which(k)), f"agent CLI：{k}", which(k) or "", f"安裝 {k}")
    # forge
    f = cfg.get("forge", {})
    if f.get("type", "github") == "github":
        if which("gh"):
            for role, acct in f.get("accounts", {}).items():
                rc, _, _ = run(["gh", "auth", "token", "--user", acct, "--hostname", f.get("host", "github.com")])
                add(rc == 0, f"gh 帳號 {role}={acct}", "", f"gh auth login（登入 {acct}）")
            if f.get("repo"):
                rc, out, _ = run(["gh", "repo", "view", f["repo"], "--json", "viewerPermission"])
                add(rc == 0, f"repo 可存取：{f['repo']}", out if rc == 0 else "", "確認 admin 帳號對該 repo 有權限")
        else:
            add(False, "gh 已安裝", "", "安裝 gh")
    else:
        add(False, "forge：gitlab", "尚未實作", "第二階段")
    # 遠端
    m = cfg.get("machine")
    if m:
        rc, out, _ = run(["herdr", "machine", "list", "--json"])
        got = [x for x in (json.loads(out) if rc == 0 and out else []) if x.get("label") == m["label"]]
        add(bool(got and got[0].get("enabled")), f"herdr machine：{m['label']}", "", f"herdr machine add {m['ssh_target']} --label {m['label']}")
        key = os.path.expanduser(m.get("ssh_key", ""))
        add(os.path.exists(key), "SSH 私鑰存在", key, f"ssh-keygen -t ed25519 -f {key}")
        rc, out, err = run(["ssh", "-i", key, *SSHQ, m["ssh_target"], "echo ok"])
        add(rc == 0, "SSH 免密碼登入", "" if rc == 0 else "被拒絕", "把公鑰加進遠端（管理員帳號寫 C:\\ProgramData\\ssh\\administrators_authorized_keys）")
        rc, out, _ = run(["herdr", "--machine", m["label"], "agent", "list"])
        add(rc == 0, "遠端 herdr 轉發", "", "遠端需先啟動 herdr；必要時 herdr machine reconnect")
        # 遠端 CLI 檢查走 ssh（遠端預設 shell 為 cmd）
        for k in sorted(need | {"git", "gh"}):
            rc, out, _ = run(["ssh", "-i", key, *SSHQ, m["ssh_target"], f"where {k}"])
            add(rc == 0, f"遠端 CLI：{k}", out.splitlines()[0] if rc == 0 and out else "", f"在遠端安裝 {k}")
        # 遠端 forge 帳號：只看結束碼，不讀取、不回傳 token
        for role, acct in f.get("accounts", {}).items():
            rc, _, _ = run(["ssh", "-i", key, *SSHQ, m["ssh_target"],
                            f"gh auth token --user {acct} --hostname {f.get('host', 'github.com')}"])
            add(rc == 0, f"遠端 gh 帳號 {role}={acct}", "", f"在遠端自己執行 gh auth login（登入 {acct}）；token 不從本機傳")
    return rows


def main():
    cfg = tomllib.load(open(sys.argv[1], "rb")) if len(sys.argv) > 1 else {}
    rows = collect(cfg)
    w = max(len(r[1]) for r in rows)
    for ok, name, detail, fix in rows:
        print(f"{'✓' if ok else '✗'} {name.ljust(w)}  {detail}" + ("" if ok else f"\n    → {fix}"))
    bad = sum(1 for r in rows if not r[0])
    print(f"\n{len(rows) - bad}/{len(rows)} 通過")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
