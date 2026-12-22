#!/usr/bin/env python3
import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shared"))
import bounded_run  # noqa: E402
import evidence  # noqa: E402

SHA = re.compile(r"^[0-9a-f]{40}$")
PR_URL = re.compile(r"^https://[^/]+/([^/\s]+/[^/\s]+)/pull/(\d+)$")


class Refused(Exception):
    pass


class Failed(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Refused(f"參數不合：{message}；只收 --pr <n> --head <40 位 SHA> --body-file <留言檔>")


def _subprocess_run(argv, env=None):
    p = bounded_run.run(argv, env=env, capture_output=True, text=True)
    return p.returncode, p.stdout, p.stderr


def _pr_number(text):
    if not re.fullmatch(r"[1-9]\d*", text or ""):
        raise argparse.ArgumentTypeError(f"PR 編號必須是正整數：{text!r}")
    return int(text)


def _args(argv):
    ap = _Parser(prog="post_review.py", allow_abbrev=False, add_help=False)
    ap.add_argument("--pr", required=True, type=_pr_number)
    ap.add_argument("--head", required=True)
    ap.add_argument("--body-file", required=True)
    a = ap.parse_args(argv)
    if not SHA.match(a.head):
        raise Refused(f"--head 必須是完整 40 位小寫十六進位 SHA：{a.head!r}")
    if not os.path.isfile(a.body_file) or os.path.getsize(a.body_file) == 0:
        raise Refused(f"留言檔不存在或是空的：{a.body_file}")
    with open(a.body_file, encoding="utf-8") as stream:
        errors = evidence.check_comment(stream.read())
    if errors:
        raise Refused("；".join(errors))
    return a


def _gh(run, env, *args):
    rc, out, err = run(["gh", *args], env=env)
    if rc != 0:
        raise Failed(f"gh {' '.join(args[:2])} 失敗（結束碼 {rc}）：{(err or out).strip()[:300]}")
    return out


def post(argv, run, environ):
    a = _args(argv)
    token = (environ.get("GH_TOKEN") or "").strip()
    if not token:
        raise Refused("環境變數 GH_TOKEN 沒有設定：token 只取 pane 啟動時設定的 GH_TOKEN，不使用 gh 的 active 帳號")
    env = dict(environ, GH_TOKEN=token, GH_PROMPT_DISABLED="1")
    pr = str(a.pr)
    info = json.loads(_gh(run, env, "pr", "view", pr, "--json", "headRefOid,url,state"))
    m = PR_URL.match(info.get("url") or "")
    if not m or m.group(2) != pr:
        raise Failed(f"讀不出 PR #{pr} 的 repo：{info.get('url')!r}")
    repo, head = m.group(1), (info.get("headRefOid") or "").lower()
    if info.get("state") != "OPEN":
        raise Refused(f"PR #{pr} 狀態是 {info.get('state')}，不是 OPEN，不送出 review")
    if head != a.head:
        raise Refused(f"PR #{pr} 的 head 是 {head}，不是審查對象 {a.head}：停止並回報，不沿用先前的結果")
    _gh(run, env, "pr", "review", pr, "-R", repo, "--comment", "--body-file", a.body_file)
    login = _gh(run, env, "api", "user", "--jq", ".login").strip()
    rows = [json.loads(x) for x in _gh(run, env, "api", "--paginate", f"repos/{repo}/pulls/{pr}/reviews", "--jq",
                                        ".[] | {html_url, commit_id, login: .user.login}").splitlines() if x.strip()]
    mine = [r for r in rows if r.get("login") == login]
    if not mine:
        raise Failed(f"已送出 review，但讀不回 {login} 在 PR #{pr} 的 review")
    url, commit = mine[-1].get("html_url"), mine[-1].get("commit_id")
    res = {"status": "posted", "pr": a.pr, "head": a.head, "url": url}
    if commit != a.head:
        return dict(res, status="failed", commit=commit,
                    reason=f"review 已送出，但它的 commit 是 {commit}，不是 {a.head}（送出前 PR 有新的 push）"), 1
    return res, 0


def main(argv=None, run=_subprocess_run, environ=None):
    environ = os.environ if environ is None else environ
    try:
        res, rc = post(sys.argv[1:] if argv is None else argv, run, environ)
    except Refused as e:
        res, rc = {"status": "refused", "reason": str(e)}, 2
    except (Failed, ValueError, bounded_run.CommandTimeout) as e:
        res, rc = {"status": "failed", "reason": str(e)}, 1
    token = (environ.get("GH_TOKEN") or "").strip()
    text = json.dumps(res, ensure_ascii=False)
    print(text.replace(token, "<REDACTED>") if token else text)
    if res.get("url"):
        print(res["url"])
    return rc


if __name__ == "__main__":
    sys.exit(main())
