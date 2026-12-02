#!/usr/bin/env python3
"""唯讀預檢：herdr + agent CLI + forge 帳號 + 遠端機器（SSH 金鑰）。不修改任何東西。
用法：preflight.py [config.toml]    結束碼 0=全過、1=有失敗"""
import json, os, re, shutil, subprocess, sys, tomllib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ghscan  # noqa: E402
import roles  # noqa: E402

SSHQ = ["-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=8"]
PERM_RANK = {"NONE": 0, "READ": 1, "TRIAGE": 2, "WRITE": 3, "MAINTAIN": 4, "ADMIN": 5}
# 各角色對目標 repo 的最低權限；可用設定檔 [forge.min_permission] 覆寫
DEFAULT_MIN = {"admin": "MAINTAIN", "supervisor": "READ", "builder": "READ"}


def run(cmd, timeout=15, env=None):
    """env 只用來在行程內帶入 GH_TOKEN，不會出現在參數列。"""
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=timeout, env={**os.environ, **env} if env else None)
        return p.returncode, p.stdout.strip(), p.stderr.strip()
    except Exception as e:
        return 99, "", str(e)


def _json(text):
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return None


def _scopes(text):
    """從 `gh api -i` 輸出讀 X-OAuth-Scopes；沒有該標頭（如 fine-grained token）回傳 None。"""
    for line in text.splitlines():
        if line.lower().startswith("x-oauth-scopes:"):
            return {x.strip() for x in line.split(":", 1)[1].split(",") if x.strip()}
    return None


def check_permissions(add, role, acct, f, gh, prefix=""):
    """唯讀：只用 GET（repo view、api）。gh(args) -> (rc, out, err)，由呼叫端決定如何帶入該帳號的 token。"""
    repo = f["repo"]
    need = f.get("min_permission", {}).get(role) or DEFAULT_MIN.get(role, "READ")
    rc, out, _ = gh(["repo", "view", repo, "--json", "viewerPermission"])
    data = _json(out) if rc == 0 else None
    perm = data.get("viewerPermission") if isinstance(data, dict) else None
    if perm is None:
        add(False, f"{prefix}權限 {role}={acct}", "無法查詢", f"確認 {acct} 可存取 {repo}（需 ≥{need}）且 token 有 repo scope")
    else:
        add(PERM_RANK.get(perm, 0) >= PERM_RANK[need], f"{prefix}權限 {role}={acct}", f"{perm}（需要 ≥{need}）",
            f"請 owner 把 {acct} 加為 {repo} 的 collaborator，權限 {need} 以上")
    rc, out, _ = gh(["api", "-i", f"repos/{repo}"])
    scopes = _scopes(out) if rc == 0 else None
    if scopes is None:
        add(True, f"{prefix}token scope {role}={acct}", "無法判定（回應沒有 X-OAuth-Scopes，可能是 fine-grained token）")
    else:
        add(bool(scopes & {"repo", "public_repo"}), f"{prefix}token scope {role}={acct}", ", ".join(sorted(scopes)),
            f"請 {acct} 自己重新登入並加上 repo scope：gh auth refresh -s repo")
    if role == "builder":
        name = repo.split("/")[-1]
        rc, out, _ = gh(["repo", "view", f"{acct}/{name}", "--json", "viewerPermission,isFork,parent"])
        d = _json(out) if rc == 0 else None
        d = d if isinstance(d, dict) else {}
        par = d.get("parent") or {}
        parent = f"{(par.get('owner') or {}).get('login', '')}/{par.get('name', '')}".lower()
        ok = bool(d.get("isFork")) and parent == repo.lower() and PERM_RANK.get(d.get("viewerPermission"), 0) >= PERM_RANK["WRITE"]
        add(ok, f"{prefix}fork {role}={acct}", f"{acct}/{name}" if rc == 0 else "找不到 fork",
            f"請 {acct} 自己執行 gh repo fork {repo} --clone=false（預檢不會替你建立）")


def check_merge_policy(add, f, gh):
    """唯讀：只用 GET。合併只准 merge commit；base 分支（預設 main）須受保護（需 PR、禁 force push）。
    預檢只回報，不修改任何 repo 設定；補法由 owner 自己決定是否採用。"""
    repo, base = f["repo"], f.get("base", "main")
    name = "合併方式：只允許 merge commit"
    rc, out, _ = gh(["api", f"repos/{repo}"])
    d = _json(out) if rc == 0 else None
    if not isinstance(d, dict):
        add(False, name, "無法查詢", f"確認 admin 帳號可讀取 {repo} 的設定")
    else:
        on = [k for k, label in (("allow_squash_merge", "squash"), ("allow_rebase_merge", "rebase")) if d.get(k)]
        ok = bool(d.get("allow_merge_commit")) and not on
        detail = "merge commit 已開、squash 與 rebase 已關" if ok else (
            ("仍允許 " + "、".join(label for label in ("squash", "rebase") if f"allow_{label}_merge" in on)) if on else "merge commit 未開")
        add(ok, name, detail, f"請 owner 到 {repo} 的 Settings → General → Pull Requests：只勾 Allow merge commits，取消 squash 與 rebase（預檢不會修改設定）")
    pname = f"{base} 受保護：需 PR、禁 force push"
    rc, out, _ = gh(["api", f"repos/{repo}/rules/branches/{base}"])
    rules = _json(out) if rc == 0 else None
    types = {r.get("type") for r in rules if isinstance(r, dict)} if isinstance(rules, list) else set()
    if {"pull_request", "non_fast_forward"} <= types:
        add(True, pname, "ruleset：" + ", ".join(sorted(types)))
        return
    rc, out, _ = gh(["api", f"repos/{repo}/branches/{base}/protection"])
    c = _json(out) if rc == 0 else None
    if isinstance(c, dict) and c.get("required_pull_request_reviews") is not None \
            and not (c.get("allow_force_pushes") or {}).get("enabled"):
        add(True, pname, "傳統分支保護")
        return
    missing = sorted({"pull_request", "non_fast_forward"} - types)
    add(False, pname, "缺少規則：" + ", ".join(missing) if types else "沒有 ruleset 或分支保護（缺 " + ", ".join(missing) + "）",
        f"請 owner 在 {repo} 的 Settings → Rules 建立 ruleset，target 為 {base}：Require a pull request、Block force pushes（預檢不會修改設定）")


def parse_active(text):
    """從 `gh auth status` 輸出找出 active 帳號；找不到回傳 None。"""
    acct = None
    for line in (text or "").splitlines():
        m = re.search(r"account (\S+)", line)
        if m:
            acct = m.group(1)
        if "Active account: true" in line:
            return acct
    return None


def active_detail(active, roles_of, where="", extra=""):
    """資訊列內容：本工具不依賴 gh 的 active 帳號，所以手動切換是安全的。"""
    if active is None:
        return "無法判定 active 帳號；本工具每個 gh 呼叫都明確帶帳號，不依賴它"
    use = roles_of.get(active)
    base = (f"{where}目前 active：{active}（同時是角色 {', '.join(use)}；本工具不依賴 active 帳號，切換不影響）" if use
            else f"{where}目前 active：{active}（與本工具無關，可自由切換）")
    return base + "。注意：在同一台機器 gh auth logout 或重新 login 會改變 token 存放區，可能讓某個角色的 token 消失" + extra


def collect(cfg, run=run, which=shutil.which, scan_root=None):
    """回傳 [(ok, 名稱, 細節, 補法)]。run／which／scan_root 可注入，方便測試。"""
    rows = []

    def add(ok, name, detail="", fix=""):
        rows.append((ok, name, detail, fix))

    # 靜態掃描：工具與 skill 內的 gh 呼叫都要帶明確帳號（不依賴 active 帳號，#99）
    root = scan_root or os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
    viol = ghscan.scan_tree(root)
    add(not viol, "gh 呼叫皆帶明確帳號",
        "，".join(f"{os.path.relpath(p, root)}:{n}" for p, n, _ in viol[:3]) + (f" 等 {len(viol)} 處" if len(viol) > 3 else "") if viol else "",
        "改成 GH_TOKEN=$(gh auth token --user <帳號>) gh …；Python 以 run([\"gh\", …], env={\"GH_TOKEN\": 權杖}) 帶入")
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
    # 相對角色（如 builder 對 tester／reviewer）必須是不同帳號；回退到 supervisor 造成的相同也會被偵測
    try:
        accts = roles.resolve_accounts(cfg)
        pairs = f.get("separation")
        pairs = [tuple(p) for p in pairs] if pairs is not None else list(roles.DEFAULT_SEPARATION)
        bad = {(a, b): acct for a, b, acct in roles.check_separation(cfg)}
        for a, b in pairs:
            if a in accts and b in accts:
                name = f"帳號分離：{a}≠{b}"
                if (a, b) in bad:
                    add(False, name, f"兩個角色都用 {bad[(a, b)]}",
                        f"把 {a} 或 {b} 改用不同的 GitHub 帳號（[forge.accounts]；未設定的角色會回退到 supervisor）")
                else:
                    add(True, name, f"{accts[a]} ≠ {accts[b]}")
    except ValueError as e:
        add(False, "forge 帳號角色設定", str(e), "修正 [forge.accounts] 的角色名稱")
    if f.get("type", "github") == "github":
        if which("gh"):
            roles_of = {}
            for r_, a_ in f.get("accounts", {}).items():
                roles_of.setdefault(a_, []).append(r_)
            rc, out, _ = run(["gh", "auth", "status"])
            add(True, "gh active 帳號", active_detail(parse_active(out) if rc == 0 else None, roles_of))
            tokens = {}   # 只留在記憶體，用於帶入環境變數；絕不寫檔、不印出
            for role, acct in f.get("accounts", {}).items():
                rc, tok, _ = run(["gh", "auth", "token", "--user", acct, "--hostname", f.get("host", "github.com")])
                add(rc == 0, f"gh 帳號 {role}={acct}", "", f"gh auth login（登入 {acct}）")
                if rc == 0 and tok:
                    tokens[acct] = tok
            if f.get("repo"):
                adm = f.get("accounts", {}).get("admin")
                who = adm if adm in tokens else next(iter(tokens), None)   # 明確帶帳號，不依賴 active 帳號（#99）
                if who is None:
                    rc, out = 1, ""
                else:
                    rc, out, _ = run(["gh", "repo", "view", f["repo"], "--json", "viewerPermission"], env={"GH_TOKEN": tokens[who]})
                add(rc == 0, f"repo 可存取：{f['repo']}", out if rc == 0 else "", "確認 admin 帳號已登入且對該 repo 有權限")
                if adm in tokens:
                    check_merge_policy(add, f, lambda a: run(["gh", *a], env={"GH_TOKEN": tokens[adm]}))
                for role, acct in f.get("accounts", {}).items():
                    if acct in tokens:
                        check_permissions(add, role, acct, f,
                                          lambda a, acct=acct: run(["gh", *a], env={"GH_TOKEN": tokens[acct]}))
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
        host = f.get("host", "github.com")
        rroles = {}
        for r_, a_ in f.get("accounts", {}).items():
            rroles.setdefault(a_, []).append(r_)
        rc, out, _ = run(["ssh", "-i", key, *SSHQ, m["ssh_target"], "gh auth status"])
        add(True, "遠端 gh active 帳號", active_detail(parse_active(out) if rc == 0 else None, rroles, "遠端", "；遠端與本機各自獨立"))
        remote_ok = []
        for role, acct in f.get("accounts", {}).items():
            rc, _, _ = run(["ssh", "-i", key, *SSHQ, m["ssh_target"],
                            f"gh auth token --user {acct} --hostname {host}"])
            add(rc == 0, f"遠端 gh 帳號 {role}={acct}", "", f"在遠端自己執行 gh auth login（登入 {acct}）；token 不從本機傳")
            if rc == 0:
                remote_ok.append((role, acct))
        if f.get("repo"):
            for role, acct in remote_ok:
                # 遠端 shell 為 cmd：token 只在遠端行程的環境變數內，不經過本機
                def rgh(a, acct=acct):
                    return run(["ssh", "-i", key, *SSHQ, m["ssh_target"],
                                f"for /f %t in ('gh auth token --user {acct} --hostname {host}') do @set GH_TOKEN=%t&& gh {' '.join(a)}"])
                check_permissions(add, role, acct, f, rgh, "遠端 ")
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
