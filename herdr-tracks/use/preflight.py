#!/usr/bin/env python3
import glob, json, os, re, shlex, shutil, subprocess, sys, time, tomllib, uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shared"))
import bounded_run  # noqa: E402
import ghscan  # noqa: E402
import policy  # noqa: E402
import push_branch  # noqa: E402
import remote_suite as remote_test  # noqa: E402
import removed_keys  # noqa: E402
import roles  # noqa: E402
import target  # noqa: E402
import tool_paths  # noqa: E402
import wtlayout  # noqa: E402

SSHQ = ["-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=8"]
PERM_RANK = {"NONE": 0, "READ": 1, "TRIAGE": 2, "WRITE": 3, "MAINTAIN": 4, "ADMIN": 5}
DEFAULT_MIN = {"admin": "MAINTAIN", "lead": "WRITE", "supervisor": "TRIAGE", "builder": "WRITE",
               "tester": "TRIAGE", "reviewer": "TRIAGE", "researcher": "TRIAGE"}


def run(cmd, timeout=15, env=None):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=timeout, env={**os.environ, **env} if env else None)
        return p.returncode, p.stdout.strip(), p.stderr.strip()
    except Exception as e:
        return 99, "", str(e)


NOT_LOGGED_IN = 90


def _q(s):
    return "'" + str(s).replace("'", "''") + "'"


class RemotePaneError(Exception):
    pass


class RemotePane:
    def __init__(self, run, label, host="github.com", sleep=time.sleep, attempts=60, interval=0.5):
        self.run, self.label, self.host = run, label, host
        self.sleep, self.attempts, self.interval = sleep, attempts, interval
        self.pane = None

    def _herdr(self, *args):
        return self.run(["herdr", "--machine", self.label, "pane", *args])

    def open(self):
        rc, out, err = self._herdr("list")
        d = _json(out) if rc == 0 else None
        panes = ((d or {}).get("result") or {}).get("panes") or [] if isinstance(d, dict) else []
        if not panes:
            raise RemotePaneError("無法列出遠端 pane")
        rc, out, err = self._herdr("split", "--pane", panes[0]["pane_id"], "--direction", "down", "--no-focus")
        d = _json(out) if rc == 0 else None
        try:
            self.pane = d["result"]["pane"]["pane_id"]
        except (TypeError, KeyError):
            raise RemotePaneError("無法建立臨時 pane")
        return self

    def close(self):
        if self.pane:
            self._herdr("close", self.pane)
            self.pane = None

    def __enter__(self):
        return self.open()

    def __exit__(self, *exc):
        self.close()
        return False

    def _exec(self, body, n=None):
        n = n or uuid.uuid4().hex[:8]
        line = f"Write-Output ('<<'+'B:{n}>>'); {body}; Write-Output ('<<'+'E:{n}:'+$c+'>>')"
        self._herdr("run", self.pane, line)
        end = re.compile(rf"^<<E:{n}:(\d+)>>\s*$")
        for _ in range(self.attempts):
            rc, out, _ = self._herdr("read", self.pane, "--source", "recent-unwrapped", "--lines", "400")
            lines = out.splitlines() if rc == 0 else []
            for i, ln in enumerate(lines):
                m = end.match(ln.strip())
                if m:
                    start = max([j for j, x in enumerate(lines[:i]) if x.strip() == f"<<B:{n}>>"], default=-1)
                    return int(m.group(1)), "\n".join(lines[start + 1:i]).strip()
            self.sleep(self.interval)
        return None, ""

    def _token(self, acct):
        return f"$t=(gh auth token --user {_q(acct)} --hostname {_q(self.host)} 2>$null)"

    def logged_in(self, acct):
        rc, _ = self._exec(f"{self._token(acct)}; if ($t) {{ $t=$null; $c=0 }} else {{ $c={NOT_LOGGED_IN} }}")
        return rc

    def gh(self, acct, args):
        a = " ".join(_q(x) for x in args)
        rc, out = self._exec(
            f"{self._token(acct)}; if ($t) {{ $env:GH_TOKEN=$t; $o=(gh {a} 2>&1 | Out-String -Width 4096); "
            f"$c=$LASTEXITCODE; Remove-Item Env:GH_TOKEN; $o }} else {{ $c={NOT_LOGGED_IN} }}")
        if rc is None:
            return 99, "", "逾時或輸出無法解析"
        return rc, out, ""

    def status(self):
        rc, out = self._exec("$o=(gh auth status 2>&1 | Out-String -Width 4096); $c=$LASTEXITCODE; $o")
        return (99 if rc is None else rc), out


def _json(text):
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return None


def _scopes(text):
    for line in text.splitlines():
        if line.lower().startswith("x-oauth-scopes:"):
            return {x.strip() for x in line.split(":", 1)[1].split(",") if x.strip()}
    return None


def check_permissions(add, role, acct, f, gh, prefix=""):
    repo = f["repo"]
    need = f.get("min_permission", {}).get(role) or DEFAULT_MIN.get(role, "READ")
    accounts = f.get("accounts", {})
    writer = "tester"
    if accounts.get("final_reviewer"):
        writer = "final_reviewer"
    elif accounts.get("test_writer") and accounts.get("acceptance"):
        writer = "acceptance"
    reason = ""
    if role == writer and not f.get("full_suite_ci_check", "").strip():
        need = max(need, "WRITE", key=PERM_RANK.__getitem__)
        reason = "，此帳號負責寫入 full-suite 提交狀態"
    rc, out, _ = gh(["repo", "view", repo, "--json", "viewerPermission"])
    data = _json(out) if rc == 0 else None
    perm = data.get("viewerPermission") if isinstance(data, dict) else None
    if perm is None:
        add(False, f"{prefix}權限 {role}={acct}", "無法查詢", f"確認 {acct} 可存取 {repo}（需 ≥{need}）且 token 有 repo scope")
    else:
        add(PERM_RANK.get(perm, 0) >= PERM_RANK[need], f"{prefix}權限 {role}={acct}", f"{perm}（需要 ≥{need}）",
            f"請 owner 把 {acct} 加為 {repo} 的 collaborator，權限 {need} 以上{reason}")
    rc, out, _ = gh(["api", "-i", f"repos/{repo}"])
    scopes = _scopes(out) if rc == 0 else None
    if scopes is None:
        add(True, f"{prefix}token scope {role}={acct}", "無法判定（回應沒有 X-OAuth-Scopes，可能是 fine-grained token）")
    else:
        add(bool(scopes & {"repo", "public_repo"}), f"{prefix}token scope {role}={acct}", ", ".join(sorted(scopes)),
            f"請 {acct} 自己重新登入並加上 repo scope：gh auth refresh -s repo")
    if role != "admin" and perm == "ADMIN":
        add(False, f"{prefix}最小權限 {role}={acct}", "ADMIN",
            f"agent 帳號不得為 admin：請 owner 把 {acct} 對 {repo} 的權限降到 {need}（write 以下），且不要放進 ruleset 的 bypass 名單")


def _bypass_list(gh, path):
    rc, out, _ = gh(["api", path, "--paginate", "--slurp"])
    pages = _json(out) if rc == 0 else None
    if not isinstance(pages, list):
        return None
    if all(isinstance(page, list) for page in pages):
        return [item for page in pages for item in page]
    return pages


def _bypass_users(gh, org, kind, actor_id, teams):
    if kind == "OrganizationAdmin":
        rc, out, _ = gh(["api", f"user/memberships/orgs/{org}"])
        membership = _json(out) if rc == 0 else None
        if not isinstance(membership, dict) or membership.get("state") != "active":
            return None
        return _bypass_list(gh, f"orgs/{org}/members?role=admin")
    if type(actor_id) is not int or actor_id <= 0:
        return None
    if kind == "User":
        rc, out, _ = gh(["api", f"user/{actor_id}"])
        return [_json(out)] if rc == 0 else None
    if kind == "Team":
        for team in teams:
            if isinstance(team, dict) and team.get("id") == actor_id and team.get("slug"):
                return _bypass_list(gh, f"orgs/{org}/teams/{team['slug']}/members")
    return None


def check_ruleset_bypass(add, f, gh):
    repo = f["repo"]
    org = repo.split("/")[0]
    name = "ruleset bypass 名單"
    agents = {acct.casefold() for role, acct in f.get("accounts", {}).items() if role != "admin" and acct}
    path = f"repos/{repo}/rulesets"
    rulesets = _bypass_list(gh, path)
    unknown = set()
    hits = set()
    teams = None
    kinds = set()
    for rule in rulesets or []:
        rid = rule.get("id") if isinstance(rule, dict) else None
        if type(rid) is not int or rid <= 0:
            unknown.add("ruleset ID")
            continue
        rc, out, _ = gh(["api", f"{path}/{rid}"])
        detail = _json(out) if rc == 0 else None
        actors = detail.get("bypass_actors") if isinstance(detail, dict) else None
        if not isinstance(actors, list):
            unknown.add(f"ruleset {rid}")
            continue
        for actor in actors:
            if not isinstance(actor, dict):
                unknown.add("actor")
                continue
            kind = str(actor.get("actor_type") or "actor")
            kinds.add(kind)
            if kind == "Team" and teams is None:
                teams = _bypass_list(gh, f"orgs/{org}/teams") or []
            users = _bypass_users(gh, org, kind, actor.get("actor_id"), teams)
            if users is None:
                unknown.add(kind)
                continue
            for user in users:
                login = user.get("login") if isinstance(user, dict) else None
                if not isinstance(login, str) or not login:
                    unknown.add(kind)
                elif login.casefold() in agents:
                    hits.add(login.casefold())
    if hits:
        add(False, name, "例外包含 agent：" + ", ".join(sorted(hits)),
            f"請 owner 在 {repo} 的 Settings → Rules 移除相關例外")
    elif rulesets is None or unknown:
        add(False, name, "未確認：" + (", ".join(sorted(unknown)) or "rulesets"),
            f"請用 admin 帳號在 {repo} 的 Settings → Rules 逐一查看 Bypass list")
    elif kinds:
        add(True, name, "已確認不含 agent：" + ", ".join(sorted(kinds)))
    else:
        add(True, name, "沒有 bypass actor" if rulesets else "沒有 ruleset")


def check_merge_policy(add, f, gh):
    repo, base = f["repo"], f.get("base")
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
    if not base:
        add(False, "整合分支受保護與 merge queue", "無法判定整合分支（設定檔沒有 default_branch，也查不到 repo 預設分支）",
            "在設定檔 [workspace] 設定 default_branch（整合分支，例如 agent），或讓 admin 帳號可讀 repo 的預設分支")
        return
    pname = f"{base} 受保護：需 PR、禁 force push"
    rc, out, _ = gh(["api", f"repos/{repo}/rules/branches/{base}"])
    rules = _json(out) if rc == 0 else None
    types = {r.get("type") for r in rules if isinstance(r, dict)} if isinstance(rules, list) else set()
    check_merge_queue(add, repo, base, rules if isinstance(rules, list) else [])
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


def check_merge_queue(add, repo, base, rules):
    name = f"{base} 走 merge queue（merge commit）"
    rules = [r for r in rules if isinstance(r, dict)]
    params = lambda t: [r.get("parameters") or {} for r in rules if r.get("type") == t]   # noqa: E731
    bad = []
    mq = params("merge_queue")
    if not mq:
        bad.append("缺少 merge_queue 規則")
    elif any(str(p.get("merge_method", "")).upper() != "MERGE" for p in mq):
        bad.append("merge_queue 的合併方式不是 MERGE：" + ", ".join(sorted({str(p.get("merge_method")) for p in mq})))
    methods = {m for p in params("pull_request") for m in (p.get("allowed_merge_methods") or [])}
    if methods - {"merge"}:
        bad.append("pull_request 規則仍允許 " + ", ".join(sorted(methods - {"merge"})))
    add(not bad, name, "；".join(bad) if bad else "merge_queue 以 MERGE 合併" + ("，pull_request 只允許 merge" if methods else ""),
        f"請 owner 在 {repo} 的 Settings → Rules，target 為 {base} 的 ruleset：Require merge queue（Merge method 選 Merge commit），"
        "Require a pull request 的 Allowed merge methods 只留 Merge（預檢不會修改設定）")


def check_delete_branch(add, f, gh):
    repo = f["repo"]
    name = "merge 後自動刪除分支"
    rc, out, _ = gh(["api", f"repos/{repo}"])
    d = _json(out) if rc == 0 else None
    flag = d.get("delete_branch_on_merge") if isinstance(d, dict) else None
    if flag is None:
        add(True, name, "無法判定（讀不到設定或權限不足）；請 owner 確認 Settings → General → Pull Requests")
    elif flag:
        add(True, name, "已開啟")
    else:
        add(False, name, "未開啟",
            f"請 owner 到 {repo} 的 Settings → General → Pull Requests 勾選 Automatically delete head branches"
            f"（或 gh api -X PATCH repos/{repo} -f delete_branch_on_merge=true；預檢不會修改設定）")


def parse_active(text):
    acct = None
    for line in (text or "").splitlines():
        m = re.search(r"account (\S+)", line)
        if m:
            acct = m.group(1)
        if "Active account: true" in line:
            return acct
    return None


def active_detail(active, roles_of, where="", extra=""):
    if active is None:
        return "無法判定 active 帳號；本工具每個 gh 呼叫都明確帶帳號，不依賴它"
    use = roles_of.get(active)
    base = (f"{where}目前 active：{active}（同時是角色 {', '.join(use)}；本工具不依賴 active 帳號，切換不影響）" if use
            else f"{where}目前 active：{active}（與本工具無關，可自由切換）")
    return base + "。注意：在同一台機器 gh auth logout 或重新 login 會改變 token 存放區，可能讓某個角色的 token 消失" + extra


def _git(src, *args):
    p = bounded_run.run(["git", "--no-optional-locks", "-C", src, *args], capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    return p.returncode, p.stdout.strip()


def _worktrees(porcelain):
    out, cur = [], None
    for line in porcelain.splitlines() + [""]:
        if line.startswith("worktree "):
            cur = [line[9:], None]
        elif line.startswith("branch ") and cur:
            cur[1] = line[7:].removeprefix("refs/heads/")
        elif not line and cur:
            out.append(tuple(cur))
            cur = None
    return out


def resolve_default_branch(cfg, run):
    ws = cfg.get("workspace") or {}
    if ws.get("default_branch"):
        return ws["default_branch"]
    f = cfg.get("forge") or {}
    repo, adm = f.get("repo"), (f.get("accounts") or {}).get("admin")
    if not repo or not adm:
        return None
    rc, tok, _ = run(["gh", "auth", "token", "--user", adm, "--hostname", f.get("host", "github.com")])
    if rc != 0 or not tok:
        return None
    rc, out, _ = run(["gh", "repo", "view", repo, "--json", "defaultBranchRef", "--jq", ".defaultBranchRef.name"], env={"GH_TOKEN": tok})
    out = (out or "").strip()
    return out if rc == 0 and out else None


def _legacy_cache_hint(src, st):
    if ".cache/agents" in st or os.path.isdir(os.path.join(src, ".cache", "agents")):
        return ("；偵測到舊的 .cache/agents（driver 暫存）：請搬到 <ws>/.box 並改用 "
                "herdr_drive.default_box，工具不會自動刪除舊資料夾")
    return ""


def check_origin(add, src, cfg):
    if not os.path.exists(os.path.join(src, ".git")):
        return
    f = cfg.get("forge") or {}
    want = f"https://{f.get('host') or 'github.com'}/{f.get('repo') or '<owner>/<repo>'}.git"
    rc, url = _git(src, "remote", "get-url", "--push", "origin")
    try:
        if rc != 0:
            raise push_branch.Refused("src 沒有 origin remote")
        push_branch.check_url(url, cfg)
        add(True, "src 的 origin 可供 push_branch 推送", "")
    except push_branch.Refused as e:
        add(False, "src 的 origin 可供 push_branch 推送", str(e),
            f"git -C {src} remote set-url origin {want}（push_branch 只以 https 與 builder 帳號的 token 推送，不用 SSH）")


def check_layout(add, ws, base="main"):
    src = target.path(ws)
    ok_git = os.path.exists(os.path.join(src, ".git"))
    shown = base or "預設分支"
    add(ok_git, "佈局：src 是 git 工作樹", src if ok_git else f"找不到 {src}",
        f"建立 {ws}/src（git clone 到該處，只放 {shown}），或在設定檔 [workspace] ws_dir 指向正確的 <name>_ws")
    if not ok_git:
        return
    rc, br = _git(src, "rev-parse", "--abbrev-ref", "HEAD")
    rc2, st = _git(src, "status", "--porcelain")
    if base is None:
        add(rc == 0 and rc2 == 0 and not st, "佈局：src 在預設分支且沒有未提交變更",
            "無法判定預設分支（設定 [workspace] default_branch，或讓 admin 帳號可讀 repo）；" + (f"目前分支 {br}" if rc == 0 else "讀不到分支")
            + ("，有未提交變更" if st else "") + (_legacy_cache_hint(src, st) if st else ""),
            f"src 只放最新預設分支，不在 src 修改或 commit：把變更移到 worktree/<issue>/<slug>；"
            "並在 [workspace] 設定 default_branch 讓預檢可比對")
    else:
        add(rc == 0 and rc2 == 0 and br == base and not st, f"佈局：src 在 {base} 且沒有未提交變更",
            "" if br == base and not st else f"目前分支 {br}" + ("，有未提交變更" if st else "") + (_legacy_cache_hint(src, st) if st else ""),
            f"src 只放最新 {base}，不在 src 修改或 commit：把變更移到 worktree/<issue>/<slug>，src 回到 {base}"
            + (_legacy_cache_hint(src, st) if st else ""))
    rc, out = _git(src, "worktree", "list", "--porcelain")
    real_ws = os.path.realpath(ws)
    root = os.path.join(real_ws, wtlayout.NEW_DIR) + os.sep
    legacy_root = os.path.join(real_ws, wtlayout.LEGACY_DIR) + os.sep
    outside, mismatch, legacy = [], [], []
    for path, branch in _worktrees(out) if rc == 0 else []:
        rp = os.path.realpath(path)
        if rp == os.path.realpath(src):
            continue
        if (rp + os.sep).startswith(legacy_root):
            legacy.append(os.path.basename(rp))
        elif not wtlayout.is_conforming(real_ws, rp):
            outside.append(path)
        else:
            parsed = wtlayout.parse_branch(branch) if branch else None
            folder = os.path.basename(os.path.dirname(rp))
            if parsed and folder.isdigit() and folder != parsed[0]:
                mismatch.append(f"{folder}/{os.path.basename(rp)}≠#{parsed[0]}（{branch}）")
    add(not outside, "佈局：worktree 都在 worktree/<issue>/<slug> 底下", "，".join(outside[:3]),
        f"只在 {ws}/worktree/<issue>/<slug>（恰好兩層）建立 worktree；用 worktree-add.sh 建立，或移除外面的 worktree（git worktree remove）")
    add(not mismatch, "佈局：worktree 第一層與分支的 issue 編號一致", "，".join(mismatch[:3]),
        "第一層是分支描述裡的 issue 編號（fix/1073-review → worktree/1073/review）；用 worktree-add.sh 重建")
    if legacy:
        add(True, "佈局：仍有舊結構 .worktree/<分支> 的 worktree（過渡期）", "，".join(legacy[:3]),
            "合併後以 worktree-prune.sh 清理；新建一律使用 worktree/<issue>/<slug>")


def check_agent_settings(add, cfg):
    try:
        sets = roles.load_agent_settings(cfg)
    except ValueError as e:
        add(False, "agent model／effort 設定", str(e), "修正 [agents.<角色>] 的角色名稱與值（見 references/config.md）")
        return
    given = {r: st for r, st in sets.items() if st["model"] or st["effort"]}
    if not given:
        add(True, "agent model／effort", "全部使用各 agent 的預設值")
        return
    for role, st in given.items():
        try:
            out = roles.settings_for({**cfg, "agents": {role: st}})[role]
        except ValueError as e:
            add(False, f"agent 設定：{role}", str(e), "移除該設定，或改用支援的 agent（見 references/agents.md）")
            continue
        add(True, f"agent 設定：{role}",
            f"{out['kind']} model={st['model'] or '預設'} effort={st['effort'] or '預設'}")


def _override(add, cfg, ws):
    try:
        return roles.same_vendor_override(cfg, ws), True
    except ValueError as e:
        add(False, "同廠牌覆寫（allow_same_vendor）", str(e),
            f"移除 [roles] allow_same_vendor，或請使用者在終端機執行 {roles.INIT_COMMAND} 確認並寫下原因")
        return None, False


def _warn(reason):
    return f"⚠ 使用者經 init 明確允許同廠牌（原因：{reason}）"


def check_roles(add, cfg, ws=None):
    try:
        kinds = roles.load_roles(cfg)
    except ValueError as e:
        add(False, "角色分配", str(e), "修正 [roles] 的角色名稱與 agent（claude、codex、agy；見 references/config.md）")
        return
    add(True, "角色分配", "、".join(f"{r}={k}" for r, k in kinds.items()))


def check_chain(add, cfg, ws=None):
    fix = "修正 [roles] 的 test_writers、acceptance、code_review、final_review（見 references/config.md）"
    try:
        kinds, chain = roles.assignments(cfg, ws)
        builder = kinds["coding"]
        for warning in roles.review_warning(builder, chain["code_review"]):
            add(True, "第一關審查", "⚠ " + warning)
        bad = {v[0]: v[2] for v in roles.check_chain_vendor(cfg, ws)}
    except ValueError as e:
        add(False, "鏈路角色", str(e), fix)
        return
    reason, ok = _override(add, cfg, ws)
    if not ok:
        return
    if reason is not None:
        add(True, "同廠牌覆寫（allow_same_vendor）", _warn(reason) + "；廠牌分離是預設，只限使用者明確指定")
    name = "廠牌分離：final_review≠coding"
    if "final_review" in bad and reason is not None:
        add(True, name, f"final_review 與 coding 都是 {builder}；{_warn(reason)}")
    elif "final_review" in bad:
        add(False, name, f"final_review 與 coding 都是 {builder}（{bad['final_review']}），最後把關與 builder 的盲點會重疊",
            f"在 [roles] 把 final_review 改成與 coding 不同廠牌的 agent（例：coding = \"codex\" 時 final_review = \"claude\"）")
    else:
        add(True, name, f"{chain['final_review']} ≠ {builder}")
    name = "廠牌分離：test_writers≠coding"
    writers = ", ".join(chain["test_writers"])
    if "test_writers" in bad and reason is not None:
        add(True, name, f"test_writers（{writers}）全都與 coding（{builder}）同廠牌；{_warn(reason)}")
    elif "test_writers" in bad:
        add(False, name, f"test_writers（{writers}）全都與 coding（{builder}，{bad['test_writers']}）同廠牌",
            f"在 [roles] test_writers 加入至少一位與 coding 不同廠牌的 agent（例：[\"codex\", \"claude\"]）")
    else:
        add(True, name, f"{writers}；至少一位 ≠ {builder}")


def check_trust(add, ws, kinds, home, auto_worktrees=None, init_ws=None, label=None):
    import trust
    is_wt_root = ws.replace("\\", "/").rstrip("/").endswith("/" + wtlayout.NEW_DIR)
    label = label or ("資料夾信任（worktree）" if is_wt_root else "資料夾信任")
    for k in sorted(kinds):
        if k not in trust.KINDS:
            continue
        if is_wt_root and k in trust.REPO_SCOPED:
            add(True, f"{label}：{k}", f"{ws}：由 src 的信任涵蓋（以 git repo 為單位），不逐一寫入 worktree")
            continue
        st = trust.state(k, home, ws, strict=True)
        if st == "unknown":
            add(True, f"{label}：{k}", "無法判定（設定檔無法解析）")
            continue
        if is_wt_root and st != "trusted":
            if auto_worktrees:
                add(True, f"{label}：{k}", "auto_worktrees 已開啟：每個 worktree 建立時自動信任")
            else:
                add(False, f"{label}：{k}", f"{ws} 底下的新 worktree 不會自動信任（信任不涵蓋子資料夾，agent 第一次啟動會卡住）",
                    "在設定檔加 [trust] auto_worktrees = true（建立 worktree 時自動寫入該路徑的信任記錄），或每個 worktree 手動執行 trust.py --apply")
            continue
        role_args = f"--role init --ws {init_ws} " if init_ws else ""
        add(st == "trusted", f"{label}：{k}", ws if st == "trusted" else f"{ws} 尚未信任（第一次啟動會卡在信任提示）",
            f"python3 -I {tool_paths.tool('shared/trust.py')} {role_args}--path {ws} --kinds {k}（owner 在 init 執行；先看 dry-run，確認後加 --apply 寫入，寫前備份）"
            if init_ws else
            f"python3 -I {tool_paths.tool('shared/trust.py')} --path {ws} --kinds {k}（先看 dry-run；確認後加 --apply 寫入，寫前備份）")


def check_trust_scope(add, ws, kinds, home):
    import init_contract
    import trust
    want = trust.ws_targets(ws)
    entry = init_contract.load_marker(ws)["items"].get("trust") or {}
    got = entry.get("paths")
    add(got == want, "信任範圍：init.json 紀錄",
        "、".join(want) if got == want else f"init.json 的 trust 項目記錄 {got or '（沒有）'}，應為 {want}",
        f"在終端機重跑 init（python3 -I {tool_paths.init_tool('init.py')} --ws {ws}），由 init 寫入信任並記錄位置")
    for k in sorted(kinds):
        if k not in trust.KINDS:
            continue
        try:
            extra = trust.stray(k, home, ws)
        except (ValueError, OSError):
            add(True, f"信任範圍：{k}", "無法判定（設定檔無法解析）")
            continue
        add(not extra, f"信任範圍：{k}", "只有工作區根與 src" if not extra else f"多餘的信任紀錄：{'、'.join(extra)}",
            f"python3 -I {tool_paths.tool('shared/trust.py')} --role lead --ws {ws} --path <多餘的路徑> --kinds {k} --remove --apply"
            "（worktree 與舊 .worktree 路徑；其他路徑請手動從該 CLI 的設定檔刪除）")


def check_language(add, cfg):
    try:
        lang = roles.load_language(cfg)
        eff = roles.effective_language(cfg, (cfg.get("forge") or {}).get("repo"))
    except ValueError as e:
        add(False, "產出語言", str(e), "修正 [language] 的 default／external（例：zh-TW、en）與 internal_owners（字串清單）")
        return
    add(True, "產出語言", f"{eff}（default={lang['default']}，external={lang['external']}）")


GLOBAL_SKILL_ROW = "全域 skill 不得與 repo 內 skill 同名"


def check_global_skills(add, home, env=None):
    import skill_links
    bad = skill_links.global_conflicts(home, env)
    if not bad:
        add(True, GLOBAL_SKILL_ROW, f"{skill_links.personal_skills_dir('~', env)} 沒有同名 skill")
        return
    shown = ["~" + p[len(home):] if home and p.startswith(home + os.sep) else _home_masked(p) for p in bad]
    add(False, GLOBAL_SKILL_ROW, f"全域有同名 skill：{', '.join(shown)}（全域優先，會蓋過 repo 內 .claude/skills 的版本）",
        "由使用者自行移除（確認裡面沒有自己加的檔）：" + "；".join(f"rm -r {skill_links.quote_path(p)}" for p in shown))


REQUIRED_HOOKS = ("gh_explicit_account.py",)
DEFAULT_SETTINGS = ("~/.claude/settings.json", "~/.claude/settings.local.json")


def check_templates(add, src):
    gh = os.path.join(src, ".github")
    forms = glob.glob(os.path.join(gh, "ISSUE_TEMPLATE", "*.yml")) + glob.glob(os.path.join(gh, "ISSUE_TEMPLATE", "*.yaml"))
    forms = [f for f in forms if os.path.basename(f) not in ("config.yml", "config.yaml")]
    cfgf = os.path.join(gh, "ISSUE_TEMPLATE", "config.yml")
    missing = []
    if not forms:
        missing.append("issue forms")
    if not os.path.isfile(cfgf):
        missing.append("ISSUE_TEMPLATE/config.yml")
    if not os.path.isfile(os.path.join(gh, "pull_request_template.md")):
        missing.append("pull_request_template.md")
    notes = []
    try:
        with open(cfgf, encoding="utf-8") as f:
            if re.search(r"^\s*blank_issues_enabled\s*:\s*true\b", f.read(), re.M):
                notes.append("config.yml 的 blank_issues_enabled 為 true，空白 issue 會繞過表單")
    except OSError:
        pass
    if missing:
        detail = ("缺少：" + "、".join(missing) + f"（提示，不阻擋）；可執行 python3 -I {tool_paths.init_tool('init_templates.py')} "
                  "--target <ws>/src 預覽，同意後加 --apply，會在另一個 worktree 與分支寫入，不動預設分支")
    else:
        detail = f"齊全（issue forms {len(forms)} 個、config.yml、pull_request_template.md）"
    add(True, "目標 repo 的 issue／PR 模板", "；".join([detail] + notes))


PROJECT_SETTINGS = os.path.join(".claude", "settings.json")


def _read_text(files):
    text = ""
    for f in files:
        try:
            with open(f, encoding="utf-8") as fh:
                text += fh.read()
        except OSError:
            continue
    return text


def _bash_pretool_commands(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except OSError:
        raise ValueError(f"<ws>/{PROJECT_SETTINGS} 不存在")
    except json.JSONDecodeError as e:
        raise ValueError(f"<ws>/{PROJECT_SETTINGS} 不是合法 JSON：{e.msg}")
    out = []
    for entry in ((data.get("hooks") or {}).get("PreToolUse") or []) if isinstance(data, dict) else []:
        if not isinstance(entry, dict) or entry.get("matcher", "") not in ("Bash", "", "*"):
            continue
        out += [h.get("command", "") for h in entry.get("hooks") or [] if isinstance(h, dict)]
    return out


def check_ws_hook(hook, commands):
    named = [c for c in commands if isinstance(c, str) and hook in c]
    if not named:
        return False, f"<ws>/{PROJECT_SETTINGS} 的 PreToolUse（matcher Bash）沒有註冊"
    why = "找不到 hook 檔的路徑"
    for c in named:
        if "CLAUDE_PROJECT_DIR" in c:
            why = "指令用了 $CLAUDE_PROJECT_DIR；#620 起 hook 在 <ws>，要用絕對路徑"
            continue
        try:
            tokens = shlex.split(c)
        except ValueError:
            why = f"指令無法解析：{c}"
            continue
        for t in tokens:
            if os.path.basename(t) != hook:
                continue
            if not os.path.isabs(t):
                why = f"不是絕對路徑：{t}"
            elif not os.path.isfile(t):
                why = f"hook 檔不存在：{t}"
            else:
                return True, t
    return False, why


def check_policy(add, cfg, settings_files=None, ws=None, global_files=None):
    pf = (cfg.get("policy") or {}).get("file")
    try:
        pol = policy.load(policy.config_file(cfg))
        add(True, "操作邊界政策", f"{'自訂' if pf else '預設'}政策；{policy.summary(pol)}")
    except (ValueError, OSError) as e:
        add(False, "操作邊界政策", str(e), "修正 [policy] file 指定的政策檔（格式見 references/boundaries.md），或移除該設定改用預設政策")
    ws_settings = os.path.join(ws, PROJECT_SETTINGS) if ws else None
    fix = (f"重跑 init（項目 ws-harness），由 init 把 hook 以絕對路徑（<ws>/.herdr-tracks/app/hooks/<hook>）寫進 <ws>/{PROJECT_SETTINGS} "
           "的 PreToolUse（matcher Bash；見 references/hooks.md；預檢不會替你安裝；目標 repo 不放 hook，#620）")
    if settings_files is None and not (ws and os.path.isdir(ws)):
        detail = f"workspace.ws_dir 不存在：{ws}" if ws else "沒有設定 workspace.ws_dir"
        for hook in REQUIRED_HOOKS:
            add(False, f"必要 hook：{hook}", f"{detail}，無法確認 hook 生效；不改讀全域設定",
                "先完成 tdd-workflow-init（設定 workspace.ws_dir，並跑項目 ws-harness 把 hook 寫進 "
                f"<ws>/{PROJECT_SETTINGS}；見 references/hooks.md，#652）")
        return
    files = settings_files if settings_files is not None else [ws_settings]
    text = _read_text(files)
    for hook in REQUIRED_HOOKS:
        add(hook in text, f"必要 hook：{hook}", "" if hook in text else "設定檔內找不到", fix)
        if not ws:
            continue
        try:
            ok, detail = check_ws_hook(hook, _bash_pretool_commands(ws_settings))
        except ValueError as e:
            ok, detail = False, str(e)
        add(ok, f"必要 hook 路徑：{hook}", detail, "" if ok else fix)
        glob_files = global_files if global_files is not None else [os.path.expanduser(x) for x in DEFAULT_SETTINGS]
        if ok and hook in _read_text(glob_files):
            add(True, f"必要 hook：{hook} 全域重複註冊（警告）", "全域設定與 <ws> 設定都註冊了，同一個指令會執行兩次",
                f"從全域設定移除 {hook}，只保留 <ws>/{PROJECT_SETTINGS}")


def _home_masked(path):
    home = os.path.expanduser("~")
    return path.replace(home, "<home>", 1) if home and path.startswith(home) else path


def check_ssh_key(add, key_cfg, key_exists, login_ok):
    if not key_cfg:
        return
    shown = _home_masked(os.path.expanduser(key_cfg))
    if key_exists:
        add(True, "SSH 私鑰存在", shown)
    elif login_ok:
        add(True, "SSH 私鑰檔不存在（警告）", f"{shown}；免密碼登入仍成功，走的是 ssh config 的其他金鑰",
            "更新設定檔的 ssh_key，或移除該設定")
    else:
        add(False, "SSH 私鑰存在", shown, f"ssh-keygen -t ed25519 -f {shown}")


def check_remote_test(add, cfg, run, which):
    if "remote_test" not in cfg or cfg["remote_test"] is None:
        return
    if not which("ssh"):
        add(False, "遠端測試機 SSH 用戶端", "找不到 ssh", "安裝 OpenSSH 用戶端")
        return
    rcfg, errors = remote_test.parse_config(cfg, run=run)
    if errors:
        for key, msg in errors:
            add(False, f"遠端測試機設定：{key}", msg, f"在設定檔 [remote_test] 補齊或修正 {key}")
        return
    add(True, "遠端測試機設定",
        f"（min_parallel={rcfg['min_parallel']}、max_parallel={rcfg['max_parallel']}、"
        f"tmpfs_mb={rcfg['tmpfs_mb']}、memory_mb={rcfg['memory_mb']}）")
    rc, out, err = run([*remote_test.ssh_base(rcfg, connect_timeout=8), remote_test.tool_check_command(rcfg)])
    out = remote_test.tool_output(rcfg, out)
    mask = remote_test.output_mask(rcfg)
    if rc != 0:
        add(False, "遠端測試機連線與工具檢查", mask(err or out or f"退出碼 {rc}"), "確認 SSH 免密碼登入與遠端網路連線")
        return
    missing = [mask(line.strip()) for line in (out or "").splitlines() if line.strip()]
    if missing:
        add(False, "遠端測試機必要工具", f"缺少：{', '.join(missing)}", f"在遠端測試機安裝：{', '.join(missing)}")
    else:
        add(True, "遠端測試機必要工具", ", ".join(remote_test.REQUIRED_TOOLS))


def collect(cfg, run=run, which=shutil.which, scan_root=None, sleep=time.sleep, settings_files=None):
    rows = []

    def add(ok, name, detail="", fix=""):
        rows.append((ok, name, detail, fix))

    root = scan_root or os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
    viol = ghscan.scan_tree(root) if scan_root else ghscan.scan_default()
    add(not viol, "gh 呼叫皆帶明確帳號",
        "，".join(f"{os.path.relpath(p, root)}:{n}" for p, n, _ in viol[:3]) + (f" 等 {len(viol)} 處" if len(viol) > 3 else "") if viol else "",
        "改成 GH_TOKEN=$(gh auth token --user <帳號>) gh …；Python 以 run([\"gh\", …], env={\"GH_TOKEN\": 權杖}) 帶入")
    wsc = cfg.get("workspace") or {}
    for key, message in removed_keys.removed_workspace_keys(wsc):
        add(True, f"已移除的設定鍵：[workspace] {key}（警告）", message)
    if wsc.get("ws_dir"):
        check_layout(add, os.path.expanduser(wsc["ws_dir"]), resolve_default_branch(cfg, run))
        check_templates(add, os.path.join(os.path.expanduser(wsc["ws_dir"]), "src"))
        check_origin(add, target.path(os.path.expanduser(wsc["ws_dir"])), cfg)
    if which("herdr"):
        rc, out, _ = run(["herdr", "--version"])
        add(True, "herdr 已安裝", out)
        rc, out, err = run(["herdr", "agent", "list"])
        add(rc == 0, "herdr server 可連線", "" if rc == 0 else err[:80], "啟動 herdr 並確認在 herdr pane 內（HERDR_ENV=1）")
    else:
        add(False, "herdr 已安裝", "", "安裝 herdr")
    role_ws = os.path.expanduser(wsc["ws_dir"]) if wsc.get("ws_dir") else None
    check_roles(add, cfg, role_ws)
    check_chain(add, cfg, role_ws)
    check_agent_settings(add, cfg)
    check_language(add, cfg)
    check_policy(add, cfg, settings_files, ws=os.path.expanduser(wsc["ws_dir"]) if wsc.get("ws_dir") else None)
    check_global_skills(add, os.path.expanduser("~"))
    try:
        given = cfg.get("roles") or {}
        writers = given.get("test_writers")
        need = ({roles.canonical_agent(r, a) for r, a in given.items() if r not in ("test_writers", "allow_same_vendor")}
                | {roles.canonical_agent("test_writers", a) for a in (writers if isinstance(writers, list) else [])}
                | {"claude"})
    except ValueError:
        need = {"claude"}
    for k in sorted(need):
        add(bool(which(k)), f"agent CLI：{k}", which(k) or "", f"安裝 {k}")
    if wsc.get("ws_dir"):
        wsd = os.path.expanduser(wsc["ws_dir"])
        check_trust(add, wsd, need, os.path.expanduser("~"), init_ws=wsd)
        check_trust(add, target.path(wsd), need, os.path.expanduser("~"), init_ws=wsd, label="資料夾信任（src，lead 的工作目錄）")
        check_trust(add, os.path.join(wsd, wtlayout.NEW_DIR), need, os.path.expanduser("~"),
                    auto_worktrees=bool((cfg.get("trust") or {}).get("auto_worktrees", False)))
        check_trust_scope(add, wsd, need, os.path.expanduser("~"))
    f = cfg.get("forge", {})
    try:
        accts = roles.resolve_accounts(cfg)
        pairs = roles.separation_pairs(cfg)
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
        add(False, "forge 帳號角色設定", str(e), "修正 [forge.accounts] 的角色名稱或 [forge] separation")
    if f.get("type", "github") == "github":
        if which("gh"):
            roles_of = {}
            for r_, a_ in f.get("accounts", {}).items():
                roles_of.setdefault(a_, []).append(r_)
            rc, out, _ = run(["gh", "auth", "status"])
            add(True, "gh active 帳號", active_detail(parse_active(out) if rc == 0 else None, roles_of))
            tokens = {}
            for role, acct in f.get("accounts", {}).items():
                rc, tok, _ = run(["gh", "auth", "token", "--user", acct, "--hostname", f.get("host", "github.com")])
                add(rc == 0, f"gh 帳號 {role}={acct}", "", f"gh auth login（登入 {acct}）")
                if rc == 0 and tok:
                    tokens[acct] = tok
            if f.get("repo"):
                adm = f.get("accounts", {}).get("admin")
                who = adm if adm in tokens else next(iter(tokens), None)
                if who is None:
                    rc, out = 1, ""
                else:
                    rc, out, _ = run(["gh", "repo", "view", f["repo"], "--json", "viewerPermission"], env={"GH_TOKEN": tokens[who]})
                add(rc == 0, f"repo 可存取：{f['repo']}", out if rc == 0 else "", "確認 admin 帳號已登入且對該 repo 有權限")
                if adm in tokens:
                    base = f.get("base") or resolve_default_branch(cfg, run)
                    check_merge_policy(add, {**f, "base": base}, lambda a: run(["gh", *a], env={"GH_TOKEN": tokens[adm]}))
                    check_delete_branch(add, f, lambda a: run(["gh", *a], env={"GH_TOKEN": tokens[adm]}))
                    check_ruleset_bypass(add, f, lambda a: run(["gh", *a], env={"GH_TOKEN": tokens[adm]}))
                elif not adm:
                    add(False, "ruleset bypass 名單", "未確認：未設定 admin 帳號",
                        f"設定 [forge.accounts] 的 admin，或在 {f['repo']} 的 Settings → Rules 逐一查看 Bypass list")
                for role, acct in f.get("accounts", {}).items():
                    if acct in tokens:
                        check_permissions(add, role, acct, f,
                                          lambda a, acct=acct: run(["gh", *a], env={"GH_TOKEN": tokens[acct]}))
        else:
            add(False, "gh 已安裝", "", "安裝 gh")
    else:
        add(False, "forge：gitlab", "尚未實作", "第二階段")
    m = cfg.get("machine")
    if m:
        rc, out, _ = run(["herdr", "machine", "list", "--json"])
        got = [x for x in (json.loads(out) if rc == 0 and out else []) if x.get("label") == m["label"]]
        add(bool(got and got[0].get("enabled")), f"herdr machine：{m['label']}", "", f"herdr machine add {m['ssh_target']} --label {m['label']}")
        key_cfg = m.get("ssh_key", "")
        key = os.path.expanduser(key_cfg) if key_cfg else ""
        sshi = ["-i", key] if key and os.path.exists(key) else []
        rc, out, err = run(["ssh", *sshi, *SSHQ, m["ssh_target"], "echo ok"])
        check_ssh_key(add, key_cfg, bool(sshi), rc == 0)
        add(rc == 0, "SSH 免密碼登入", "" if rc == 0 else "被拒絕", "把公鑰加進遠端（管理員帳號寫 C:\\ProgramData\\ssh\\administrators_authorized_keys）")
        rc, out, _ = run(["herdr", "--machine", m["label"], "agent", "list"])
        fwd_ok = rc == 0
        add(rc == 0, "遠端 herdr 轉發", "", "遠端需先啟動 herdr；必要時 herdr machine reconnect")
        for k in sorted(need | {"git", "gh"}):
            rc, out, _ = run(["ssh", *sshi, *SSHQ, m["ssh_target"], f"where {k}"])
            add(rc == 0, f"遠端 CLI：{k}", out.splitlines()[0] if rc == 0 and out else "", f"在遠端安裝 {k}")
        host = f.get("host", "github.com")
        rroles = {}
        for r_, a_ in f.get("accounts", {}).items():
            rroles.setdefault(a_, []).append(r_)
        if fwd_ok:
            try:
                with RemotePane(run, m["label"], host, sleep=sleep) as rp:
                    rc, out = rp.status()
                    add(True, "遠端 gh active 帳號", active_detail(parse_active(out) if rc == 0 else None, rroles, "遠端", "；遠端與本機各自獨立"))
                    remote_ok = []
                    for role, acct in f.get("accounts", {}).items():
                        rc = rp.logged_in(acct)
                        add(rc == 0, f"遠端 gh 帳號 {role}={acct}", "逾時或輸出無法解析" if rc is None else "",
                            f"在遠端的互動終端機自己執行 gh auth login（登入 {acct}）；token 不從本機傳")
                        if rc == 0:
                            remote_ok.append((role, acct))
                    if f.get("repo"):
                        for role, acct in remote_ok:
                            check_permissions(add, role, acct, f, lambda a, acct=acct: rp.gh(acct, a), "遠端 ")
            except RemotePaneError as e:
                add(False, "遠端 gh 檢查（herdr pane）", str(e), "確認遠端 herdr 在跑；必要時 herdr machine reconnect（需要你自己輸入密碼）")
    check_remote_test(add, cfg, run, which)
    return rows


USAGE = "用法：preflight.py [<config.toml>]\n結束碼：0 = 全部通過；1 = 有未通過的項目；2 = 設定檔無法讀取"


def main():
    args = sys.argv[1:]
    if args and args[0] in ("-h", "--help"):
        print(USAGE)
        sys.exit(0)
    try:
        cfg = tomllib.load(open(args[0], "rb")) if args else {}
    except (OSError, tomllib.TOMLDecodeError) as e:
        print(f"設定檔無法讀取：{args[0]}（{e}）\n{USAGE}", file=sys.stderr)
        sys.exit(2)
    rows = collect(cfg)
    w = max(len(r[1]) for r in rows)
    for ok, name, detail, fix in rows:
        print(f"{'✓' if ok else '✗'} {name.ljust(w)}  {detail}" + ("" if ok else f"\n    → {fix}"))
    bad = sum(1 for r in rows if not r[0])
    print(f"\n{len(rows) - bad}/{len(rows)} 通過")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    try:
        main()
    except bounded_run.CommandTimeout as e:
        sys.exit(str(e))
