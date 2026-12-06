#!/usr/bin/env python3
"""workflow 完成後的清理（#114）：本機 worktree 與分支、herdr tab／pane／agent、遠端暫存、driver 檔案，
並產出「明確記錄」用的清理留言（也是一則 phase=cleanup 的交接留言，格式見 #122）。

整組關閉（#233）：agent 不在階段結束時關閉，而是 PR 合併（或關閉）後由本工具一次關閉該 issue 所有 i<issue>-* 的 agent 與 pane（先於刪 worktree，避免 pane 的工作目錄占用）；
lead 與 i<issue> tab 不關，由 coordinator 在收到 done 回報後關閉。

安全：PR 必須已合併才清（--closed-unmerged 例外：PR 已關閉未合併且本機 tip 已在遠端、無未提交內容，#217）；只動屬於該 issue 的資源（agent 名稱 i<issue>-<agent>-<任務>、tab 標籤 i<issue>）；
預設只 dry-run，加 --execute 才動手；單項失敗不中止其餘項目；未提交變更的 worktree 由 worktree-prune.sh 保留。

用法：cleanup.py --issue N --pr M --repo ORG/REPO --gh-user 帳號 --ws <name>_ws --branch 分支 --prune <worktree-prune.sh>
                 [--machine 標籤 --ssh-target user@host --ssh-key 私鑰 --remote-box 遠端暫存目錄(相對家目錄)]
                 [--remote-worktree 遠端 worktree 路徑(相對家目錄，須是 worktree\\<issue>\\<slug>，或過渡期的 .worktree 底下)]
                 [--box 本機暫存目錄] [--comment-out 檔案] [--execute]
"""
import argparse
import json
import os
import re
import shutil
import signal
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # python -I 不含腳本目錄
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shared"))  # 共用程式（#287）
import handoff  # noqa: E402
import team_layout  # noqa: E402
import wtlayout  # noqa: E402


def owned_agent(issue, name):
    """agent 名稱 i<issue>-<agent>-<任務>；issue 後一定接「-」，所以 i7 不會誤中 i70。"""
    return bool(name) and re.fullmatch(rf"i{issue}-[a-z0-9]+-[a-z0-9][a-z0-9-]*", name) is not None


def owned_tab(issue, label):
    """tab 標籤可能帶圖示前綴（例如「󰄛 i7」），比對最後一個詞。"""
    parts = (label or "").split()
    return bool(parts) and parts[-1] == f"i{issue}"


def is_lead(name):
    return bool(name) and name.endswith("-lead")


def residual_agents(issue, agents):
    """關閉後仍存在的本 issue agent 名稱；lead 不算（lead 與 `i<issue>` tab 由 coordinator 在 done 後關閉，#188、#233）。"""
    return [a["name"] for a in agents if owned_agent(issue, a.get("name")) and not is_lead(a["name"])]


def _herdr(machine):
    return ["herdr", "--machine", machine] if machine else ["herdr"]


def plan(issue, pr_state, agents, tabs, ws, branch, prune, machine=None, ssh_target=None, ssh_key=None,
         remote_box=None, box=None, box_files=(), issue_closed=False, remote_worktree=None, trust_script=None, closed_unmerged=False, tip_problems=(),
         isdir=os.path.isdir, phase="all", merge_problems=(), tmp_files=(), comment_out=None):
    """組出清理計畫（不執行任何東西）。agents／tabs 是 herdr 的 JSON 清單。
    closed_unmerged（#217）：PR 已關閉未合併時，明確加旗標且 tip_problems 為空才放行，worktree 以 --closed-unmerged 刪除。
    放棄 issue（#243）：尚無 PR（pr_state 為 NONE）同樣要明確加旗標並符合相同條件。
    phase（#243）：agents 只含 tab／pane 的關閉，rest 只含其餘項目（worktree、信任、位置表…），all 為全部；
    lead 在兩階段之間插入掛鉤（例如 docker 資源清理），所以順序是 agents → 掛鉤 → rest。
    merge_problems（#372）：PR 已合併時 merge_problems() 的結果；非空就不刪 worktree 與分支（記為失敗並附原因），也不移除信任記錄，其餘照常。
    tmp_files（#390）：<box>/tmp 的檔名；本 issue 的 i<n>-* 執行期暫存殘留一併刪除，正在寫的清理留言（comment_out）除外。"""
    closing = False
    if pr_state in ("CLOSED", "NONE") and closed_unmerged:
        if tip_problems:
            return {"allowed": False, "reason": "PR 已關閉未合併，但不符合清理條件：" + "；".join(tip_problems),
                    "items": [], "skipped": []}
        closing = True
    elif pr_state == "NONE":
        return {"allowed": False, "reason": "issue 尚無 PR，沒有可確認的合併狀態，不清理；放棄 issue 要清理請加 --closed-unmerged（lead_run.py --abandon 會帶）",
                "items": [], "skipped": []}
    elif pr_state != "MERGED":
        hint = "；PR 已關閉未合併要清理請加 --closed-unmerged" if pr_state == "CLOSED" else ""
        return {"allowed": False, "reason": f"PR 狀態為 {pr_state}，尚未合併，不清理{hint}", "items": [], "skipped": []}
    h = _herdr(machine)
    items, skipped, tab_skipped = [], [], []
    # 整組關閉（#233）：本 issue 所有 builder、tester、reviewer、researcher 的 agent 與 pane，先於刪 worktree；
    # lead 不關（lead 無法關閉自己，它正在執行本工具），lead 與 i<n> tab 由 coordinator 在收到 done 回報後關閉
    mine = [a for a in agents if owned_agent(issue, a.get("name")) and not is_lead(a["name"])]
    closed_panes = set()
    for t in tabs:
        if not owned_tab(issue, t.get("label")):
            continue
        inside = [a for a in agents if a.get("tab_id") == t["tab_id"]]
        foreign = [a for a in inside if not owned_agent(issue, a.get("name"))]
        if foreign:
            tab_skipped.append({"what": f"tab {t['tab_id']}（{t['label'].split()[-1]}）",
                                "reason": "內有非本 issue 的 agent，tab 保留，只關閉屬於本 issue 的 pane"})
            continue
        if any(is_lead(a.get("name")) and owned_agent(issue, a.get("name")) for a in inside):
            tab_skipped.append({"what": f"tab {t['tab_id']}（{t['label'].split()[-1]}）與 lead",
                                "reason": "lead 無法關閉自己；lead 與 tab 由 coordinator 在收到 done 回報後關閉，這裡只關閉其餘 agent 的 pane"})
            continue
        items.append({"kind": "tab", "id": t["tab_id"], "name": t["label"].split()[-1],
                      "command": h + ["tab", "close", t["tab_id"]]})
        closed_panes.update(a["pane_id"] for a in inside)
    for a in mine:
        if a["pane_id"] in closed_panes:
            continue
        items.append({"kind": "pane", "id": a["pane_id"], "name": a["name"],
                      "command": h + ["pane", "close", a["pane_id"]]})
    parsed = wtlayout.parse_branch(branch)
    if not closing and parsed and parsed[0] == str(issue):   # 同 issue 整個資料夾一次清理（#238）；新舊兩種佈局都處理
        wt_cmd = ["bash", prune, ws, "--issue", str(issue)]
    else:                                                   # 關閉未合併只動這一個分支；分支不依慣例命名時也只能以分支找
        wt_cmd = ["bash", prune, ws, "--branch", branch] + (["--closed-unmerged"] if closing else [])
    blocked = "；".join(merge_problems) if not closing and merge_problems else ""
    if blocked:
        items.append({"kind": "worktree", "id": branch, "name": branch, "command": None, "blocked": f"不刪除：{blocked}"})
        if trust_script:
            skipped.append({"what": f"資料夾信任記錄（{branch}）", "reason": "worktree 未刪除，保留信任記錄"})
    else:
        items.append({"kind": "worktree", "id": branch, "name": branch, "command": wt_cmd})
    if trust_script and not blocked:   # 移除該 worktree 的信任記錄（#168）；dry-run 不執行，失敗不中止其餘
        paths = []
        try:
            paths.append(wtlayout.new_path(ws, branch, issue))
        except ValueError:
            pass
        legacy = wtlayout.legacy_path(ws, branch)
        if isdir(legacy) or not paths:   # 過渡期：舊位置存在才多移除一筆
            paths.append(legacy)
        for wt_path in paths:
            items.append({"kind": "trust", "id": wt_path, "name": wt_path.replace(ws.rstrip("/") + "/", "", 1),
                          "command": ["python3", trust_script, "--path", wt_path, "--role", "lead", "--ws", ws, "--remove", "--apply"]})
    if machine and ssh_target and remote_box:
        opts = ["-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes"] + (["-i", ssh_key] if ssh_key else [])
        rb = remote_box.replace("/", "\\")
        items.append({"kind": "remote_box", "id": remote_box, "name": f"{remote_box}\\i{issue}-*",
                      "command": ["ssh", *opts, ssh_target, f"del /q /f {rb}\\i{issue}-*"]})
    if machine and ssh_target and remote_worktree:
        opts = ["-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes"] + (["-i", ssh_key] if ssh_key else [])
        rw = remote_worktree.replace("/", "\\")
        parts = rw.strip("\\").split("\\")
        if "worktree" in parts and len(parts) - parts.index("worktree") == 3:   # ...\worktree\<issue>\<slug>（#238）
            items.append({"kind": "remote_worktree", "id": remote_worktree, "name": rw,
                          "command": ["ssh", *opts, ssh_target, f'rmdir /s /q "{rw}"'],
                          "verify": ["ssh", *opts, ssh_target, f'if exist "{rw}" (exit 1) else (exit 0)']})
            parent = "\\".join(parts[:-1])
            # 空的 issue 資料夾以非遞迴 rmdir 盡力移除：同 issue 還有別的 worktree 時會失敗而保留，這不算清理失敗
            items.append({"kind": "remote_issue_dir", "id": parent, "name": parent, "best_effort": True,
                          "command": ["ssh", *opts, ssh_target, f'rmdir "{parent}" 2>nul']})
        elif "\\.worktree\\" in rw:   # 過渡期：舊結構 .worktree\<分支>；只允許刪 worktree 底下的資料夾，絕不動 src
            items.append({"kind": "remote_worktree", "id": remote_worktree, "name": rw,
                          "command": ["ssh", *opts, ssh_target, f'rmdir /s /q "{rw}"'],
                          # rmdir 在資料夾被 pane 或程序占用時會回 0 卻沒刪掉（#197），刪後以 if exist 驗證
                          "verify": ["ssh", *opts, ssh_target, f'if exist "{rw}" (exit 1) else (exit 0)']})
        else:
            skipped.append({"what": f"遠端 worktree {rw}", "reason": "不在 worktree\\<issue>\\<slug>（或過渡期的 .worktree）底下，不刪除"})
    if box and any(f in (os.path.basename(team_layout.table_path(box, issue)), os.path.basename(team_layout.log_path(box, issue))) for f in box_files):
        items.append({"kind": "layout", "id": box, "issue": issue, "name": os.path.basename(team_layout.table_path(box, issue)), "command": None})
    if box and box_files:
        mine_files = sorted(f for f in box_files if f.startswith(f"i{issue}-"))
        if issue_closed:
            if mine_files:
                items.append({"kind": "local_files", "id": box, "name": f"i{issue}-*",
                              "paths": [f"{box}/{f}" for f in mine_files], "command": None})
        elif mine_files:
            skipped.append({"what": f"driver 檔案 i{issue}-*（{len(mine_files)} 個）", "reason": "issue 尚未關閉，保留 state 與 result 檔"})
    if box and tmp_files:
        tmp = os.path.join(box, "tmp")
        live = os.path.abspath(comment_out) if comment_out else None
        left = [os.path.join(tmp, f) for f in sorted(tmp_files)
                if f.startswith(f"i{issue}-") and os.path.abspath(os.path.join(tmp, f)) != live]
        if left:
            items.append({"kind": "local_files", "id": tmp, "name": f"tmp/i{issue}-*", "paths": left, "command": None})
    if phase == "agents":
        items = [i for i in items if i["kind"] in ("tab", "pane")]
        skipped = tab_skipped + skipped
    elif phase == "rest":
        items = [i for i in items if i["kind"] not in ("tab", "pane")]
    else:
        skipped = tab_skipped + skipped
    return {"allowed": True, "reason": "", "items": items, "skipped": skipped}


# fetch 用的行程內 credential helper（同 push_branch.py）：token 只經環境變數 GH_TOKEN，不寫檔、不出現在參數、不改全域設定
_CRED = '!f() { echo username=x-access-token; echo "password=$GH_TOKEN"; }; f'


def merge_problems(ws, branch, pr, run, fast_forward=True):
    """PR 已合併時的放行條件（#372）：先 fetch PR 的目標分支，再以 forge 的合併 commit 為準，不信任本機可能過期的 ref。
    合併 commit 必須在 fetch 後的 origin/<base> 上，本機分支 tip（有的話）必須包含在合併 commit 內。
    確認後把 src 的本機 base 以 --ff-only 快轉到 origin/<base>（src 須在 base 且無未提交變更；src 本來就追最新整合分支，#25、#46），
    worktree-prune.sh 才能以本機 base 判定已併入並用 branch -d 刪除（不用 -D）。fast_forward=False（dry-run）只檢查可否快轉，不動 src。
    回傳不符合的原因清單（空 = 放行）；任何一步失敗都不猜，視為不符合。run(cmd) -> (rc, 輸出)。"""
    src = f"{ws}/src"
    base = pr.get("baseRefName") or ""
    oid = (pr.get("mergeCommit") or {}).get("oid") or ""
    if not base or not oid:
        return ["查不到 PR 的目標分支或合併 commit，無法確認已併入"]
    remote_ref = f"refs/remotes/origin/{base}"
    rc, out = run(["git", "-C", src, "-c", "credential.helper=", "-c", f"credential.helper={_CRED}",
                   "fetch", "-q", "origin", f"+refs/heads/{base}:{remote_ref}"])
    if rc != 0:
        return [f"git fetch origin {base} 失敗（{out.strip()[:120]}），本機的遠端 ref 可能過期，無法確認已併入"]
    rc, _ = run(["git", "-C", src, "merge-base", "--is-ancestor", oid, remote_ref])
    if rc != 0:
        return [f"PR 的合併 commit {oid[:12]} 不在 fetch 後的 origin/{base} 上"]
    rc, tip = run(["git", "-C", src, "rev-parse", "--verify", "-q", f"refs/heads/{branch}"])
    if rc == 0 and tip.strip():
        rc, _ = run(["git", "-C", src, "merge-base", "--is-ancestor", tip.strip(), oid])
        if rc != 0:
            return [f"本機分支 {branch} 有不在 PR 合併 commit 內的提交"]
    rc, head = run(["git", "-C", src, "symbolic-ref", "-q", "--short", "HEAD"])
    head = head.strip() if rc == 0 else ""
    if head != base:
        return [f"src 不在 {base}（目前為 {head or '分離 HEAD'}），無法快轉本機 {base}"]
    rc, st = run(["git", "-C", src, "status", "--porcelain", "--untracked-files=no"])
    if rc != 0 or st.strip():
        return [f"src 有未提交變更（或無法檢查），無法快轉本機 {base}"]
    if not fast_forward:
        rc, _ = run(["git", "-C", src, "merge-base", "--is-ancestor", f"refs/heads/{base}", remote_ref])
        return [] if rc == 0 else [f"本機 {base} 無法快轉到 origin/{base}（已分岔）"]
    rc, out = run(["git", "-C", src, "merge", "--ff-only", "-q", remote_ref])
    if rc != 0:
        return [f"本機 {base} 無法快轉到 origin/{base}（{out.strip()[:120]}）"]
    return []


def check_closed_unmerged(ws, branch, run, isdir=os.path.isdir, no_pr=False):
    """PR 已關閉未合併時的放行條件（#217）：本機分支 tip 必須等於遠端同名分支的 tip，且 worktree 沒有未提交內容。
    回傳不符合的原因清單（空 = 放行）。查不到就視為不符合，不猜。run(cmd) -> (rc, 輸出)。
    no_pr（#243，放棄尚無 PR 的 issue）：本機沒有這個分支就沒有可能遺失的提交，不算問題；有分支則條件相同。"""
    src = f"{ws}/src"
    problems = []
    rc, local = run(["git", "-C", src, "rev-parse", "--verify", "-q", f"refs/heads/{branch}"])
    local = local.strip() if rc == 0 else ""
    if not local:
        if not no_pr:
            problems.append(f"找不到本機分支 {branch}")
    else:
        rc, out = run(["git", "-C", src, "ls-remote", "--heads", "origin", branch])
        remote = next((ln.split()[0] for ln in out.splitlines() if ln.split()[1:] == [f"refs/heads/{branch}"]), "") if rc == 0 else ""
        if rc != 0:
            problems.append("查不到遠端分支（無法確認本機 tip 已推送）")
        elif remote != local:
            problems.append("本機 tip 不在遠端（遠端沒有同名分支，或 tip 不同）；請先推送，或確認不需要這些提交")
    wt = wtlayout.locate(ws, branch, isdir=isdir)   # 新位置優先，過渡期也看舊位置
    if isdir(wt):
        rc, st = run(["git", "-C", wt, "status", "--porcelain"])
        if rc != 0:
            problems.append("無法檢查 worktree 是否有未提交內容")
        elif st.strip():
            problems.append("worktree 有未提交內容")
    return problems


STILL_EXISTS = "仍存在（可能被 pane 或程序占用；請先關閉占用的 pane 或程序再重試）"


def _delete_verified(it, run):
    """執行刪除並驗證路徑已消失；仍存在就重試一次。回傳 (rc, 輸出)。"""
    rc, out = run(it["command"])
    for attempt in range(2):
        vrc, _ = run(it["verify"])
        if vrc == 0:
            return rc, out
        if attempt == 0:
            rc, out = run(it["command"])
    return 1, f"{it['name']} {STILL_EXISTS}；刪除指令輸出：{out.strip()[:120]}"


def _worktree_gone(out, exists):
    """worktree-prune.sh 宣稱「已刪除：<路徑>」「已移除空資料夾：<路徑>」的路徑必須真的不存在；保留的項目（警告）不算失敗。"""
    left = [ln.split("：", 1)[1].split("（")[0].strip() for ln in out.splitlines() if ln.startswith(("已刪除：", "已移除空資料夾："))]
    still = [x for x in left if x and exists(x)]
    return still


def remove_entry(path):
    """刪除 .box 的一個 i<n>-* 項目（#373）：符號連結只刪連結本身（不跟隨），目錄整個刪除（rmtree 不跟隨內部連結），其餘為檔案。"""
    if os.path.isdir(path) and not os.path.islink(path):
        shutil.rmtree(path)
    else:
        os.remove(path)


def execute(p, run, dry_run=True, remove=remove_entry, exists=os.path.exists):
    """執行計畫。dry-run 只對 worktree 跑預覽（--dry-run，唯讀）；其餘項目一律不動。單項失敗繼續。
    run(cmd) -> (returncode, 輸出)。"""
    results = []
    for it in p["items"]:
        base = {"kind": it["kind"], "id": it["id"], "name": it["name"], "output": ""}
        if it.get("blocked"):   # 判定前置條件不符（#372）：不執行，記為失敗並附原因
            results.append({**base, "status": "failed", "output": it["blocked"]})
            continue
        if it["kind"] == "layout":   # issue team 的位置表（#271）隨整組關閉刪除
            if dry_run:
                results.append({**base, "status": "dry-run"})
                continue
            try:
                team_layout.forget(it["id"], it["issue"])
                results.append({**base, "status": "done"})
            except OSError as e:
                results.append({**base, "status": "failed", "output": str(e)})
            continue
        if it["kind"] == "local_files":
            if dry_run:
                results.append({**base, "status": "dry-run", "output": "、".join(os.path.basename(x) for x in it["paths"])})
                continue
            errors = []
            for path in it["paths"]:   # 單一項目失敗不中止其餘（#373）
                try:
                    remove(path)
                except OSError as e:
                    errors.append(f"{os.path.basename(path)}：{e.strerror or e}")
            results.append({**base, "status": "failed" if errors else "done", "output": "；".join(errors)})
            continue
        if dry_run:
            if it["kind"] == "worktree":
                rc, out = run(it["command"] + ["--dry-run"])
                results.append({**base, "status": "preview" if rc == 0 else "failed", "output": out})
            else:
                results.append({**base, "status": "dry-run"})
            continue
        try:
            if it.get("verify"):
                rc, out = _delete_verified(it, run)
            else:
                rc, out = run(it["command"])
                if rc == 0 and it["kind"] == "worktree":
                    still = _worktree_gone(out, exists)
                    if still:
                        rc, out = 1, "；".join(f"{x} {STILL_EXISTS}" for x in still)
        except Exception as e:   # 單項例外也不中止其餘清理，記錄成失敗
            rc, out = 1, f"{type(e).__name__}：{e}"
        results.append({**base, "status": "done" if (rc == 0 or it.get("best_effort")) else "failed", "output": out})
    return {"results": results, "skipped": p["skipped"]}


def _rel(text, ws):
    """路徑一律寫成相對 <name>_ws，不留絕對家目錄路徑。"""
    base = os.path.abspath(ws).rstrip("/") + "/" if ws else ""
    out = text.replace(base, "") if base else text
    return out.replace(ws.rstrip("/") + "/", "") if ws else out


def render_comment(issue, pr, head_sha, result, ws):
    """清理留言：人看的清單 + 機器可讀區塊（phase=cleanup）。"""
    lines = [f"workflow 完成後的清理結果（issue #{issue}，{f'PR #{pr}' if pr else '尚無 PR'}）。"]
    names = {"worktree": "本機 worktree 與分支", "tab": "herdr tab", "pane": "herdr pane／agent",
             "trust": "資料夾信任記錄", "layout": "issue team 位置表", "remote_box": "遠端暫存檔", "remote_worktree": "遠端 worktree", "remote_issue_dir": "遠端空的 issue 資料夾", "local_files": "driver 狀態與結果檔"}
    failed = [r for r in result["results"] if r["status"] == "failed"]
    for kind, title in names.items():
        rs = [r for r in result["results"] if r["kind"] == kind and r["status"] != "failed"]
        if rs:
            lines.append(f"\n已清理的 {title}：")
            for r in rs:
                if kind == "worktree":
                    done = [ln for ln in r["output"].splitlines() if ln.startswith("已刪除：")]
                    lines += [f"- {_rel(ln[len('已刪除：'):], ws)}" for ln in done] or [f"- 分支 {r['id']}（無可刪除的 worktree）"]
                elif kind in ("tab", "pane"):
                    lines.append(f"- {r['name']}（{r['id']}）")
                else:
                    lines.append(f"- {_rel(str(r['name']), ws)}")
    left = [f"- {s['what']}：{s['reason']}" for s in result["skipped"]]
    for r in result["results"]:   # worktree-prune.sh 保留的項目（未提交變更、未推送提交）會以「警告：」輸出
        left += [f"- {_rel(ln[len('警告：'):], ws)}" for ln in r["output"].splitlines() if ln.startswith("警告：")]
    left += [f"- {names.get(r['kind'], r['kind'])} {_rel(str(r['name']), ws)}：失敗（{_rel(r['output'].strip(), ws)[:200]}）" for r in failed]
    lines.append("\n未清理的項目與原因：" if left else "\n未清理的項目：無")
    lines += left
    residual = result.get("residual")
    if residual:
        lines.append("\n關閉後仍存在的 agent（需人工處理或由 coordinator 重試）：")
        lines += [f"- {x}" for x in residual]
    elif residual is not None:
        lines.append("\n驗證：本 issue 的 agent 無殘留。")
    lines.append(f"\nlead 與 `i{issue}` tab 由 coordinator 在收到 done 回報後關閉（lead 無法關閉自己）。")
    block = {"phase": "cleanup", "role": "admin", "issue": issue, "pr": pr or None, "head_sha": head_sha,
             "status": "failed" if failed else "ok", "decisions": [],
             "blockers": [f"{r['kind']} {_rel(str(r['name']), ws)} 清理失敗" for r in failed],
             "next": "人工處理未清理項目後關閉 issue" if (failed or result["skipped"]) else "關閉 issue",
             "task_hash": f"cleanup-i{issue}-pr{pr}" if pr else f"cleanup-i{issue}-nopr"}
    return handoff.render("\n".join(lines), block)


def collect(run, machine=None):
    """從 herdr 取得 agent 與 tab 清單（唯讀）。"""
    h = _herdr(machine)
    rc, out = run(h + ["agent", "list"])
    agents = json.loads(out)["result"]["agents"] if rc == 0 else []
    rc, out = run(h + ["tab", "list"])
    tabs = json.loads(out)["result"]["tabs"] if rc == 0 else []
    return agents, tabs


def _run(cmd, env=None, timeout=120, stdout_only=False):
    """執行外部指令：有逾時（結束碼 124）、不讀 stdin、git 不跳互動提示；逾時時整個行程群組一起結束，
    不留下占用資料夾的子行程。找不到指令回 127，不丟例外。"""
    e = {**os.environ, "GIT_TERMINAL_PROMPT": "0", **(env or {})}
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, encoding="utf-8", errors="replace", env=e, start_new_session=True)
    except FileNotFoundError:
        return 127, f"找不到指令：{cmd[0]}"
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            proc.kill()
        proc.communicate()
        return 124, f"逾時（{timeout} 秒）：{cmd[0]}"
    if stdout_only and proc.returncode == 0:  # 解析 JSON 用：成功時不混入 stderr 的 hint（#204）
        return 0, out.strip()
    return proc.returncode, (out + err).strip()


def _json_run(cmd, env=None, timeout=120):
    """herdr／gh 的 JSON 輸出用：成功只回 stdout（#204）。"""
    return _run(cmd, env=env, timeout=timeout, stdout_only=True)


def _step_run(cmd):
    """清理流程用：worktree-prune.sh 自己對每個 git 步驟另有逾時，外層給較長的總時限。"""
    return _run(cmd, timeout=300 if cmd and cmd[0] == "bash" else 120)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--issue", type=int, required=True)
    ap.add_argument("--pr", type=int, default=0, help="PR 編號；0＝尚無 PR（放棄 issue，需搭配 --closed-unmerged；#243）")
    for a in ("repo", "gh-user", "ws", "branch", "prune"):
        ap.add_argument(f"--{a}", required=True)
    for a in ("machine", "ssh-target", "ssh-key", "remote-box", "remote-worktree", "box", "comment-out", "trust-script"):
        ap.add_argument(f"--{a}")
    ap.add_argument("--closed-unmerged", action="store_true",
                    help="PR 已關閉未合併時也清理（本機 tip 須已在遠端、worktree 無未提交內容，否則拒絕；#217）")
    ap.add_argument("--phase", choices=("all", "agents", "rest"), default="all",
                    help="agents＝只關 tab／pane（驗證無殘留，有殘留結束碼 1）；rest＝其餘項目與清理留言；all＝全部（#243）")
    ap.add_argument("--agents-result", help="agents 階段把結果寫到這個檔，rest 階段讀入，合併進同一則清理留言（#243）")
    ap.add_argument("--execute", action="store_true", help="真的清理；預設只 dry-run")
    a = ap.parse_args(argv)

    rc, tok = _run(["gh", "auth", "token", "--user", a.gh_user], stdout_only=True)
    if rc != 0:
        print(json.dumps({"error": f"取不到帳號 {a.gh_user} 的 token"}, ensure_ascii=False))
        return 2
    env = {"GH_TOKEN": tok}
    if a.pr:
        rc, out = _run(["gh", "pr", "view", str(a.pr), "-R", a.repo, "--json", "state,headRefOid,baseRefName,mergeCommit"], env=env, stdout_only=True)
        pr = json.loads(out) if rc == 0 else {"state": "UNKNOWN", "headRefOid": ""}
    else:
        pr = {"state": "NONE", "headRefOid": ""}
    rc, out = _run(["gh", "issue", "view", str(a.issue), "-R", a.repo, "--json", "state"], env=env, stdout_only=True)
    closed = rc == 0 and json.loads(out).get("state") == "CLOSED"
    problems = (check_closed_unmerged(a.ws, a.branch, _step_run, no_pr=pr["state"] == "NONE")
                if a.closed_unmerged and pr["state"] in ("CLOSED", "NONE") else ())
    merged_problems = (merge_problems(a.ws, a.branch, pr, lambda c: _run(c, env=env), fast_forward=a.execute)   # 先 fetch 再判定（#372）
                       if pr["state"] == "MERGED" and a.phase != "agents" else ())
    agents, tabs = collect(_json_run, a.machine)
    files = sorted(os.listdir(a.box)) if a.box and os.path.isdir(a.box) else []
    tmp = os.path.join(a.box, "tmp") if a.box else None
    tmp_files = sorted(os.listdir(tmp)) if tmp and os.path.isdir(tmp) else []
    p = plan(a.issue, pr["state"], agents, tabs, a.ws, a.branch, a.prune, a.machine, a.ssh_target, a.ssh_key,
             a.remote_box, a.box, files, closed, a.remote_worktree, a.trust_script, a.closed_unmerged, problems, phase=a.phase,
             merge_problems=merged_problems, tmp_files=tmp_files, comment_out=a.comment_out)
    if not p["allowed"]:
        print(json.dumps(p, ensure_ascii=False))
        return 1
    result = execute(p, _step_run, dry_run=not a.execute)
    if a.execute and a.phase == "agents" and a.agents_result:   # 交給 rest 階段併入清理留言（#243）
        with open(a.agents_result, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False)
    if a.execute and a.phase == "rest" and a.agents_result and os.path.exists(a.agents_result):
        try:
            with open(a.agents_result, encoding="utf-8") as f:
                prior = json.load(f)
            result = {"results": prior["results"] + result["results"], "skipped": prior["skipped"] + result["skipped"]}
        except (OSError, ValueError, KeyError, TypeError):
            pass
    if a.execute:   # 關閉後再讀一次 agent 清單，列出殘留（#188）
        try:
            result["residual"] = residual_agents(a.issue, collect(_json_run, a.machine)[0])
        except Exception:  # noqa: BLE001
            result["residual"] = None
    print(json.dumps({"dry_run": not a.execute, **result}, ensure_ascii=False, indent=2))
    if a.execute:
        if a.phase != "agents":
            comment = render_comment(a.issue, a.pr, (pr.get("headRefOid") or "")[:12], result, a.ws)
            if a.comment_out:
                open(a.comment_out, "w", encoding="utf-8").write(comment)
        if a.phase == "agents" and result["residual"] != []:   # 殘留（或無法確認）要讓 lead 重試並記錄
            return 1
        return 1 if any(r["status"] == "failed" for r in result["results"]) else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
