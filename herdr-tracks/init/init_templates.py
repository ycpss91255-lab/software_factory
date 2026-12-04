#!/usr/bin/env python3
"""init 在「目標 repo」建立 issue 與 PR 模板（#228）。模板來源是 skills/tdd-workflow-init/templates/github/（YAML issue forms 三種、
config.yml、pull_request_template.md），目標是 <ws>/src 這個 repo 的 .github/。

規則：
  - 預設唯讀（dry-run）：只列出每個檔的狀態，不寫任何東西。--apply 才寫入（等於使用者同意）。
  - 只寫缺少的檔；已存在的檔絕不覆蓋，內容不同就列出差異（diff），由使用者決定要不要合併。
  - 不改預設分支：目標目前在預設分支時，另建一個 worktree 與分支（預設 chore/herdr-tracks-templates，
    位於 <ws>/worktree/init/<slug>/；沒有 issue，第一層用用途名 init，#238）再寫入；目前已在工作分支時就地寫入。--branch 指到預設分支一律拒絕。
  - 不 commit、不 push、不開 PR：寫完只印出下一步，由使用者（或 builder）以 PR 提交。
  - 不碰 org 或 software_factory 的設定；這份模板只是 skill 的交付物。

用法：init_templates.py --target <repo 目錄（通常是 <ws>/src）> [--apply] [--branch 名稱]
                        [--templates 來源目錄] [--base 預設分支] [--json]
結束碼：0 成功（含 dry-run）；2 錯誤（不是 git repo、拒絕寫入預設分支、分支已存在…），錯誤寫 stderr。
"""
import argparse
import difflib
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # python -I 不含腳本目錄
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shared"))  # 共用程式（#287）
import wtlayout  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_TEMPLATES = os.path.join(HERE, "..", "skills", "tdd-workflow-init", "templates", "github")
DEFAULT_BRANCH_NAME = "chore/herdr-tracks-templates"


class InitError(Exception):
    pass


def _git(repo, *args, check=True):
    p = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True)
    if check and p.returncode != 0:
        raise InitError(f"git {' '.join(args[:2])} 失敗：{(p.stderr or p.stdout).strip()[:200]}")
    return p.returncode, p.stdout.strip()


def default_branch(repo, base=None):
    if base:
        return base
    rc, out = _git(repo, "symbolic-ref", "--short", "refs/remotes/origin/HEAD", check=False)
    if rc != 0 or not out:
        raise InitError("無法判定預設分支：請用 --base 指定，或在目標執行 git remote set-head origin -a")
    return out.split("/", 1)[1] if "/" in out else out


def template_files(src):
    out = []
    for root, _, names in os.walk(src):
        for n in names:
            out.append(os.path.relpath(os.path.join(root, n), src).replace(os.sep, "/"))
    return sorted(out)


def classify(src, dest_root):
    """回傳每個範本檔的狀態：missing（缺少）、identical（相同）、differs（不同，附 diff）。不寫入。"""
    items = []
    for rel in template_files(src):
        with open(os.path.join(src, rel), encoding="utf-8") as f:
            want = f.read()
        dest = os.path.join(dest_root, ".github", rel)
        if not os.path.exists(dest):
            items.append({"path": rel, "status": "missing"})
            continue
        with open(dest, encoding="utf-8", errors="replace") as f:
            have = f.read()
        if have == want:
            items.append({"path": rel, "status": "identical"})
        else:
            diff = "".join(difflib.unified_diff(have.splitlines(True), want.splitlines(True),
                                                f"目標的 {rel}", f"範本的 {rel}"))
            items.append({"path": rel, "status": "differs", "diff": diff})
    return items


def _write_missing(src, dest_root, items):
    for it in items:
        if it["status"] != "missing":
            continue
        dest = os.path.join(dest_root, ".github", it["path"])
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(os.path.join(src, it["path"]), encoding="utf-8") as f, open(dest, "x", encoding="utf-8") as out:
            out.write(f.read())   # "x"：檔案已存在就失敗，絕不覆蓋
        it["status"] = "created"


def next_steps(wt, branch):
    return (f"下一步（本工具不 commit、不 push）：在 {wt} 檢查 .github 的變更；git add .github；用 skills/tdd-workflow/templates 的 commit 範本 commit；"
            f"以 builder 帳號用 credential helper 形式 push 分支 {branch}；先跑 gates/body_lint.py pr <描述檔>，再開 PR（Closes 對應的 issue）。"
            "不要直接改預設分支。")


def run(target, apply=False, branch=None, templates=None, base=None):
    target = os.path.abspath(target)
    rc, _ = _git(target, "rev-parse", "--git-dir", check=False)
    if rc != 0:
        raise InitError(f"{target} 不是 git repo")
    src = os.path.abspath(templates or DEFAULT_TEMPLATES)
    if not os.path.isdir(src):
        raise InitError(f"找不到範本來源：{src}")
    default = default_branch(target, base)
    _, current = _git(target, "symbolic-ref", "--short", "-q", "HEAD", check=False)
    name = branch or DEFAULT_BRANCH_NAME
    if apply and name == default:
        raise InitError(f"拒絕寫入預設分支 {default}：模板要以 PR 提交，請用別的 --branch")
    plan = {"applied": False, "target": target, "default_branch": default, "branch": current or name,
            "worktree": None, "files": classify(src, target)}
    if not apply:
        return plan
    if current and current != default:   # 已在工作分支：就地寫入
        plan["branch"], plan["worktree"] = current, target
    else:
        if _git(target, "show-ref", "--verify", "--quiet", f"refs/heads/{name}", check=False)[0] == 0:
            raise InitError(f"分支 {name} 已存在，不重用；請換一個 --branch 或先處理舊分支")
        try:
            wt = wtlayout.new_path(os.path.abspath(os.path.dirname(target)), name, issue="init")
        except ValueError as e:
            raise InitError(str(e))
        if os.path.exists(wt):
            raise InitError(f"{wt} 已存在，不覆蓋")
        os.makedirs(os.path.dirname(wt), exist_ok=True)
        _git(target, "worktree", "add", "-q", "-b", name, wt, default)
        plan["branch"], plan["worktree"] = name, wt
        plan["files"] = classify(src, wt)
    _write_missing(src, plan["worktree"], plan["files"])
    plan["applied"] = True
    plan["next_steps"] = next_steps(plan["worktree"], plan["branch"])
    return plan


ICON = {"missing": "+", "created": "+", "identical": "=", "differs": "!"}
LABEL = {"missing": "缺少（--apply 才會建立）", "created": "已建立", "identical": "已存在且相同，略過",
         "differs": "已存在但內容不同，不覆蓋（差異如下）"}


def render(plan):
    lines = [f"目標：{plan['target']}（預設分支 {plan['default_branch']}）"]
    for it in plan["files"]:
        lines.append(f"{ICON[it['status']]} .github/{it['path']}  {LABEL[it['status']]}")
        if it.get("diff"):
            lines.append(it["diff"].rstrip("\n"))
    if plan["applied"]:
        lines.append(f"寫入位置：{plan['worktree']}（分支 {plan['branch']}）")
        lines.append(plan["next_steps"])
    else:
        lines.append("這是 dry-run，沒有寫入任何東西。同意後加 --apply；會在另一個 worktree 與分支寫入，不動預設分支。")
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--target", required=True, help="目標 repo 目錄（通常是 <ws>/src）")
    ap.add_argument("--apply", action="store_true", help="同意寫入（預設只 dry-run）")
    ap.add_argument("--branch", help=f"工作分支名稱（預設 {DEFAULT_BRANCH_NAME}）")
    ap.add_argument("--templates", help="範本來源目錄（預設 skills/tdd-workflow-init/templates/github）")
    ap.add_argument("--base", help="預設分支（預設取 origin/HEAD）")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    try:
        plan = run(a.target, a.apply, a.branch, a.templates, a.base)
    except InitError as e:
        print(f"init_templates：{e}", file=sys.stderr)
        return 2
    print(json.dumps(plan, ensure_ascii=False) if a.json else render(plan))
    return 0


if __name__ == "__main__":
    sys.exit(main())
