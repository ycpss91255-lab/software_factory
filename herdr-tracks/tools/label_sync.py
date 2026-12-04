#!/usr/bin/env python3
"""補建缺少的 label（#237）：把 base 的標籤定義（描述、顏色）複製到目標 repo 缺少的同名標籤。

規則：
  - 預設唯讀（dry-run）：只列出會建立哪些標籤；--apply 才真的建立。
  - 只新增：只執行 `gh label list` 與 `gh label create`，永不使用 --force，目標已有的同名標籤一律不碰（包含描述不同者）。
  - 描述與顏色取自來源 repo（預設 base），不自行改寫；來源沒有的標籤不自行發明，列為 missing_in_base。
  - gh 以指定帳號執行：token 只放子行程環境變數，不用 `gh auth switch`，不進 argv。

用法：label_sync.py --source <org/base> --target <org/software_factory> --user <帳號> [--names a,b,...] [--apply]
結束碼：0 成功（含 dry-run）；2 有標籤建立失敗或來源缺少標籤。
"""
import argparse
import json
import os
import subprocess
import sys

REQUIRED = ("needs-decision", "needs-info", "ready-for-human", "needs-triage", "wontfix")
_ALLOWED = (("gh", "label", "list"), ("gh", "label", "create"), ("gh", "auth", "token"))


def _run(cmd, env=None):
    e = dict(os.environ)
    e.update(env or {})
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", env=e)
    return p.returncode, (p.stdout if p.returncode == 0 else (p.stderr or p.stdout))


def _labels(gh, repo):
    rc, out = gh("label", "list", "-R", repo, "--limit", "200", "--json", "name,description,color")
    if rc != 0:
        raise RuntimeError(f"gh label list 失敗（{repo}）：{out.strip()[:200]}")
    return json.loads(out or "[]")


def sync(source, target, run=None, user=None, names=REQUIRED, apply=False):
    """回傳 {create, exists, missing_in_base, failed, applied}；create 是（將）建立的標籤定義。"""
    run = run or _run
    env = {}
    if user:
        rc, tok = run(["gh", "auth", "token", "--user", user])
        if rc != 0:
            raise RuntimeError(f"取不到帳號 {user} 的 token")
        env["GH_TOKEN"] = tok.strip()

    def gh(*args):
        if ("gh", *args[:2]) not in _ALLOWED or "--force" in args:
            raise RuntimeError(f"label_sync 只允許 gh label list／create（不含 --force）：{args[:2]}")
        return run(["gh", *args], env=env)

    have = {x["name"] for x in _labels(gh, target)}
    base = {x["name"]: x for x in _labels(gh, source)}
    res = {"create": [], "exists": [], "missing_in_base": [], "failed": [], "applied": bool(apply)}
    for n in names:
        if n in have:
            res["exists"].append(n)
        elif n not in base:
            res["missing_in_base"].append(n)
        else:
            res["create"].append({"name": n, "description": base[n].get("description") or "", "color": base[n].get("color") or ""})
    if apply:
        for d in res["create"]:
            rc, out = gh("label", "create", d["name"], "-R", target, "--description", d["description"], "--color", d["color"])
            if rc != 0:
                res["failed"].append({"name": d["name"], "error": out.strip()[:200]})
    return res


def main(argv=None, run=None):
    ap = argparse.ArgumentParser(description="補建缺少的 label（只新增，預設 dry-run）")
    ap.add_argument("--source", required=True)
    ap.add_argument("--target", required=True)
    ap.add_argument("--user", help="執行 gh 的帳號（需有目標 repo 的 admin 權限）")
    ap.add_argument("--names", default=",".join(REQUIRED))
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args(argv)
    try:
        res = sync(a.source, a.target, run=run, user=a.user, names=tuple(x for x in a.names.split(",") if x), apply=a.apply)
    except (RuntimeError, ValueError) as e:
        print(json.dumps({"error": str(e)}, ensure_ascii=False), file=sys.stderr)
        return 2
    print(json.dumps(res, ensure_ascii=False))
    return 2 if res["failed"] or res["missing_in_base"] else 0


if __name__ == "__main__":
    sys.exit(main())
