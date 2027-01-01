#!/usr/bin/env python3
import json
import re
import shlex
import sys
from pathlib import Path
from urllib.parse import unquote

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "use"))

LABEL_DENIAL = ("deny", "上報標籤請用 coordinator.py decide。一般標籤只允許單一指令，"
                "例如 gh issue edit 5 --remove-label bug 或 gh pr edit 5 --remove-label docs。"
                "gh api 的方法與路徑請寫固定文字。說明文字請寫進檔案。")
LABEL_LIST = r"[A-Za-z0-9:/-]+(?:,[A-Za-z0-9:/-]+)*"
SIMPLE_REMOVAL = re.compile(
    r"(?:GH_TOKEN=(?:[A-Za-z0-9_.-]+|\$\(gh auth token(?: --user [A-Za-z0-9-]+)?\))[ \t]+)?"
    r"gh[ \t]+(?:issue|pr)[ \t]+edit[ \t]+[0-9]+[ \t]+"
    rf"--remove-label(?:=|[ \t]+)(?P<labels>{LABEL_LIST})"
    rf"(?:[ \t]+--add-label(?:=|[ \t]+){LABEL_LIST})?"
)
ALLOWED_EDIT_FLAGS = {"-R", "--repo", "--add-label", "--remove-label", "--add-assignee", "--remove-assignee",
                      "--add-reviewer", "--remove-reviewer", "--add-project", "--remove-project",
                      "--milestone", "--remove-milestone"}
BASE_FLAGS = {"--base", "-B"}
SEPARATOR = re.compile(r"[()`<>]*[;&|\n][;&|()`<>\n]*|[()`]|\$\(")
UNRESOLVED = re.compile(r"[${}`]")
SUBSTITUTION = re.compile(r"""`[^`]*`|\$\(\([^()]*\)\)|\$\((?:'[^']*'|"(?:\\.|[^"\\])*"|\\.|[^()'"\\])*\)""", re.S)
SUBSTITUTION_START = re.compile(r"\([;&|()`<>\n]*")
LABEL_PATH = re.compile(r"(?:^|/)labels(?:/|$)")
CONTENT_PATH = re.compile(r"(?:^|/)(?:issues|pulls|comments|reviews)(?:/|$)")
TARGET_PATH = re.compile(r"(?:^|/)(?:issues|pulls)/\d+$|(?:^|/)(?:issues|pulls)/comments/\d+$|(?:^|/)pulls/\d+/reviews/\d+$")
MUTATION = re.compile(r"\b(?:update|delete)(?:Issue|IssueComment|PullRequest|PullRequestReview|PullRequestReviewComment)\b")
HINT = "（寫錯就關閉另開，補充用留言；標籤、指派、里程碑不在此限）"


def _deny(why):
    return "deny", f"不得編輯或刪除 issue／PR 的內文與標題及留言：{why}{HINT}"


def _tokens(command):
    command = re.sub(r"""'[^']*'|"(?:\\.|[^"\\])*"|\\.|(?<!\S)\d+(?=[<>])""",
                     lambda m: "" if m[0].isdigit() else m[0], command.replace("\\\n", ""))
    lex = shlex.shlex(command, posix=True, punctuation_chars=";&|()`<>\n")
    lex.whitespace = " \t\r"
    lex.whitespace_split = True
    lex.commenters = ""
    tokens = []
    for token in lex:
        if token in (">", ">>", "<", ">&", "<&", "&>", "&>>", ">|"):
            next(lex, None)
        else:
            tokens.append(token)
    return tokens


def _shell_command(args):
    execute = False
    tokens = iter(args)
    for token in tokens:
        if SEPARATOR.fullmatch(token):
            break
        if token == "--":
            return next(tokens, "") if execute else ""
        if token in ("-o", "+o", "-O", "+O", "--rcfile", "--init-file"):
            next(tokens, None)
        elif token.startswith("--"):
            continue
        elif token.startswith(("-", "+")):
            execute |= token.startswith("-") and "c" in token
        else:
            return token if execute else ""
    return ""


VALUE_FLAGS = (ALLOWED_EDIT_FLAGS - {"--remove-milestone"}) | BASE_FLAGS | {
    "-X", "--method", "-H", "--header", "-q", "--jq", "-t", "--template",
    "-f", "--raw-field", "-F", "--field", "--input", "--hostname", "--cache",
    "-p", "--preview", "--title", "--body", "--body-file", "-b",
}


def _gh_arguments(args):
    words, options = [], []
    tokens = iter(args)
    for token in tokens:
        if token == "--":
            words.extend(tokens)
            break
        if not token.startswith("-"):
            words.append(token)
            continue
        short = re.fullmatch(r"-i*([XHqtfFpRBb])(.*)", token, re.S)
        if short:
            flag = "-" + short[1]
            value = short[2].removeprefix("=") if short[2] else next(tokens, "")
        else:
            flag, equals, value = token.partition("=")
            if not equals and flag in VALUE_FLAGS:
                value = next(tokens, "")
        options.append((flag, value))
    return words, options


def _protected(name):
    from report import ESCALATION_LABELS, LEGACY_LABELS
    return name.strip().casefold() in ESCALATION_LABELS + LEGACY_LABELS


def _api_method(options):
    return next((v.upper() for f, v in reversed(options) if f in ("-X", "--method")), None)


def _unresolved_removal(args, truncated, collapsible):
    words, options = _gh_arguments(args)
    if words[:1] != ["api"]:
        return False
    missing = "$" if truncated else ""
    method = _api_method(options) or missing
    if len(words) < 2 and UNRESOLVED.search(method):
        return not collapsible
    path = words[1] if len(words) > 1 else missing
    if UNRESOLVED.search(path):
        return method in ("DELETE", "PUT") or bool(UNRESOLVED.search(method))
    return bool(UNRESOLVED.search(method) and LABEL_PATH.search(unquote(path.split("?")[0])))


def _opens_substitution(tokens, index):
    return tokens[index] == "`" or (tokens[index - 1].endswith("$")
                                    and bool(SUBSTITUTION_START.fullmatch(tokens[index])))


def _has_unresolved_removal(text):
    previous = None
    while text != previous:
        try:
            tokens = _tokens(text)
        except ValueError:
            return False
        collapsed = SUBSTITUTION.sub("$", text)
        for i, token in enumerate(tokens):
            if token == "gh" or token.endswith("/gh"):
                end = next((j for j in range(i + 1, len(tokens))
                            if SEPARATOR.fullmatch(tokens[j]) or _opens_substitution(tokens, j)), len(tokens))
                opens = end < len(tokens) and _opens_substitution(tokens, end)
                if _unresolved_removal(tokens[i + 1:end], opens and collapsed == text, opens and collapsed != text):
                    return True
        previous, text = text, collapsed
    return False


def _label_removal(command):
    plain = command.replace("\\\n", "").translate(str.maketrans("", "", "'\"\\"))
    text = plain.lower()
    if not re.search(r"\bgh\b", text):
        return False
    if re.search(r"remove-label|removelabels|clearlabels", text):
        return True
    if _has_unresolved_removal(command) or _has_unresolved_removal(plain):
        return True
    return bool(re.search(r"\bapi\b", text)
                and re.search(r"(?:^|[\s/])labels(?=[/?\s;&|)]|$)", unquote(text))
                and re.search(r"(?:-i*x|--method)(?:=|\s+)?(?:delete|put)\b", text))


def _check_label_removal(command):
    match = SIMPLE_REMOVAL.fullmatch(command.strip(" \t"))
    if match and not any(_protected(name) for name in match["labels"].split(",")):
        return "allow", ""
    return LABEL_DENIAL


def _check_gh(args):
    words, options = _gh_arguments(args)
    if len(words) < 2:
        return "allow", ""
    sub, action = words[:2]
    if sub in ("issue", "pr") and action == "edit":
        for flag, _ in options:
            if flag in BASE_FLAGS and sub == "pr":
                continue
            if flag not in ALLOWED_EDIT_FLAGS:
                return _deny(f"gh {sub} edit 只允許標籤、指派、審查者、專案、里程碑，旗標 {flag} 不在允許清單")
        return "allow", ""
    if sub in ("issue", "pr") and action == "comment":
        if any(flag in ("--edit-last", "--delete-last") for flag, _ in options):
            return _deny(f"gh {sub} comment 的 --edit-last／--delete-last")
        return "allow", ""
    if sub == "api":
        text = " ".join(args)
        if "graphql" in args and MUTATION.search(text):
            return _deny("graphql 的 update／delete mutation")
        method = _api_method(options)
        path = unquote(action.split("?")[0])
        if method in ("DELETE", "PUT") and LABEL_PATH.search(path):
            return LABEL_DENIAL
        if method in ("PATCH", "PUT", "DELETE") and CONTENT_PATH.search(path):
            return _deny(f"gh api {method} {path.split('?')[0]}")
        has_body = any(f in ("-f", "-F", "--field", "--raw-field", "--input") for f, _ in options)
        if has_body and TARGET_PATH.search(path.split("?")[0]):
            return _deny(f"gh api 對 {path.split('?')[0]} 寫入內容")
    return "allow", ""


def decide(command, _depth=0):
    if _label_removal(command):
        return _check_label_removal(command)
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
            script = _shell_command(toks[i + 1:])
            if script:
                v, why = decide(script, _depth + 1)
                if v == "deny":
                    return v, why
        elif t == "eval":
            v, why = decide(" ".join(toks[i + 1:]), _depth + 1)
            if v == "deny":
                return v, why
        elif t == "gh" or t.endswith("/gh"):
            j = i + 1
            while j < len(toks) and not SEPARATOR.fullmatch(toks[j]):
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
