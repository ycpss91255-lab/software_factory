"""Claude Code agent pane 的 Git 與 GitHub 保護 hook 範本。"""
import json
import os
import re
import sys
from fnmatch import fnmatchcase
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared"))

from policy import _canon_tokens, _split

GIT_VALUE_OPTIONS = {
    "-c", "-C", "--git-dir", "--work-tree", "--namespace",
    "--config-env", "--super-prefix", "--attr-source",
}
PUSH_VALUE_OPTIONS = {"--repo", "--receive-pack", "--exec", "--push-option", "-o"}
API_BODY_OPTIONS = {"--field", "--raw-field", "--input"}
API_WRITE_METHODS = {"PATCH", "PUT", "DELETE", "POST"}
API_VALUE_OPTIONS = {
    "-H", "--header", "-q", "--jq", "-t", "--template",
    "--cache", "--hostname", "-p", "--preview",
}
PROTECTED_ENDPOINT = re.compile(
    r"^/?(?:repos/[^/]+/[^/]+|orgs/[^/]+)/"
    r"(?:rulesets|settings|branches/[^/]+/protection)(?:/|$)"
)


def _git_args(args):
    while args and args[0].startswith("-"):
        args = args[2 if args[0] in GIT_VALUE_OPTIONS else 1:]
    return args


def _push_parts(args):
    flags = []
    positional = []
    explicit_remote = False
    options = iter(args)
    for arg in options:
        if arg == "--":
            positional.extend(options)
            break
        option, equals, _ = arg.partition("=")
        if option in PUSH_VALUE_OPTIONS:
            if not equals:
                next(options, None)
            explicit_remote |= option == "--repo"
        elif arg.startswith("-"):
            flags.append(option)
        else:
            positional.append(arg)
    return flags, positional if explicit_remote else positional[1:]


def _check_push(args):
    flags, refspecs = _push_parts(args)
    if any(
        flag in {"--force", "--force-with-lease"}
        or (not flag.startswith("--") and "f" in flag.split("o", 1)[0])
        for flag in flags
    ) or any(refspec.startswith("+") for refspec in refspecs):
        return "deny", "禁止 force push"
    if set(flags) & {"--all", "--branches", "--mirror"} or ":" in refspecs:
        return "deny", "禁止可能包含主線的批次 push"
    for refspec in refspecs:
        destination = refspec.lstrip("+").rsplit(":", 1)[-1].removeprefix("refs/heads/")
        if any(fnmatchcase(branch, destination) for branch in ("agent", "main")):
            return "deny", "禁止直接 push 到主線"
    return "allow", ""


def _check_api(args):
    options = iter(args)
    for arg in options:
        option, equals, value = arg.partition("=")
        if option in API_BODY_OPTIONS or arg.startswith(("-f", "-F")):
            return "deny", "gh api 只允許唯讀查詢"
        if option in API_VALUE_OPTIONS:
            if not equals:
                next(options, None)
            continue
        if PROTECTED_ENDPOINT.match(arg.split("?", 1)[0]):
            return "deny", "禁止存取 ruleset 與分支保護等設定"
        if option in {"-X", "--method"} and not equals:
            value = next(options, "")
        elif option.startswith("-X") and option != "-X":
            value = arg[2:]
        elif option != "--method":
            continue
        if value.upper() in API_WRITE_METHODS:
            return "deny", "gh api 只允許唯讀查詢"
    return "allow", ""


def decide(command):
    """回傳判定與可顯示的理由。"""
    for segment in _split(command):
        words = _canon_tokens(segment)
        if not words:
            continue
        executable, *args = words
        if executable == "gh" and args[:2] == ["pr", "merge"] and "--admin" in args[2:]:
            return "deny", "禁止使用 --admin 合併"
        if executable == "gh" and args[:1] == ["api"]:
            verdict, reason = _check_api(args[1:])
            if verdict == "deny":
                return verdict, reason
        if os.path.basename(executable) == "git":
            args = _git_args(args)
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
    if not isinstance(tool_input, dict) or not isinstance(tool_input.get("command"), str):
        return 0
    verdict, reason = decide(tool_input["command"])
    if verdict == "deny":
        print(reason, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
