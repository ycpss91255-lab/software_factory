#!/usr/bin/env python3
from fnmatch import fnmatchcase
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared"))
import policy  # noqa: E402
import single_issue  # noqa: E402
from policy import SPACE_CONSENT, _canon_tokens, _mask_data, _split, creates_space, mentions_space_creation, shell_command

GIT_VALUE_OPTIONS = {
    "-c", "-C", "--git-dir", "--work-tree", "--namespace",
    "--config-env", "--super-prefix", "--attr-source",
}
PUSH_VALUE_OPTIONS = {"--repo", "--receive-pack", "--exec", "--push-option", "-o"}
PUSH_FORCE_OPTIONS = {"--force", "--force-with-lease", "--force-if-includes"}
PUSH_BATCH_OPTIONS = {"--all", "--branches", "--mirror"}
SHELL_REDIRECTION = re.compile(r"""\\.|'[^']*'|"(?:\\.|[^"\\])*"|([<>])""")
WRAPPER_OPTIONS = {
    "command": set(),
    "env": {"-a", "--argv0", "-C", "--chdir", "-u", "--unset"},
    "exec": {"-a"},
    "nice": {"-n", "--adjustment"},
    "nohup": set(),
    "setsid": set(),
    "stdbuf": {"-i", "-o", "-e", "--input", "--output", "--error"},
    "time": {"-f", "--format", "-o", "--output"},
    "timeout": {"-k", "-s", "--kill-after", "--signal"},
    "sudo": {"-u", "--user", "-g", "--group", "-C", "--close-from", "-D", "--chdir",
             "-h", "--host", "-p", "--prompt", "-R", "--chroot", "-T", "--command-timeout"},
    "xargs": {"-a", "--arg-file", "-d", "--delimiter", "-E", "-I", "-L", "--max-lines",
              "-n", "--max-args", "-P", "--max-procs", "-s", "--max-chars", "--replace"},
}
MAX_SHELL_DEPTH = 12
ROLE_MISSING = "缺少角色設定 HERDR_TRACKS_ROLE，無法確認身分。"
SHELL_PREFIXES = {"then", "do", "else", "elif", "if", "while", "until", "!"}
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
        if flag == "--rep":
            flag = "--repo"
        if flag in PUSH_VALUE_OPTIONS:
            if not equals:
                next(options, None)
            explicit_remote |= flag == "--repo"
        elif (flag.startswith("--") and any(
            option.startswith(flag) for option in PUSH_FORCE_OPTIONS
        )) or (
            flag.startswith("-") and not flag.startswith("--") and "f" in flag.split("o", 1)[0]
        ):
            return "deny", "禁止強制推送"
        elif flag.startswith("--") and any(
            option.startswith(flag) for option in PUSH_BATCH_OPTIONS
        ):
            return "deny", "禁止可能包含主線的批次推送"
        elif not arg.startswith("-"):
            positional.append(arg)

    refspecs = iter(positional if explicit_remote else positional[1:])
    for refspec in refspecs:
        if "$" in refspec or "__substitution__" in refspec:
            return "deny", "無法解析推送目標的 Shell 展開"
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
        path = arg.split("?", 1)[0]
        path = re.sub(r"^https://[^/]+/(?:api/v3/)?", "", path)
        if PROTECTED_API_PATH.match(path):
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


ENV_SPLIT = re.compile(r"(?:-[i0v]*S|--split-string(?:=|$))(.*)", re.S)
ENV_VALUE_CLUSTER = re.compile(r"-[i0v]+[aCu]")


def _split_words(text):
    try:
        return shlex.split(text)
    except ValueError:
        return text.split()


def _unwrap(words):
    while words and (words[0].startswith("-") or os.path.basename(words[0]) in WRAPPER_OPTIONS):
        bare_env = words[0].startswith("-")
        wrapper = "env" if bare_env else os.path.basename(words[0])
        i = 0 if bare_env else 1
        while i < len(words) and words[i].startswith("-") and (words[i] != "-" or wrapper == "env"):
            flag = words[i]
            i += 1
            if flag == "--":
                break
            if wrapper == "command" and flag in {"-v", "-V"}:
                return []
            split = ENV_SPLIT.fullmatch(flag) if wrapper == "env" else None
            if split:
                value = split[1]
                if not value:
                    value = words[i] if i < len(words) else ""
                    i += 1
                words = [*_split_words(value), *words[i:]]
                i = 0
                continue
            if flag in WRAPPER_OPTIONS[wrapper] or (wrapper == "env" and ENV_VALUE_CLUSTER.fullmatch(flag)):
                i += 1
        if wrapper == "timeout":
            i += 1
        words = _canon_tokens(shlex.join(words[i:]))
    return words


EXPANSION = "__substitution__"
BODY_RULE = single_issue.RULE + "請用 --body-file 指定固定路徑。"


def _substitutions(command, start=0, end=None, depth=0, *, split_groups=False, mark_vars=False):
    if depth > MAX_SHELL_DEPTH:
        raise ValueError("命令替換層數超過檢查上限")
    quote = None
    outer, nested = [], []
    i = start
    while i < len(command):
        char = command[i]
        if char == "\\" and quote != "'":
            outer.append(command[i:i + 2])
            i += 2
            continue
        if quote is None and char == end:
            return "".join(outer), nested, i + 1
        if quote != "'" and (char == "`" or command.startswith("$(", i)):
            closer = "`" if char == "`" else ")"
            offset = 1 if char == "`" else 2
            body, children, i = _substitutions(command, i + offset, closer, depth + 1,
                                               split_groups=split_groups, mark_vars=mark_vars)
            nested.extend(children)
            nested.append(body)
            outer.append(EXPANSION)
            continue
        if mark_vars and quote != "'" and char == "$" and re.match(r"[\w{@*#?$!-]", command[i+1:i+2]):
            char = EXPANSION
        if quote is None:
            if char in "'\"":
                quote = char
            elif char in "(){}" and (
                char in "()" or (i == 0 or command[i - 1] in " \t\n;|&")
            ):
                if not split_groups:
                    raise ValueError("含不支援的 Shell 群組語法")
                char = ";"
        elif char == quote:
            quote = None
        outer.append(char)
        i += 1
    if end is not None:
        raise ValueError("無法解析命令替換")
    return "".join(outer), nested, i


def _pr_args(args):
    while args:
        option = args[0]
        if option in {"-R", "--repo"}:
            args = args[2:]
        elif option.startswith(("-R", "--repo=")):
            args = args[1:]
        else:
            break
    return args


class DynamicBody(ValueError):
    pass


def _body(args, cwd):
    values = []
    options = iter(args)
    for arg in options:
        flag, eq, value = arg.partition("=")
        if flag in ("-F", "--body-file", "-b", "--body"):
            value = value if eq else next(options, "")
        elif arg.startswith(("-F", "-b")):
            flag, value = arg[:2], arg[2:]
        else:
            continue
        if EXPANSION in value:
            raise DynamicBody
        if flag in ("-F", "--body-file"):
            path = Path(cwd, value)
            if value == "-" or not path.is_file():
                raise ValueError
            value = path.read_text(encoding="utf-8")
        values.append(value)
    if len(values) > 1:
        raise ValueError
    return values[0] if values else None


def _merge_check(args, cwd, command, repo, issue):
    if os.getenv("HERDR_TRACKS_AGENT") != "1" or os.getenv("HERDR_TRACKS_ROLE") != "admin" or not issue:
        return single_issue.RULE
    number = next((a for a in args if a.isdecimal()), None)
    if not number or not repo:
        return single_issue.RULE
    env = os.environ.copy()
    user = re.search(r"gh auth token --user ([\w.-]+)", command)
    if user:
        env["GH_TOKEN"] = subprocess.check_output(
            ["gh", "auth", "token", "--user", user[1]], cwd=cwd, text=True, timeout=10,
            stderr=subprocess.DEVNULL).strip()
    if not env.get("GH_TOKEN"):
        return single_issue.RULE
    fields = "body,headRefName,baseRefName,closingIssuesReferences,commits"
    pr = json.loads(subprocess.check_output(
        ["gh", "pr", "view", number, "-R", repo, "--json", fields], cwd=cwd, env=env,
        timeout=30, stderr=subprocess.DEVNULL))
    if not isinstance(pr, dict) or any(k not in pr for k in fields.split(",")) or not isinstance(pr["commits"], list):
        return single_issue.RULE
    if pr["closingIssuesReferences"] == []:
        pr["defaultBranchRef"] = json.loads(subprocess.check_output(
            ["gh", "repo", "view", repo, "--json", "defaultBranchRef"], cwd=cwd, env=env,
            timeout=30, stderr=subprocess.DEVNULL)).get("defaultBranchRef")
    extra = _body(args, cwd)
    for i, arg in enumerate(args):
        flag, eq, value = arg.partition("=")
        if flag in ("--subject", "-t"):
            subject = value if eq else args[i + 1]
        elif arg.startswith("-t"):
            subject = arg[2:]
        else:
            continue
        if EXPANSION in subject:
            return BODY_RULE
        extra = subject + "\n" + (extra or "")
    if extra:
        pr["commits"].append({"body": extra})
    return single_issue.validate(pr, issue, repo)


def _api_request(args):
    method = path = ""
    fields = []
    options = iter(args)
    for arg in options:
        flag, eq, value = arg.partition("=")
        if flag in API_VALUE_OPTIONS:
            if not eq:
                next(options, None)
        elif flag in ("-X", "--method"):
            method = value if eq else next(options)
        elif arg.startswith("-X"):
            method = arg[2:]
        elif flag in ("-f", "-F", "--field", "--raw-field", "--input"):
            fields.append((flag, value if eq else next(options)))
        elif arg.startswith(("-f", "-F")):
            fields.append((arg[:2], arg[2:]))
        elif not arg.startswith("-") and not path:
            path = arg.partition("?")[0].rstrip("/")
    write = method.upper() not in ("GET", "HEAD") if method else bool(fields)
    return path, fields, write


def _merge_file(cwd, name):
    path = Path(cwd, name)
    if name == "-" or EXPANSION in name or not path.is_file():
        raise ValueError
    return path.read_text(encoding="utf-8")


def _merge_messages(fields, cwd):
    keys = ("commit_title", "commit_message")
    for flag, field in fields:
        if flag == "--input":
            payload = json.loads(_merge_file(cwd, field))
            if not isinstance(payload, dict):
                raise ValueError
            for key in keys:
                if key in payload:
                    yield payload[key]
            continue
        key, _, value = field.partition("=")
        if EXPANSION in key:
            raise ValueError
        if key in keys:
            if flag in ("-F", "--field") and value.startswith("@"):
                value = _merge_file(cwd, value[1:])
            yield value


def _pr_check(words, cwd, command):
    repo = os.getenv("HERDR_TRACKS_REPO", "")
    issue = os.getenv("HERDR_TRACKS_ISSUE")
    if words[1:2] == ["api"]:
        args = words[2:]
        path, fields, write = _api_request(args)
        if not write:
            return ""
        if EXPANSION in path:
            resource = re.search(r"(?:^|/)repos/([^/]+)/(.+)", path)
            if not resource:
                return single_issue.RULE
            owner, rest = resource.groups()
            first, _, tail = rest.partition("/")
            if EXPANSION not in owner or first not in ("issues", "pulls"):
                if not tail or (EXPANSION in owner and EXPANSION in first and
                                tail.partition("/")[0] not in ("issues", "pulls")):
                    return single_issue.RULE
                rest = tail
            kind = rest.partition("/")[0]
            if EXPANSION in kind or (kind == "pulls" and EXPANSION in rest):
                return single_issue.RULE
        if re.search(r"/pulls(?:/\d+(?:/merge)?)?$", path):
            if path.endswith("/merge"):
                messages = _merge_messages(fields, cwd)
                return _merge_check([path.split("/")[-2], "--body", "\n".join(messages)], cwd, command, repo, issue)
            values = [a.partition("=")[2] for _, a in fields if a.startswith("body=")]
            if len(values) != 1:
                return single_issue.RULE
            if EXPANSION in values[0]:
                return BODY_RULE
            return single_issue.validate({"body": values[0]}, issue, repo)
        if path.rsplit("/", 1)[-1] == "graphql":
            queries = [field.partition("=")[2].strip() for _, field in fields if field.startswith("query=")]
            if len(queries) != 1 or any(flag == "--input" for flag, _ in fields):
                return single_issue.RULE
            query = queries[0]
            if not query or query.startswith("@") or EXPANSION in query:
                return single_issue.RULE
            if re.search(r"\b(?:(?:create|update|merge|enqueue)PullRequest|enablePullRequestAutoMerge)\b", query):
                return single_issue.RULE
    if words[1:2] == ["pr"]:
        args = _pr_args(words[2:])
        if args[:1] == ["merge"]:
            return _merge_check(args[1:], cwd, command, repo, issue)
        if args[:1] in (["create"], ["new"], ["edit"]):
            body = _body(args[1:], cwd)
            if body is not None or args[0] != "edit":
                return single_issue.validate({"body": body}, issue, repo)
    return ""


def pr_denial(command, cwd=None, depth=0):
    if depth > MAX_SHELL_DEPTH:
        return single_issue.RULE
    try:
        outer, nested, _ = _substitutions(_mask_data(command), split_groups=True, mark_vars=True)
        for body in nested:
            reason = pr_denial(body, cwd, depth + 1)
            if reason:
                return reason
        for segment in _split(outer):
            words = _canon_tokens(segment)
            while words and words[0] in SHELL_PREFIXES:
                words = _canon_tokens(shlex.join(words[1:]))
            words = _unwrap(words)
            if not words:
                continue
            inner = shell_command(words)
            if inner:
                reason = pr_denial(inner, cwd, depth + 1)
            elif words[0] == "gh":
                reason = _pr_check(words, cwd or os.getcwd(), command)
            else:
                continue
            if reason:
                return reason
    except DynamicBody:
        return BODY_RULE
    except (ValueError, TypeError, IndexError, AttributeError, OSError, subprocess.SubprocessError, StopIteration):
        return single_issue.RULE
    return None


def _decide(command, depth, role=None, *, space_only=False, role_uncertain=False):
    role_uncertain = role_uncertain or policy.may_change_role(command)
    if mentions_space_creation(command):
        return "deny", SPACE_CONSENT
    if depth > MAX_SHELL_DEPTH:
        return "deny", "Shell 指令巢狀層數超過檢查上限"
    try:
        outer, nested, _ = _substitutions(_mask_data(command), split_groups=space_only)
    except ValueError as error:
        return "deny", str(error)
    for body in nested:
        verdict, reason = _decide(body, depth + 1, role, space_only=space_only, role_uncertain=role_uncertain)
        if verdict == "deny" and (not space_only or reason == SPACE_CONSENT):
            return verdict, reason
    for segment in _split(outer):
        words = _canon_tokens(segment)
        while words and words[0] in SHELL_PREFIXES:
            words = _canon_tokens(shlex.join(words[1:]))
        words = _unwrap(words)
        if not space_only and role != "coordinator" and policy.dispatches(words, segment, role_uncertain):
            return "deny", policy.DISPATCH_DUTY if role else ROLE_MISSING + policy.DISPATCH_DUTY
        if not words:
            continue
        if not space_only and ("$" in words[0] or "__substitution__" in words[0]):
            return "deny", "無法解析指令名稱的 Shell 展開"
        if creates_space(words):
            return "deny", SPACE_CONSENT
        inner = " ".join(words[1:]) if words[0] == "eval" else shell_command(words)
        if inner:
            verdict, reason = _decide(inner, depth + 1, role, space_only=space_only, role_uncertain=role_uncertain)
            if verdict == "deny" and (not space_only or reason == SPACE_CONSENT):
                return verdict, reason
        if space_only:
            continue
        if words[0] == "gh" and words[1:2] == ["pr"]:
            args = _pr_args(words[2:])
            if args[:1] == ["merge"] and any(
                word.partition("=")[0] == "--admin" for word in args[1:]
            ):
                return "deny", "禁止使用 --admin 合併 PR"
        if words[0] == "gh" and words[1:2] == ["api"]:
            verdict, reason = _check_api(words[2:])
            if verdict == "deny":
                return verdict, reason
        if os.path.basename(words[0]) == "git":
            args = _git_args(words[1:])
            if args[:1] == ["push"]:
                if any(match.group(1) for match in SHELL_REDIRECTION.finditer(segment)):
                    return "deny", "無法解析含 Shell 重新導向的推送"
                verdict, reason = _check_push(args[1:])
                if verdict == "deny":
                    return verdict, reason
    return "allow", ""


def decide(command, role=None):
    return _decide(command, 0, role)


def space_denial(command):
    if _decide(command, 0, space_only=True) == ("deny", SPACE_CONSENT):
        return SPACE_CONSENT
    return None


COMMIT_USAGE = ("請在自己的工作樹使用固定文字指令，只以 && 連接：git add <paths>、"
                "python3 -I <ws>/.herdr-tracks/app/use/commit_tdd.py --worktree <worktree> --message-file <file>、"
                "python3 -I <ws>/.herdr-tracks/app/use/merge_base.py --worktree <worktree>")
COMMIT_SCRIPTS = {"commit_tdd.py", "merge_base.py"}


def commit_denial(command, cwd, ctx):
    segments, separators, _ = policy._scan_seps(_mask_data(command))
    try:
        parts = [shlex.split(segment) for segment in segments]
    except ValueError:
        return "指令無法解析。提交時" + COMMIT_USAGE

    for segment in segments:
        tokens = _unwrap(_canon_tokens(segment))
        while tokens and tokens[0] in SHELL_PREFIXES:
            tokens = _unwrap(_canon_tokens(shlex.join(tokens[1:])))
        if not tokens:
            continue
        prog = os.path.basename(tokens[0])
        if prog == "git" and _git_args(tokens[1:])[:1] == ["add"]:
            break
        if prog in COMMIT_SCRIPTS:
            break
        if re.fullmatch(r"python[\d.]*", prog):
            script = next((t for t in tokens[1:] if not t.startswith("-")), "")
            if os.path.basename(script) in COMMIT_SCRIPTS:
                break
        if (shell_command(tokens) or prog == "eval" or "$(" in segment or "`" in segment) and re.search(
                r"\bgit\s+(?:-C\s+\S+\s+)?add\b|\b(?:commit_tdd|merge_base)\.py\b", segment):
            break
    else:
        return None

    if (not ctx.get("worktree") or any(sep != "&&" for sep in separators)
            or not re.fullmatch(r"""[\w./:=+@,% '"\t&-]+""", command)
            or any("&" in segment for segment in segments)):
        return COMMIT_USAGE
    wt = Path(ctx["worktree"]).resolve()
    base = Path(cwd)
    if parts[0][:1] == ["cd"]:
        cd = parts.pop(0)
        if len(cd) != 2 or not cd[1] or cd[1].startswith("-") or (base / cd[1]).resolve() != wt:
            return COMMIT_USAGE
        base = wt
    for words in parts:
        if words[:1] == ["git"]:
            directory = base
            args = words[1:]
            if len(args) >= 2 and args[0] == "-C":
                directory = base / args[1]
                args = args[2:]
            if len(args) < 2 or args[0] != "add" or directory.resolve() != wt:
                return COMMIT_USAGE
            continue
        if len(words) < 4 or words[:2] != ["python3", "-I"] or not ctx.get("ws"):
            return COMMIT_USAGE
        name = os.path.basename(words[2])
        installed = Path(ctx["ws"]).resolve() / ".herdr-tracks/app/use" / name
        if name not in COMMIT_SCRIPTS or (base / words[2]).resolve() != installed:
            return COMMIT_USAGE
        required = {"--worktree"}
        if name == "commit_tdd.py":
            required.add("--message-file")
        args = iter(words[3:])
        for arg in args:
            flag, equals, value = arg.partition("=")
            if flag not in required:
                return COMMIT_USAGE
            required.remove(flag)
            if not equals:
                value = next(args, "")
            if not value or value.startswith("-") or (flag == "--worktree" and (base / value).resolve() != wt):
                return COMMIT_USAGE
        if required:
            return COMMIT_USAGE
    return None


MANAGEMENT_ROLES = ("lead", "coordinator", "admin")
CONTRACT_RULES = {"deny_path", "control_file", "history_rewrite"}


APP = Path(__file__).resolve().parents[1]
INSTALLED = APP.parts[-2:] == (".herdr-tracks", "app")


def session_role():
    role = os.environ.get("HERDR_TRACKS_ROLE")
    if role or not INSTALLED or os.environ.get("HERDR_TRACKS_AGENT_NAME"):
        return role
    return "lead" if os.environ.get("HERDR_TRACKS_ISSUE") else "coordinator"


def _git_target(words, cwd, ctx):
    args = words[1:]
    rest = _git_args(args)
    options = iter(args[:len(args) - len(rest)])
    for option in options:
        flag, equals, value = option.partition("=")
        if flag == "-C":
            cwd = os.path.join(cwd, next(options, ""))
        elif flag in {"--git-dir", "--work-tree"}:
            cwd = ctx.get("ws") or cwd
            if not equals:
                next(options, None)
        elif flag in GIT_VALUE_OPTIONS and not equals:
            next(options, None)
    return rest, cwd


ISSUE_VALUE_OPTIONS = {
    "-R", "--repo", "-a", "--assignee", "-b", "--body", "-F", "--body-file", "-l", "--label",
    "-m", "--milestone", "-p", "--project", "--recover", "-T", "--template", "-t", "--title",
}


def _issue_create_args(words):
    if words[0] != "gh":
        return None
    args = _pr_args(words[1:])
    if args[:1] != ["issue"]:
        return None
    args = _pr_args(args[1:])
    return args[1:] if args[:1] in (["create"], ["new"]) else None


def _runs_alone(segments, nested):
    if nested or len(segments) != 1:
        return False
    plain = segments[0].replace("<tok>", "").replace("2>&1", "")
    return not any(match.group(1) for match in SHELL_REDIRECTION.finditer(plain))


def issue_create_denial(args, ctx, cwd, alone, wrapped):
    labels, body_file = [], ""
    options = iter(args)
    for arg in options:
        if arg == "--":
            break
        flag, equals, value = arg.partition("=")
        if re.match(r"-[^-].", arg):
            flag, equals, value = arg[:2], "=", arg[2:].removeprefix("=")
        if flag not in ISSUE_VALUE_OPTIONS:
            continue
        if not equals:
            value = next(options, "")
        if flag in {"-l", "--label"}:
            labels += [label.strip() for label in value.split(",") if label.strip()]
        elif flag in {"-F", "--body-file"}:
            body_file = value
    errors = []
    if not alone:
        errors.append("請單獨執行，不可串接其他指令、命令替換或重新導向，內文檔請先寫好")
    if not labels:
        errors.append("缺少 --label")
    if not body_file:
        errors.append("缺少 --body-file")
    elif wrapped and not os.path.isabs(body_file):
        errors.append("以 env、bash -c 等包裝執行時，--body-file 請使用絕對路徑")
    else:
        path = Path(cwd, body_file)
        try:
            text = path.read_text(encoding="utf-8") if path.is_file() else None
        except (OSError, ValueError):
            text = None
        if text is None:
            errors.append("讀不到 --body-file 指定的檔案，請先寫好檔案並使用固定路徑")
        else:
            sys.path.insert(0, str(APP / "gates"))
            import body_lint
            errors += body_lint.check_issue_submission(text, "feature", labels, ctx.get("ws"))
    return "gh issue create 不合格：" + "；".join(errors) + "（#1210）" if errors else None


def management_denial(rules, role, command, ctx, cwd, depth=0, derived=False, alone=True):
    import uncovered
    if depth > MAX_SHELL_DEPTH:
        return "Shell 指令巢狀層數超過檢查上限", "guard"
    verdict, reason = policy.decide_command(rules, role, command, ctx, cwd, derived)
    if verdict == "deny":
        return reason or "政策禁止此指令", "policy"
    masked = _mask_data(command)
    inner = [(body, cwd) for body in _substitutions(masked, split_groups=True)[1]]
    segments = policy._scan(masked)[0]
    alone = alone and _runs_alone(segments, inner)
    for segment in segments:
        result = uncovered._segment(rules, role, segment, ctx, cwd)
        if result["verdict"] == "deny" and result["rule"] in CONTRACT_RULES:
            return result["reason"], result["rule"]
        cwd = result.get("cwd", cwd)
        original = _canon_tokens(segment)
        words = original
        while words and words[0] in SHELL_PREFIXES:
            words = _canon_tokens(shlex.join(words[1:]))
        words = _unwrap(words)
        if not words:
            continue
        created = _issue_create_args(words) if role == "coordinator" else None
        if created is not None:
            denial = issue_create_denial(created, ctx, cwd, alone, derived or words != original)
            if denial:
                return denial, "guard"
        nested = " ".join(words[1:]) if words[0] == "eval" else shell_command(words)
        if nested:
            inner.append((nested, cwd))
        elif os.path.basename(words[0]) == "git":
            rest, target = _git_target(words, cwd, ctx)
            if rest != words[1:] or words != original:
                inner.append((shlex.join(["git", *rest]), target))
        elif words != original:
            inner.append((shlex.join(words), cwd))
    for body, directory in inner:
        found = management_denial(rules, role, body, ctx, directory, depth + 1, True, alone)
        if found:
            return found
    return None


def management_policy(rules, role, command, ctx, cwd):
    from command_approval import classify_command
    found = management_denial(rules, role, command, ctx, cwd)
    if found:
        return "reject", found[0], "policy" if found[1] == "policy" else "contract", found[1]
    verdict, reason, category, rule = classify_command(rules, role, command, ctx, cwd)
    return "approve", reason, category if verdict == "approve" else "uncovered", rule


def command_policy(command, cwd, denial, role=None):
    from command_approval import classify_command
    role = role or os.environ["HERDR_TRACKS_ROLE"]
    ctx = {key: os.environ["HERDR_TRACKS_" + key.upper()]
           for key in ("ws", "box", "worktree", "issue", "repo") if os.environ.get("HERDR_TRACKS_" + key.upper())}
    management = role in MANAGEMENT_ROLES
    if management and INSTALLED:
        ctx.setdefault("ws", str(APP.parents[1]))
        ctx.setdefault("box", str(Path(ctx["ws"]) / ".box"))
        ctx["repo_root"] = ctx["ws"]
    rules = policy.load(os.environ.get("HERDR_TRACKS_POLICY"))
    if not management:
        denial = commit_denial(command, cwd, ctx) or denial
    if denial:
        result = "reject", policy.prefix_denial(rules, command, denial), "contract", "guard"
    elif management:
        result = management_policy(rules, role, command, ctx, cwd)
    else:
        result = classify_command(rules, role, command, ctx, cwd)
    verdict, reason, category, rule = result
    issue = ctx.get("issue", "")
    name = issue if issue.isdigit() else role if management and (verdict, category) != ("approve", "policy") else ""
    if ctx.get("box") and name:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "use"))
        import approvals
        action, label = {"approve": ("approved", category if category in ("auto", "uncovered") else "allow"),
                         "reject": ("rejected", "deny"), "escalate": ("escalate", "uncovered")}[verdict]
        truncate = label != "uncovered"
        entry = {"ts": approvals._now(), "role": role, "type": "command", "action": action,
                 "verdict": label, "class": category, "rule": rule,
                 "target": approvals._mask(command, truncate=truncate),
                 "basis": approvals._mask(reason, truncate=truncate)}
        if action == "escalate":
            entry["options"] = ["退回改寫指令", "上報權限需求"]
        try:
            approvals._log(Path(ctx["box"]) / f"approvals-{name}.jsonl", entry)
        except OSError:
            if verdict == "approve":
                raise
    return verdict, reason


EDIT_TOOLS = {"Edit": "file_path", "Write": "file_path", "MultiEdit": "file_path", "NotebookEdit": "notebook_path"}


def edit_denial(data, role):
    if role != "coordinator":
        return None
    tool_input = data.get("tool_input")
    path = tool_input.get(EDIT_TOOLS[data["tool_name"]]) if isinstance(tool_input, dict) else None
    if isinstance(path, str) and policy.edits_dispatch_script(path, data.get("cwd") or os.getcwd()):
        return policy.SCRIPT_DUTY
    return None


def main():
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return 0
    if sys.argv[1:] == ["--agy"]:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from gh_explicit_account import agy_command, agy_deny
        reason = pr_denial(agy_command(data), data.get("cwd"))
        return agy_deny(reason) if reason else 0
    role = session_role()
    if isinstance(data, dict) and data.get("tool_name") in tuple(EDIT_TOOLS):
        reason = edit_denial(data, role)
        if reason:
            print("已擋下：" + reason, file=sys.stderr)
        return 2 if reason else 0
    if not isinstance(data, dict) or data.get("tool_name") != "Bash":
        return 0
    tool_input = data.get("tool_input")
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    if not isinstance(command, str):
        return 0
    reason = space_denial(command) or pr_denial(command, data.get("cwd"))
    enforced = bool(role) and data.get("hook_event_name") == "PreToolUse"
    if enforced or os.environ.get("HERDR_TRACKS_AGENT") == "1":
        if not reason:
            _, reason = decide(command, role)
        if enforced:
            try:
                verdict, reason = command_policy(command, data.get("cwd") or os.getcwd(), reason, role)
            except (ImportError, OSError, ValueError, TypeError, KeyError, RuntimeError):
                verdict, reason = "deny", "無法載入或判定指令政策"
            if verdict == "approve":
                return 0
            reason = reason or "政策禁止此指令"
    if reason:
        print("已擋下：" + reason, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
