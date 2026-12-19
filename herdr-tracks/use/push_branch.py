#!/usr/bin/env python3
__doc__ = """builder 推送自己的 feature 分支（#295）：固定參數，政策只放行這支，builder 不自己拼 credential helper。

用法：python3 -I herdr-tracks/use/push_branch.py --config <設定檔> --worktree <該 issue 的 worktree>

  - 分支取自 worktree 的 HEAD（不收分支參數）；只推 (feat|fix|docs|chore|test|refactor)/<n>-<slug>，
    拒絕 agent、main、master、設定檔 [workspace] default_branch 與 origin/HEAD 指向的預設分支，detached HEAD 也拒絕
  - 一律 git push origin refs/heads/<分支>:refs/heads/<分支>：沒有 force、+refspec、刪除、--mirror、--all、--tags
  - origin 的 push URL 必須是設定檔 [forge] 的 https://<host>/<repo>（可含 .git），不得夾帶帳號或 token
  - 帳號取自設定檔 [forge.accounts] builder；token 以 gh auth token --user <帳號> 取得，只放在 git 子行程的環境變數，
    由行程內 credential helper 讀取：不寫入檔案、不出現在參數與輸出、不改全域 git 設定、不切換 gh 的 active 帳號
  - 參數只收 --config 與 --worktree，不接受縮寫與其他參數

結束碼：0＝已推送、1＝git 推送失敗、2＝拒絕（參數、分支、remote 或帳號不符）。stdout 第一行是 JSON 結果。
"""
import argparse
import json
import os
import re
import sys
import tomllib

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shared"))
import bounded_run  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import roles  # noqa: E402

BRANCH = re.compile(r"^(?:feat|fix|docs|chore|test|refactor)/\d+-[a-z0-9]+(?:[._-][a-z0-9]+)*$")
PROTECTED = ("agent", "main", "master")
TOKEN_VAR = "HERDR_TRACKS_PUSH_TOKEN"
HELPER = f'!f() {{ echo username=x-access-token; echo "password=${TOKEN_VAR}"; }}; f'
_DROP = re.compile(r"^(?:GIT_TRACE\w*|GIT_CURL_VERBOSE|GIT_CONFIG\w*|GIT_ASKPASS|SSH_ASKPASS|GH_TOKEN|GITHUB_TOKEN|"
                   r"GH_ENTERPRISE_TOKEN|GITHUB_ENTERPRISE_TOKEN|" + TOKEN_VAR + r")$")
_TOKEN_LIKE = re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{8,}|github_pat_[A-Za-z0-9_]{8,})")


class Refused(Exception):
    pass


def _subprocess_run(argv, cwd=None, env=None):
    p = bounded_run.run(argv, cwd=cwd, env=env, capture_output=True, text=True)
    return p.returncode, p.stdout, p.stderr


def _clean_env(environ):
    return {k: v for k, v in environ.items() if not _DROP.match(k)}


def _redact(text, token):
    if token:
        text = text.replace(token, "<REDACTED>")
    return _TOKEN_LIKE.sub("<REDACTED>", text)


def _git(run, wt, env, *args):
    rc, out, _ = run(["git", "-C", wt, *args], env=env)
    return rc, out.strip()


def check_branch(branch, cfg, origin_head):
    if not branch:
        raise Refused("worktree 的 HEAD 不在任何分支上（detached HEAD），不推送")
    default = ((cfg.get("workspace") or {}).get("default_branch") or "").strip()
    protected = set(PROTECTED) | {default} | {origin_head.split("/", 1)[1] if origin_head.startswith("origin/") else ""}
    if branch in protected - {""}:
        raise Refused(f"不得推送預設分支或 agent／main：{branch}；一律經 feature branch 與 PR")
    if not BRANCH.match(branch) or branch.endswith(".lock"):
        raise Refused(f"分支名 {branch} 不符 (feat|fix|docs|chore|test|refactor)/<n>-<slug>（slug 為小寫英數，以 - . _ 分隔），不推送")


def check_url(url, cfg):
    forge = cfg.get("forge") or {}
    host, repo = forge.get("host"), forge.get("repo")
    if not host or not repo:
        raise Refused("設定檔缺少 [forge] host 或 repo，無法確認 origin")
    if (url or "").lower() not in (f"https://{host}/{repo}".lower(), f"https://{host}/{repo}.git".lower()):
        raise Refused(f"origin 的 push URL 必須是 https://{host}/{repo}(.git)，不得夾帶帳號或 token；目前不符，不推送")


def push(cfg, wt, run, environ):
    accounts = roles.resolve_accounts(cfg)
    acct = accounts.get("builder")
    if not acct:
        raise Refused("設定檔 [forge.accounts] 沒有 builder 帳號，不推送")
    base_env = _clean_env(environ)
    rc, branch = _git(run, wt, base_env, "symbolic-ref", "--short", "-q", "HEAD")
    rc_o, origin_head = _git(run, wt, base_env, "symbolic-ref", "--short", "-q", "refs/remotes/origin/HEAD")
    check_branch(branch if rc == 0 else "", cfg, origin_head if rc_o == 0 else "")
    rc, url = _git(run, wt, base_env, "remote", "get-url", "--push", "origin")
    if rc != 0:
        raise Refused("worktree 沒有 origin remote，不推送")
    check_url(url, cfg)
    rc, token, _ = run(["gh", "auth", "token", "--user", acct], env=base_env)
    token = (token or "").strip()
    if rc != 0 or not token:
        raise Refused(f"取不到 builder 帳號 {acct} 的 token（gh auth token --user {acct}），請 owner 確認該帳號已登入 gh")
    env = {**base_env, TOKEN_VAR: token, "GIT_TERMINAL_PROMPT": "0"}
    ref = f"refs/heads/{branch}"
    argv = ["git", "-C", wt, "-c", "credential.helper=", "-c", f"credential.helper={HELPER}",
            "push", "origin", f"{ref}:{ref}"]
    rc, out, err = run(argv, env=env)
    return rc, branch, acct, _redact(out or "", token), _redact(err or "", token)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        print(json.dumps({"status": "refused", "reason": f"參數不符：{message}；只收 --config 與 --worktree"}, ensure_ascii=False))
        sys.exit(2)


def main(argv=None, run=None, environ=None):
    ap = _Parser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter, allow_abbrev=False)
    ap.add_argument("--config", required=True)
    ap.add_argument("--worktree", required=True)
    a = ap.parse_args(argv)
    run = run or _subprocess_run
    environ = dict(os.environ if environ is None else environ)
    try:
        with open(a.config, "rb") as f:
            cfg = tomllib.load(f)
        rc, branch, acct, out, err = push(cfg, os.path.abspath(a.worktree), run, environ)
    except bounded_run.CommandTimeout as e:
        print(json.dumps({"status": "failed", "reason": str(e)}, ensure_ascii=False))
        return 1
    except (OSError, ValueError, tomllib.TOMLDecodeError, Refused) as e:
        print(json.dumps({"status": "refused", "reason": str(e)}, ensure_ascii=False))
        return 2
    status = "pushed" if rc == 0 else "failed"
    print(json.dumps({"status": status, "branch": branch, "account": acct}, ensure_ascii=False))
    if out.strip():
        print(out.rstrip())
    if err.strip():
        print(err.rstrip(), file=sys.stderr)
    return 0 if rc == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
