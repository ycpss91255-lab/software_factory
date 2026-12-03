#!/usr/bin/env python3
"""Claude Code Bash hook for protected repository operations."""
import json
import os
import re
import shlex
import sys

from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from policy import _split

PROTECTED_ENDPOINT = re.compile(
    r"(?:^|/)(?:repos/[^/]+/[^/]+|orgs/[^/]+)/"
    r"(?:rulesets|settings|branches/[^/]+/protection)(?:/|$)"
)
TOKEN_ASSIGNMENT = re.compile(r"^GH_TOKEN=\$\(gh auth token --user [^()\n]+\)\s+")


def decide(command):
    """Return a verdict and a fixed reason that does not echo the input."""
    for segment in _split(command):
        try:
            words = tuple(shlex.split(TOKEN_ASSIGNMENT.sub("", segment)))
        except ValueError:
            continue
        if words[:1] == ("gh",):
            args = words[1:]
            while args:
                option, separator, _ = args[0].partition("=")
                if option not in {"-R", "--repo"}:
                    break
                args = args[1 if separator else 2:]
            words = ("gh", *args)
        if words[:3] == ("gh", "pr", "merge") and "--admin" in words[3:]:
            return "deny", "禁止使用 --admin 合併"
        if words[:1] == ("git",):
            args = words[1:]
            while args and args[0].startswith("-"):
                if args[0] in {
                    "-c", "-C", "--git-dir", "--work-tree", "--namespace",
                    "--config-env", "--super-prefix", "--attr-source",
                }:
                    args = args[2:]
                else:
                    args = args[1:]
            if args[:1] == ("push",):
                if any(arg in {"--all", "--branches", "--mirror"} for arg in args[1:]):
                    return "deny", "禁止可能包含主線的批次 push"
                positional = []
                explicit_remote = False
                push_args = iter(args[1:])
                for arg in push_args:
                    option, separator, _ = arg.partition("=")
                    if option == "--repo":
                        explicit_remote = True
                        if not separator:
                            next(push_args, None)
                    elif not arg.startswith("-"):
                        positional.append(arg)
                refspecs = positional if explicit_remote else positional[1:]
                if any(
                    arg.split("=", 1)[0] in {"--force", "--force-with-lease"}
                    or (arg.startswith("-") and not arg.startswith("--") and "f" in arg[1:])
                    for arg in args[1:]
                ) or any(ref.startswith("+") for ref in refspecs):
                    return "deny", "禁止 force push"
                for ref in refspecs:
                    destination = ref.lstrip("+").rsplit(":", 1)[-1]
                    if destination.removeprefix("refs/heads/") in {"agent", "main"}:
                        return "deny", "禁止直接 push 到主線"
        if words[:2] == ("gh", "api"):
            args = words[2:]
            for index, arg in enumerate(args):
                option, _, value = arg.partition("=")
                if option in {"-f", "-F", "--field", "--raw-field", "--input"}:
                    return "deny", "gh api 只允許唯讀查詢"
                if option in {"-X", "--method"} and not value:
                    value = args[index + 1] if index + 1 < len(args) else ""
                elif option.startswith("-X"):
                    value = arg[2:]
                if value.upper() in {"PATCH", "PUT", "DELETE", "POST"} and (
                    option.startswith("-X") or option == "--method"
                ):
                    return "deny", "gh api 只允許唯讀查詢"
            if any(PROTECTED_ENDPOINT.search(arg.split("?", 1)[0]) for arg in args):
                return "deny", "禁止存取 ruleset 與分支保護等設定"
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
