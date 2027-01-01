#!/usr/bin/env python3
__doc__ = """workflow 完成後的清理（#114）：本機 worktree 與分支、herdr tab／pane／agent、遠端暫存、driver 檔案，
並產出「明確記錄」用的清理留言（也是一則 phase=cleanup 的交接留言，格式見 #122）。

整組關閉（#233）：agent 不在階段結束時關閉，而是 PR 合併（或關閉）後由本工具一次關閉該 issue 所有 i<issue>-* 的 agent 與 pane（先於刪 worktree，避免 pane 的工作目錄占用）；
lead 與 i<issue> tab 不關，由 coordinator 在收到 done 回報後關閉。

安全：PR 必須已合併才清（--closed-unmerged 例外：PR 已關閉未合併且本機 tip 已在遠端、無未提交內容，#217）；只動屬於該 issue 的資源（agent 名稱 i<issue>-<agent>-<任務>、tab 標籤 i<issue>）；
預設只 dry-run，加 --execute 才動手；單項失敗不中止其餘項目；未提交變更的 worktree 由 worktree-prune.sh 保留。

用法：cleanup.py --issue N --pr M --repo ORG/REPO --gh-user 帳號 --ws <工作區路徑：絕對，或相對於目前目錄> --branch 分支 --prune <worktree-prune.sh>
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
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shared"))
import handoff  # noqa: E402
import herdr_drive  # noqa: E402
import lead_io  # noqa: E402
import target  # noqa: E402
import team_layout  # noqa: E402
import herdr_space  # noqa: E402
import wtlayout  # noqa: E402


def owned_agent(issue, name):
    return bool(name) and re.fullmatch(rf"i{issue}-[a-z0-9]+-[a-z0-9][a-z0-9-]*", name) is not None


def owned_tab(issue, label):
    parts = (label or "").split()
    return bool(parts) and parts[-1] == f"i{issue}"


def is_lead(name):
    return bool(name) and name.endswith("-lead")


def workers(issue, agents, box=None, panes=None):
    if box:
        table, _ = team_layout.load_table(box, issue)
        if not table:
            return []
        found = team_layout.survey(herdr_space.prefix(herdr_space.box_code(box), issue), table, agents, panes,
                                   keep_shared=panes is None)
        mine = (found["recorded"] | found["team"]) - lead_panes(issue, agents, box, table)
        return [a for a in agents if a.get("pane_id") in mine]
    return [a for a in agents if owned_agent(issue, a.get("name")) and not is_lead(a["name"])]


def lead_panes(issue, agents, box, table):
    name = herdr_space.prefix(herdr_space.box_code(box), issue) + "lead"
    return {table["slots"].get("lead")} | {a.get("pane_id") for a in agents if a.get("name") == name}


def residual_agents(issue, agents, box=None, panes=None):
    left = [a["name"] for a in workers(issue, agents, box, panes)]
    if not box:
        return left
    table, problem = team_layout.load_table(box, issue)
    if problem:
        left.append(f"無法確認：{problem}")
    if not table:
        ws = os.path.dirname(os.path.abspath(box))
        workspace = herdr_space.configured_id(ws) or os.environ.get("HERDR_WORKSPACE_ID", "w1")
        table = team_layout.new_table(issue, None, workspace, None, False, 0)
    found = team_layout.survey(herdr_space.prefix(herdr_space.box_code(box), issue), table, agents, panes)
    leads = lead_panes(issue, agents, box, table)
    left += [team_layout.describe_unconfirmed(pane, found["names"].get(pane)) for pane in sorted(found["unknown"] - leads)]
    return left + [team_layout.describe_unconfirmed(a["pane_id"], a["name"]) for a in found["stray"]
                   if a["pane_id"] not in leads]


def _herdr(machine):
    return ["herdr", "--machine", machine] if machine else ["herdr"]


def plan(issue, pr_state, agents, tabs, ws, branch, prune, machine=None, ssh_target=None, ssh_key=None,
         remote_box=None, box=None, box_files=(), issue_closed=False, remote_worktree=None, trust_script=None, closed_unmerged=False, tip_problems=(),
         isdir=os.path.isdir, phase="all", merge_problems=(), tmp_files=(), comment_out=None, branch_gone=False, panes=None):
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
    code = herdr_space.code_for(ws)
    registry = (box or os.path.join(ws, ".box")) if code else None
    mine = workers(issue, agents, registry, panes)
    closed_panes = set()
    for t in tabs:
        if registry or not owned_tab(issue, t.get("label")):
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
    if not closing and parsed and parsed[0] == str(issue):
        wt_cmd = ["bash", prune, ws, "--issue", str(issue)]
    else:
        wt_cmd = ["bash", prune, ws, "--branch", branch] + (["--closed-unmerged"] if closing else [])
    blocked = "；".join(merge_problems) if not closing and merge_problems else ""
    if closing and branch_gone:
        skipped.append({"what": f"本機 worktree 與分支（{branch}）", "reason": "本機已沒有該分支與 worktree，不需刪除"})
    elif blocked:
        items.append({"kind": "worktree", "id": branch, "name": branch, "command": None, "blocked": f"不刪除：{blocked}"})
        if trust_script:
            skipped.append({"what": f"資料夾信任記錄（{branch}）", "reason": "worktree 未刪除，保留信任記錄"})
    else:
        items.append({"kind": "worktree", "id": branch, "name": branch, "command": wt_cmd})
    if trust_script and not blocked:
        paths = []
        try:
            paths.append(wtlayout.new_path(ws, branch, issue))
        except ValueError:
            pass
        legacy = wtlayout.legacy_path(ws, branch)
        if isdir(legacy) or not paths:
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
        if "worktree" in parts and len(parts) - parts.index("worktree") == 3:
            items.append({"kind": "remote_worktree", "id": remote_worktree, "name": rw,
                          "command": ["ssh", *opts, ssh_target, f'rmdir /s /q "{rw}"'],
                          "verify": ["ssh", *opts, ssh_target, f'if exist "{rw}" (exit 1) else (exit 0)']})
            parent = "\\".join(parts[:-1])
            items.append({"kind": "remote_issue_dir", "id": parent, "name": parent, "best_effort": True,
                          "command": ["ssh", *opts, ssh_target, f'rmdir "{parent}" 2>nul']})
        elif "\\.worktree\\" in rw:
            items.append({"kind": "remote_worktree", "id": remote_worktree, "name": rw,
                          "command": ["ssh", *opts, ssh_target, f'rmdir /s /q "{rw}"'],
                          "verify": ["ssh", *opts, ssh_target, f'if exist "{rw}" (exit 1) else (exit 0)']})
        else:
            skipped.append({"what": f"遠端 worktree {rw}", "reason": "不在 worktree\\<issue>\\<slug>（或過渡期的 .worktree）底下，不刪除"})
    if not code and box and any(f in (os.path.basename(team_layout.table_path(box, issue)), os.path.basename(team_layout.log_path(box, issue))) for f in box_files):
        items.append({"kind": "layout", "id": box, "issue": issue, "name": os.path.basename(team_layout.table_path(box, issue)), "command": None})
    if box and box_files:
        mine_files = sorted(f for f in box_files if f.startswith((herdr_space.prefix(code, issue), f"i{issue}-")))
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
                if f.startswith((herdr_space.prefix(code, issue), f"i{issue}-cleanup-")) and os.path.abspath(os.path.join(tmp, f)) != live]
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


_CRED = '!f() { echo username=x-access-token; echo "password=$GH_TOKEN"; }; f'


def merge_problems(ws, branch, pr, run, fast_forward=True):
    src = target.path(ws)
    base = pr.get("baseRefName") or ""
    oid = (pr.get("mergeCommit") or {}).get("oid") or ""
    if not base or not oid:
        return ["查不到 PR 的目標分支或合併 commit，無法確認已併入"]
    remote_ref = f"refs/remotes/origin/{base}"
    for attempt in range(3):
        rc, out = run(["git", "-C", src, "-c", "credential.helper=", "-c", f"credential.helper={_CRED}",
                       "fetch", "-q", "origin", f"+refs/heads/{base}:{remote_ref}"])
        if not rc:
            break
        if f"fetching ref {remote_ref} failed: incorrect old value provided" not in out:
            return [f"git fetch origin {base} 失敗（{out.strip()[:120]}），本機的遠端 ref 可能過期，無法確認已併入"]
        if attempt == 2:
            return [f"git fetch origin {base} 失敗（{out.strip()}），無法確認已併入"]
        time.sleep(1)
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


def _in_remote_base(src, tip, base, run):
    if not base:
        rc, ref = run(["git", "-C", src, "symbolic-ref", "-q", "--short", "refs/remotes/origin/HEAD"])
        base = ref.strip().removeprefix("origin/") if rc == 0 else ""
    if not base:
        return False
    rc, _ = run(["git", "-C", src, "merge-base", "--is-ancestor", tip, f"refs/remotes/origin/{base}"])
    return rc == 0


def _local_tip(ws, branch, run):
    rc, local = run(["git", "-C", target.path(ws), "rev-parse", "--verify", "-q", f"refs/heads/{branch}"])
    return local.strip() if rc == 0 else ""


def local_branch_gone(ws, branch, run, isdir=os.path.isdir):
    return not _local_tip(ws, branch, run) and not isdir(wtlayout.locate(ws, branch, isdir=isdir))


def check_closed_unmerged(ws, branch, run, isdir=os.path.isdir, no_pr=False, base=None):
    src = target.path(ws)
    problems = []
    local = _local_tip(ws, branch, run)
    wt = wtlayout.locate(ws, branch, isdir=isdir)
    if not local:
        if not no_pr and isdir(wt):
            problems.append(f"找不到本機分支 {branch}，但 worktree 還在（可能是分離 HEAD），無法確認提交已推送")
    else:
        rc, out = run(["git", "-C", src, "ls-remote", "--heads", "origin", branch])
        remote = next((ln.split()[0] for ln in out.splitlines() if ln.split()[1:] == [f"refs/heads/{branch}"]), "") if rc == 0 else ""
        if rc != 0:
            problems.append("查不到遠端分支（無法確認本機 tip 已推送）")
        elif remote != local and not _in_remote_base(src, local, base, run):
            problems.append("本機 tip 不在遠端（遠端沒有同名分支，或 tip 不同）；請先推送，或確認不需要這些提交")
    if isdir(wt):
        rc, st = run(["git", "-C", wt, "status", "--porcelain"])
        if rc != 0:
            problems.append("無法檢查 worktree 是否有未提交內容")
        elif st.strip():
            problems.append("worktree 有未提交內容")
    return problems


STILL_EXISTS = "仍存在（可能被 pane 或程序占用；請先關閉占用的 pane 或程序再重試）"


def _delete_verified(it, run):
    rc, out = run(it["command"])
    for attempt in range(2):
        vrc, _ = run(it["verify"])
        if vrc == 0:
            return rc, out
        if attempt == 0:
            rc, out = run(it["command"])
    return 1, f"{it['name']} {STILL_EXISTS}；刪除指令輸出：{out.strip()[:120]}"


def _worktree_gone(out, exists):
    left = [ln.split("：", 1)[1].split("（")[0].strip() for ln in out.splitlines() if ln.startswith(("已刪除：", "已移除空資料夾："))]
    still = [x for x in left if x and exists(x)]
    return still


def remove_entry(path):
    if os.path.isdir(path) and not os.path.islink(path):
        shutil.rmtree(path)
    else:
        os.remove(path)


def _kept_count(out):
    m = re.search(r"保留 (\d+) 個", out or "")
    return int(m.group(1)) if m else 0


def execute(p, run, dry_run=True, remove=remove_entry, exists=os.path.exists):
    results, skipped = [], list(p["skipped"])
    for it in p["items"]:
        base = {"kind": it["kind"], "id": it["id"], "name": it["name"], "output": ""}
        if it["kind"] == "trust" and not dry_run and exists(it["id"]):
            skipped.append({"what": f"資料夾信任記錄（{it['name']}）", "reason": "worktree 未刪除，保留信任記錄"})
            continue
        if it.get("blocked"):
            results.append({**base, "status": "failed", "output": it["blocked"]})
            continue
        if it["kind"] == "layout":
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
            for path in it["paths"]:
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
                    elif _kept_count(out):
                        rc = 1
                        out = "；".join(ln[len("警告："):] for ln in out.splitlines() if ln.startswith("警告：")) or out
        except Exception as e:
            rc, out = 1, f"{type(e).__name__}：{e}"
        results.append({**base, "status": "done" if (rc == 0 or it.get("best_effort")) else "failed", "output": out})
    return {"results": results, "skipped": skipped}


def _rel(text, ws):
    base = os.path.abspath(ws).rstrip("/") + "/" if ws else ""
    out = text.replace(base, "") if base else text
    return out.replace(ws.rstrip("/") + "/", "") if ws else out


def missing_src(ws):
    src = target.path(ws)
    if os.path.exists(os.path.join(src, ".git")):
        return []
    return [f"在 --ws 解析後的工作區找不到 {_rel(os.path.abspath(src), ws)}（需要 git 工作樹；路徑相對於該工作區）。"
            "--ws 是路徑，相對路徑依目前目錄（cwd）解析，請確認目前目錄或改用絕對路徑"]


def render_comment(issue, pr, head_sha, result, ws):
    lines = [f"結論：workflow 完成後的清理結果（issue #{issue}，{f'PR #{pr}' if pr else '尚無 PR'}）。"]
    names = {"worktree": "本機 worktree 與分支", "tab": "herdr tab", "pane": "herdr pane／agent",
             "trust": "資料夾信任記錄", "layout": "issue team 位置表", "remote_box": "遠端暫存檔", "remote_worktree": "遠端 worktree", "remote_issue_dir": "遠端空的 issue 資料夾", "local_files": "driver 狀態與結果檔", "herdr_list": "herdr 清單查詢"}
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
    for r in result["results"]:
        if r["status"] == "failed":
            continue
        left += [f"- {_rel(ln[len('警告：'):], ws)}" for ln in r["output"].splitlines() if ln.startswith("警告：")]
    left += [f"- {names.get(r['kind'], r['kind'])} {_rel(str(r['name']), ws)}：失敗（{_rel(r['output'].strip(), ws)}）" for r in failed]
    lines.append("\n未清理的項目與原因：" if left else "\n未清理的項目：無")
    lines += left
    residual = result.get("residual")
    if residual:
        lines.append("\n關閉後仍存在的 agent 或 pane（需人工處理或由 coordinator 重試）：")
        lines += [f"- {x}" for x in residual]
    elif residual is not None:
        lines.append("\n驗證：本 issue 的 agent 無殘留。")
    lines.append(f"\nlead 與 `i{issue}` tab 由 coordinator 在收到 done 回報後關閉（lead 無法關閉自己）。")
    block = {"phase": "cleanup", "role": "admin", "issue": issue, "pr": pr or None, "head_sha": head_sha,
             "status": "failed" if failed else "ok", "decisions": [],
             "blockers": [f"{r['kind']} {_rel(str(r['name']), ws)} 清理失敗" for r in failed],
             "next": "人工處理未清理項目後關閉 issue" if (failed or result["skipped"]) else "關閉 issue",
             "task_hash": f"cleanup-i{issue}-pr{pr}" if pr else f"cleanup-i{issue}-nopr"}
    return herdr_drive.redact(handoff.render("\n".join(lines), block))


class HerdrListError(RuntimeError):
    pass


def _listing(run, h, kind, key):
    rc, out = run(h + [kind, "list"])
    if rc != 0:
        raise HerdrListError(f"herdr {kind} list 失敗（結束碼 {rc}）：{out.strip()[:120]}")
    try:
        return json.loads(out)["result"][key]
    except (ValueError, KeyError, TypeError):
        raise HerdrListError(f"herdr {kind} list 輸出無法解析：{out.strip()[:120]}") from None


def collect(run, machine=None):
    h = _herdr(machine)
    return _listing(run, h, "agent", "agents"), _listing(run, h, "tab", "tabs")


def _run(cmd, env=None, timeout=120, stdout_only=False):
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
    if stdout_only and proc.returncode == 0:
        return 0, out.strip()
    return proc.returncode, (out + err).strip()


def _json_run(cmd, env=None, timeout=120):
    return _run(cmd, env=env, timeout=timeout, stdout_only=True)


def _step_run(cmd):
    return _run(cmd, timeout=300 if cmd and cmd[0] == "bash" else 120)


def add_retry_cleanup(p, a, comments, env):
    current = next((it for it in p["items"] if it["kind"] == "worktree"), None)
    if not current or not current["command"] or "--issue" not in current["command"]:
        return
    cmd = current["command"]
    if local_branch_gone(a.ws, a.branch, _step_run):
        cmd.append("--allow-empty")
    seen = {a.branch}
    for number in sorted(lead_io.ignored_prs(c["body"] for c in comments), reverse=True):
        fields = "state,headRefName,baseRefName,isCrossRepository"
        rc, out = _run(["gh", "pr", "view", str(number), "-R", a.repo, "--json", fields], env=env, stdout_only=True)
        if rc:
            continue
        old = json.loads(out)
        branch = old.get("headRefName")
        parsed = wtlayout.parse_branch(branch)
        if not parsed or parsed[0] != str(a.issue) or branch in seen or old.get("isCrossRepository"):
            continue
        seen.add(branch)
        if local_branch_gone(a.ws, branch, _step_run):
            continue
        cmd.extend(["--exclude-branch", branch])
        wt = wtlayout.locate(a.ws, branch)
        item = {"kind": "worktree", "id": branch, "name": branch, "command": None}
        if old.get("state") != "CLOSED":
            problems = [f"PR #{number} 狀態為 {old.get('state')}，未確認關閉未合併"]
        else:
            problems = check_closed_unmerged(a.ws, branch, _step_run, base=old.get("baseRefName"))
        if not problems:
            rc, head = _step_run(["git", "-C", wt, "symbolic-ref", "-q", "HEAD"])
            if rc or head.strip() != f"refs/heads/{branch}":
                problems = [f"找不到分支 {branch} 的 worktree"]
        if problems:
            item["blocked"] = f"{wt}：" + "；".join(problems)
        else:
            item["command"] = ["bash", a.prune, a.ws, "--branch", branch, "--closed-unmerged"]
        p["items"].insert(p["items"].index(current), item)
        if a.trust_script and not problems:
            p["items"].insert(p["items"].index(current), {
                "kind": "trust", "id": wt, "name": _rel(wt, a.ws),
                "command": ["python3", a.trust_script, "--path", wt, "--role", "lead", "--ws", a.ws, "--remove", "--apply"]})


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--issue", type=int, required=True)
    ap.add_argument("--pr", type=int, default=0, help="PR 編號；0＝尚無 PR（放棄 issue，需搭配 --closed-unmerged；#243）")
    for a in ("repo", "gh-user", "branch", "prune"):
        ap.add_argument(f"--{a}", required=True)
    ap.add_argument("--ws", required=True, help="工作區路徑（絕對，或相對於目前目錄）")
    for a in ("machine", "ssh-target", "ssh-key", "remote-box", "remote-worktree", "box", "comment-out", "trust-script"):
        ap.add_argument(f"--{a}")
    ap.add_argument("--closed-unmerged", action="store_true",
                    help="PR 已關閉未合併時也清理（本機 tip 須已在遠端、worktree 無未提交內容，否則拒絕；#217）")
    ap.add_argument("--phase", choices=("all", "agents", "rest"), default="all",
                    help="agents＝只關 tab／pane（驗證無殘留，有殘留結束碼 1）；rest＝其餘項目與清理留言；all＝全部（#243）")
    ap.add_argument("--agents-result", help="agents 階段把結果寫到這個檔，rest 階段讀入，合併進同一則清理留言（#243）")
    ap.add_argument("--execute", action="store_true", help="真的清理；預設只 dry-run")
    a = ap.parse_args(argv)
    assigned = os.environ.get("HERDR_TRACKS_ISSUE")
    role = os.environ.get("HERDR_TRACKS_ROLE")
    if a.execute and role != "coordinator" and (assigned or role or os.environ.get("HERDR_TRACKS_AGENT")):
        parsed = wtlayout.parse_branch(a.branch)
        if assigned != str(a.issue) or not parsed or parsed[0] != assigned:
            print(json.dumps({"error": "只能清理負責的 issue，其他 issue 請交由 coordinator 清理"}, ensure_ascii=False))
            return 2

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
    rc, out = _run(["gh", "issue", "view", str(a.issue), "-R", a.repo, "--json", "state,comments"], env=env, stdout_only=True)
    issue = json.loads(out) if rc == 0 else {}
    closed = issue.get("state") == "CLOSED"
    if closed and pr["state"] == "OPEN" and pr.get("baseRefName") and pr.get("headRefOid"):
        try:
            merged = lead_io.target_merge(
                a.repo, pr["baseRefName"], pr["headRefOid"],
                lambda path: _run(["gh", "api", path], env=env, stdout_only=True))
        except lead_io.GhError:
            merged = None
        if merged:
            pr.update(state="MERGED", mergeCommit={"oid": merged})
    closing = a.closed_unmerged and pr["state"] in ("CLOSED", "NONE")
    problems = (check_closed_unmerged(a.ws, a.branch, _step_run, no_pr=pr["state"] == "NONE", base=pr.get("baseRefName"))
                if closing else ())
    gone = closing and local_branch_gone(a.ws, a.branch, _step_run)
    merged_problems = (merge_problems(a.ws, a.branch, pr, lambda c: _run(c, env=env), fast_forward=a.execute)
                       if pr["state"] == "MERGED" and a.phase != "agents" else ())
    if merged_problems:
        merged_problems = missing_src(a.ws) or merged_problems
    try:
        agents, tabs = collect(_json_run, a.machine)
        list_error = ""
    except HerdrListError as e:
        agents, tabs, list_error = [], [], str(e)
    registry = (a.box or os.path.join(a.ws, ".box")) if herdr_space.code_for(a.ws) else None
    try:
        panes = _listing(_json_run, _herdr(a.machine), "pane", "panes") if registry else None
    except HerdrListError:
        panes = None
    files = sorted(os.listdir(a.box)) if a.box and os.path.isdir(a.box) else []
    tmp = os.path.join(a.box, "tmp") if a.box else None
    tmp_files = sorted(os.listdir(tmp)) if tmp and os.path.isdir(tmp) else []
    p = plan(a.issue, pr["state"], agents, tabs, a.ws, a.branch, a.prune, a.machine, a.ssh_target, a.ssh_key,
             a.remote_box, a.box, files, closed, a.remote_worktree, a.trust_script, a.closed_unmerged, problems, phase=a.phase,
             merge_problems=merged_problems, tmp_files=tmp_files, comment_out=a.comment_out, branch_gone=gone, panes=panes)
    if not p["allowed"]:
        print(json.dumps(p, ensure_ascii=False))
        return 1
    if pr["state"] == "MERGED" and a.phase != "agents":
        add_retry_cleanup(p, a, issue.get("comments", []), env)
    result = execute(p, _step_run, dry_run=not a.execute)
    if list_error and a.phase != "rest":
        result["results"].append({"kind": "herdr_list", "id": "herdr", "name": "agent／tab 清單", "status": "failed",
                                  "output": f"{list_error}；無法確認 tab 內有哪些 agent，未關閉任何 tab 或 pane"})
    if a.execute and a.phase == "agents" and a.agents_result:
        with open(a.agents_result, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False)
    if a.execute and a.phase == "rest" and a.agents_result and os.path.exists(a.agents_result):
        try:
            with open(a.agents_result, encoding="utf-8") as f:
                prior = json.load(f)
            result = {"results": prior["results"] + result["results"], "skipped": prior["skipped"] + result["skipped"]}
        except (OSError, ValueError, KeyError, TypeError):
            pass
    if a.execute:
        try:
            live = collect(_json_run, a.machine)[0]
            panes = _listing(_json_run, _herdr(a.machine), "pane", "panes") if registry else None
            result["residual"] = residual_agents(a.issue, live, registry, panes)
        except Exception:  # noqa: BLE001
            result["residual"] = None
    print(json.dumps({"dry_run": not a.execute, **result}, ensure_ascii=False, indent=2))
    if a.execute:
        if a.phase != "agents":
            comment = render_comment(a.issue, a.pr, (pr.get("headRefOid") or "")[:12], result, a.ws)
            if a.comment_out:
                open(a.comment_out, "w", encoding="utf-8").write(comment)
        if a.phase == "agents" and result["residual"] != []:
            return 1
        return 1 if any(r["status"] == "failed" for r in result["results"]) else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
