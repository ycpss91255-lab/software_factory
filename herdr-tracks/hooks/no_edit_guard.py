#!/usr/bin/env python3
"""Claude Code PreToolUse hook：issue、PR 內文與標題及留言建立後不得編輯或刪除（#224）。

寫錯就關閉另開，補充用留言。擋下：
- gh issue／pr edit 只允許標籤、指派、審查者、專案、里程碑與 -R，以及 gh pr edit 的 --base／-B（基底不算內容，#231）；其他旗標（含 --title、--body、--body-file、未知旗標）一律擋下
- gh issue／pr comment 的 --edit-last、--delete-last
- gh api 以 PATCH／PUT／DELETE 打 issues、pulls、comments、reviews，或對 issue／PR／留言本身（…/issues/N、…/comments/ID）
  帶 -f／-F／--input
- gh api graphql 的 update／delete mutation（Issue、IssueComment、PullRequest、PullRequestReview…）
放行：標籤、指派、狀態，以及新增留言與建立 issue／PR。

和 gh_explicit_account.py 不同：這是硬規則，所以 fail-closed。輸入不是合法 JSON、Bash 的指令不是字串、
含 gh 的指令無法解析時一律擋下（結束碼 2）；非 Bash 工具放行。使用者主 session 也適用，不看 HERDR_TRACKS_AGENT。
限制：以指令文字判斷，腳本內部、別名或組出來的 gh 呼叫看不到；真正的保護仍在伺服器端與規則。
本檔只是範本：不會自動安裝，不修改任何設定；安裝方式見 .agents/skills/tdd-workflow/references/hooks.md。"""
import json
import re
import shlex
import sys

ALLOWED_EDIT_FLAGS = {"-R", "--repo", "--add-label", "--remove-label", "--add-assignee", "--remove-assignee",
                      "--add-reviewer", "--remove-reviewer", "--add-project", "--remove-project",
                      "--milestone", "--remove-milestone"}
BASE_FLAGS = {"--base", "-B"}   # 只改 PR 的目標分支，不改內文與標題（#231）；僅 gh pr edit 有
SEPARATORS = {";", "&&", "||", "|", "&", "\n", "(", ")", "`", "$(", ";;"}
CONTENT_PATH = re.compile(r"(?:^|/)(?:issues|pulls|comments|reviews)(?:/|$)")
TARGET_PATH = re.compile(r"(?:^|/)(?:issues|pulls)/\d+$|(?:^|/)(?:issues|pulls)/comments/\d+$|(?:^|/)pulls/\d+/reviews/\d+$")
MUTATION = re.compile(r"\b(?:update|delete)(?:Issue|IssueComment|PullRequest|PullRequestReview|PullRequestReviewComment)\b")
HINT = "（寫錯就關閉另開，補充用留言；標籤、指派、里程碑不在此限）"


def _deny(why):
    return "deny", f"不得編輯或刪除 issue／PR 的內文與標題及留言：{why}{HINT}"


def _tokens(command):
    lex = shlex.shlex(command, posix=True, punctuation_chars=";&|()`\n")
    lex.whitespace = " \t\r"
    lex.whitespace_split = True
    lex.commenters = ""
    return list(lex)


def _method(args):
    for i, a in enumerate(args):
        if a in ("-X", "--method") and i + 1 < len(args):
            return args[i + 1].upper()
        if a.startswith("--method="):
            return a.split("=", 1)[1].upper()
        if a.startswith("-X") and len(a) > 2:
            return a[2:].upper()
    return None


def _check_gh(args):
    if len(args) < 2:
        return "allow", ""
    sub, action, rest = args[0], args[1], args[2:]
    if sub in ("issue", "pr") and action == "edit":
        for t in rest:
            if t.startswith("-"):
                flag = t.split("=", 1)[0]
                if flag in BASE_FLAGS and sub == "pr":
                    continue
                if flag not in ALLOWED_EDIT_FLAGS:
                    return _deny(f"gh {sub} edit 只允許標籤、指派、審查者、專案、里程碑，旗標 {flag} 不在允許清單")
        return "allow", ""
    if sub in ("issue", "pr") and action == "comment":
        if any(t in ("--edit-last", "--delete-last") for t in rest):
            return _deny(f"gh {sub} comment 的 --edit-last／--delete-last")
        return "allow", ""
    if sub == "api":
        text = " ".join(args)
        if "graphql" in args and MUTATION.search(text):
            return _deny("graphql 的 update／delete mutation")
        method = _method(args)
        endpoints = [a for a in args[1:] if not a.startswith("-") and ("/" in a or a == "graphql")]
        path = next((e for e in endpoints if "/" in e), "")
        if method in ("PATCH", "PUT", "DELETE") and CONTENT_PATH.search(path):
            return _deny(f"gh api {method} {path.split('?')[0]}")
        has_body = any(a in ("-f", "-F", "--field", "--raw-field", "--input") or a.startswith(("--field=", "--raw-field=", "--input="))
                       for a in args)
        if has_body and TARGET_PATH.search(path.split("?")[0]):
            return _deny(f"gh api 對 {path.split('?')[0]} 寫入內容")
    return "allow", ""


def decide(command, _depth=0):
    """回傳 (allow|deny, 理由)。含 gh 但無法解析時 fail-closed。"""
    if not re.search(r"\bgh\b", command):
        return "allow", ""
    if _depth > 3:
        return _deny("巢狀 shell 指令過深，無法判斷")
    try:
        toks = _tokens(command)
    except ValueError:
        return _deny("含 gh 的指令無法解析（引號不平衡），視為禁止")
    i = 0
    while i < len(toks):
        t = toks[i]
        if t in ("bash", "sh", "zsh", "dash") or t.endswith(("/bash", "/sh", "/zsh")):
            j = i + 1
            while j < len(toks) and toks[j].startswith("-") and toks[j] not in SEPARATORS:
                if "c" in toks[j].lstrip("-") and j + 1 < len(toks):
                    v, why = decide(toks[j + 1], _depth + 1)
                    if v == "deny":
                        return v, why
                    break
                j += 1
        elif t == "eval":
            v, why = decide(" ".join(toks[i + 1:]), _depth + 1)
            if v == "deny":
                return v, why
        elif t == "gh" or t.endswith("/gh"):
            j = i + 1
            while j < len(toks) and toks[j] not in SEPARATORS:
                j += 1
            v, why = _check_gh(toks[i + 1:j])
            if v == "deny":
                return v, why
        i += 1
    return "allow", ""


def main():
    try:
        data = json.load(sys.stdin)
    except ValueError:
        print("已擋下：hook 收到無法解析的輸入（硬規則 hook 為 fail-closed）", file=sys.stderr)
        return 2
    if not isinstance(data, dict):
        print("已擋下：hook 輸入格式不符（硬規則 hook 為 fail-closed）", file=sys.stderr)
        return 2
    if data.get("tool_name") != "Bash":
        return 0
    cmd = (data.get("tool_input") or {}).get("command") if isinstance(data.get("tool_input"), dict) else None
    if not isinstance(cmd, str):
        print("已擋下：Bash 的指令不是字串，無法判斷（硬規則 hook 為 fail-closed）", file=sys.stderr)
        return 2
    verdict, why = decide(cmd)
    if verdict == "deny":
        print("已擋下：" + why, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
