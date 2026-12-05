#!/usr/bin/env python3
"""Claude Code PreToolUse 的 Git 與 GitHub 保護範本。"""
from fnmatch import fnmatchcase
import json
import os
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared"))
from policy import _canon_tokens, _split

GIT_VALUE_OPTIONS = {
    "-c", "-C", "--git-dir", "--work-tree", "--namespace",
    "--config-env", "--super-prefix", "--attr-source",
}
PUSH_VALUE_OPTIONS = {"--repo", "--receive-pack", "--exec", "--push-option", "-o"}
API_VALUE_OPTIONS = {
    "-H", "--header", "-q", "--jq", "-t", "--template",
    "--cache", "--hostname", "-p", "--preview",
}
PROTECTED_API_PATH = re.compile(
    r"^/?(?:repos/[^/]+/[^/]+|orgs/[^/]+)/"
    r"(?:rulesets|settings|branches/[^/]+/protection)(?:/|$)"
)


def _git_args(args):
    while args and args[0].startswith("-"):
        args = args[2 if args[0] in GIT_VALUE_OPTIONS else 1:]
    return args


def _check_push(args):
    positional = []
    explicit_remote = False
    options = iter(args)
    for arg in options:
        if arg == "--":
            positional.extend(options)
            break
        flag, equals, _ = arg.partition("=")
        if flag in PUSH_VALUE_OPTIONS:
            if not equals:
                next(options, None)
            explicit_remote |= flag == "--repo"
        elif flag in {"--force", "--force-with-lease", "--force-if-includes"} or (
            flag.startswith("-") and not flag.startswith("--") and "f" in flag.split("o", 1)[0]
        ):
            return "deny", "禁止強制推送"
        elif flag in {"--all", "--branches", "--mirror"}:
            return "deny", "禁止可能包含主線的批次推送"
        elif not arg.startswith("-"):
            positional.append(arg)

    refspecs = iter(positional if explicit_remote else positional[1:])
    for refspec in refspecs:
        if refspec == "tag":
            next(refspecs, None)
            continue
        if refspec.startswith("+"):
            return "deny", "禁止強制推送"
        if refspec == ":":
            return "deny", "禁止可能包含主線的批次推送"
        destination = refspec.rsplit(":", 1)[-1]
        if destination.startswith("refs/heads/"):
            destination = destination.removeprefix("refs/heads/")
        else:
            destination = destination.removeprefix("heads/")
        if any(fnmatchcase(branch, destination) for branch in ("agent", "main")):
            return "deny", "禁止直接推送到主線"
    return "allow", ""


def _check_api(args):
    options = iter(args)
    for arg in options:
        flag, equals, value = arg.partition("=")
        if flag in API_VALUE_OPTIONS:
            if not equals:
                next(options, None)
            continue
        if flag in {"--field", "--raw-field", "--input"} or arg.startswith(("-f", "-F")):
            return "deny", "gh api 只允許唯讀查詢"
        if PROTECTED_API_PATH.match(arg.split("?", 1)[0]):
            return "deny", "禁止存取 ruleset、分支保護或設定端點"
        if flag in {"-X", "--method"}:
            method = value if equals else next(options, "")
        elif flag.startswith("-X"):
            method = flag[2:]
        else:
            continue
        if method.upper() in {"PATCH", "PUT", "DELETE", "POST"}:
            return "deny", "gh api 只允許唯讀查詢"
    return "allow", ""


def decide(command):
    """回傳 (allow 或 deny, 不含指令內容的理由)。"""
    for segment in _split(command):
        words = _canon_tokens(segment)
        if not words:
            continue
        if words[0] == "gh" and words[1:3] == ["pr", "merge"]:
            if any(word.partition("=")[0] == "--admin" for word in words[3:]):
                return "deny", "禁止使用 --admin 合併 PR"
        if words[0] == "gh" and words[1:2] == ["api"]:
            verdict, reason = _check_api(words[2:])
            if verdict == "deny":
                return verdict, reason
        if os.path.basename(words[0]) == "git":
            args = _git_args(words[1:])
            if args[:1] == ["push"]:
                verdict, reason = _check_push(args[1:])
                if verdict == "deny":
                    return verdict, reason
    return "allow", ""


def main():
    if os.environ.get("HERDR_TRACKS_AGENT") != "1":
        return 0
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return 0
    if not isinstance(data, dict) or data.get("tool_name") != "Bash":
        return 0
    tool_input = data.get("tool_input")
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    if not isinstance(command, str):
        return 0
    verdict, reason = decide(command)
    if verdict == "deny":
        print("已擋下：" + reason, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
