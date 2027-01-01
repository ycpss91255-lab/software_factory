#!/usr/bin/env python3
import argparse
import json
import os
import re
import sys
import tomllib

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shared"))
import bounded_run  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "gates"))
import body_lint  # noqa: E402
import pr_gates  # noqa: E402
import push_branch  # noqa: E402

PR_URL = re.compile(r"https://\S+/pull/\d+")
TITLE_MAX = 256
BRANCH_LABELS = {"feat": "enhancement", "fix": "bug", "docs": "documentation"}


class Refused(Exception):
    pass


class Failed(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Refused(f"參數不合：{message}；只收 --config <設定檔> --worktree <worktree> --title-file <標題檔> --body-file <描述檔>")


def _subprocess_run(argv, env=None):
    p = bounded_run.run(argv, env=env, capture_output=True, text=True)
    return p.returncode, p.stdout, p.stderr


def _args(argv):
    ap = _Parser(prog="open_pr.py", allow_abbrev=False, add_help=False)
    for name in ("--config", "--worktree", "--title-file", "--body-file"):
        ap.add_argument(name, required=True)
    return ap.parse_args(argv)


def _read(path, what):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError as e:
        raise Refused(f"讀不到{what}：{path}（{e.strerror}）") from e


def _title(path):
    lines = [x for x in _read(path, "標題檔").splitlines() if x.strip()]
    if len(lines) != 1:
        raise Refused(f"標題檔必須恰好一行非空的標題（目前 {len(lines)} 行）：{path}")
    title = lines[0].strip()
    if len(title) > TITLE_MAX:
        raise Refused(f"標題超過 {TITLE_MAX} 字：{path}")
    return title


def _config(path):
    try:
        with open(path, "rb") as f:
            return tomllib.load(f)
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise Refused(f"讀不到設定檔 {path}：{e}") from e


def _git(run, wt, env, *args):
    rc, out, _ = run(["git", "-C", wt, *args], env=env)
    return (out or "").strip() if rc == 0 else ""


def _gh(run, env, *args):
    rc, out, err = run(["gh", *args], env=env)
    if rc != 0:
        raise Failed(f"gh {' '.join(args[:2])} 失敗（結束碼 {rc}）：{(err or out).strip()[:300]}")
    return out or ""


def _precheck(run, wt, env, base, body, cfg):
    def records(*args):
        rc, out, err = run(["git", "-C", wt, *args], env=env)
        if rc:
            raise Refused(f"無法讀取本機分支歷史：{err.strip()}")
        return out.removesuffix("\0").split("\0") if out else []

    ref = f"refs/remotes/origin/{base}"
    fields = iter(records("log", "--reverse", "--topo-order", "-z", "--format=%H%x00%P%x00%s%x00%b",
                          f"{ref}..HEAD", "--"))
    commits = [{"sha": sha, "parents": parents.split(), "subject": subject, "body": message}
               for sha, parents, subject, message in zip(fields, fields, fields, fields, strict=True)]
    paths = records("diff", "--name-only", "--no-renames", "-z", f"{ref}...HEAD", "--")
    pr = {"body": body, "commits": commits, "files": [{"path": path} for path in paths]}
    errors = body_lint.check_pr(body)
    checks = [pr_gates.gate_description_format(pr), pr_gates.gate_description_shas(pr), pr_gates.gate_table(pr)]
    if pr_gates.code_files(pr, cfg) or "red" in pr_gates._kinds(pr):
        checks.append(pr_gates.gate_chain(pr, cfg))
    for check in checks:
        if check["status"] == "fail":
            errors.append(check["detail"])
            if check["name"] == "description_shas":
                errors.append("若為決策編號，請補上 coordinator- 或 lead- 前綴")
    if errors:
        raise Refused("PR 描述預檢失敗：" + "；".join(errors) + "（描述建立後不得編輯，修正後再執行）")


def open_pr(argv, run, environ):
    a = _args(argv)
    title = _title(a.title_file)
    body = _read(a.body_file, "描述檔")
    token = (environ.get("GH_TOKEN") or "").strip()
    if not token:
        raise Refused("環境變數 GH_TOKEN 沒有設定：token 只取 pane 啟動時設定的 GH_TOKEN，不使用 gh 的 active 帳號")
    cfg = _config(a.config)
    repo = ((cfg.get("forge") or {}).get("repo") or "").strip()
    if not repo:
        raise Refused("設定檔缺少 [forge] repo，不開 PR")
    wt = os.path.abspath(a.worktree)
    git_env = push_branch._clean_env(environ)
    branch = _git(run, wt, git_env, "symbolic-ref", "--short", "-q", "HEAD")
    origin_head = _git(run, wt, git_env, "symbolic-ref", "--short", "-q", "refs/remotes/origin/HEAD")
    try:
        push_branch.check_branch(branch, cfg, origin_head)
        for options in ((), ("--push",)):
            urls = _git(run, wt, git_env, "remote", "get-url", *options, "--all", "origin")
            for url in urls.splitlines() or [""]:
                push_branch.check_url(url, cfg)
    except push_branch.Refused as e:
        raise Refused(str(e).replace("不推送", "不開 PR")) from e
    base = ((cfg.get("workspace") or {}).get("default_branch") or "").strip()
    if not base and origin_head.startswith("origin/"):
        base = origin_head.split("/", 1)[1]
    if not base:
        raise Refused("查不到 base：設定檔沒有 [workspace] default_branch，worktree 也沒有 origin/HEAD")
    env = dict(environ, GH_TOKEN=token, GH_PROMPT_DISABLED="1")
    found = json.loads(_gh(run, env, "pr", "list", "-R", repo, "--head", branch, "--state", "open",
                           "--json", "url,isCrossRepository") or "[]")
    if any(pr.get("isCrossRepository") for pr in found):
        raise Refused("同名分支有跨倉庫 PR，拒絕使用 fork")
    if found:
        return {"status": "exists", "repo": repo, "base": base, "head": branch, "url": found[0].get("url"),
                "reason": "這個分支已有開啟中的 PR，不重開；描述檔沒有送出"}, 0
    _precheck(run, wt, git_env, base, body, {"test": cfg.get("test", {})})
    kind, suffix = branch.split("/", 1)
    label = BRANCH_LABELS.get(kind)
    if not label:
        issue = suffix.split("-", 1)[0]
        data = json.loads(_gh(run, env, "issue", "view", issue, "-R", repo, "--json", "labels"))
        label = next((item["name"] for item in data.get("labels", []) if item.get("name")), None)
        if not label:
            raise Refused(f"分支類型 {kind} 無對應標籤，issue #{issue} 也沒有標籤，不開 PR")
    out = _gh(run, env, "pr", "create", "-R", repo, "--base", base, "--head", branch, "--title", title,
              "--body-file", a.body_file, "--label", label)
    urls = PR_URL.findall(out)
    if not urls:
        raise Failed(f"gh pr create 沒有回傳 PR 網址：{out.strip()[:300]}")
    return {"status": "created", "repo": repo, "base": base, "head": branch, "url": urls[-1]}, 0


def main(argv=None, run=_subprocess_run, environ=None):
    environ = os.environ if environ is None else environ
    try:
        res, rc = open_pr(sys.argv[1:] if argv is None else argv, run, environ)
    except Refused as e:
        res, rc = {"status": "refused", "reason": str(e)}, 2
    except (Failed, ValueError, bounded_run.CommandTimeout) as e:
        res, rc = {"status": "failed", "reason": str(e)}, 1
    token = (environ.get("GH_TOKEN") or "").strip()
    text = json.dumps(res, ensure_ascii=False)
    print(push_branch._redact(text, token))
    if res.get("url"):
        print(res["url"])
    return rc


if __name__ == "__main__":
    sys.exit(main())
