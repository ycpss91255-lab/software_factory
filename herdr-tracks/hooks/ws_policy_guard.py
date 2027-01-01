import getopt
import json
import os
from pathlib import Path
import re
import subprocess
import sys

APP = Path(__file__).resolve().parents[1]
WS = APP.parents[1]
sys.path.insert(0, str(APP / "shared"))

import path_rules
import policy
import target
import tool_paths
import uncovered
import ws_harness

CONFIG_VERBS = {"list", "get", "set", "unset", "rename-section", "remove-section", "edit"}
CONFIG_READS = {"--get", "--get-all", "--get-regexp", "--get-urlmatch", "--get-color", "--get-colorbool",
                "--list", "-l"}
CONFIG_WRITES = {"--add", "--replace-all", "--unset", "--unset-all", "--rename-section", "--remove-section",
                 "--edit", "-e"}
CONFIG_OPTIONS = [name[2:] for name in CONFIG_READS | CONFIG_WRITES if name.startswith("--")] + [
    "file=", "blob=", "type=", "default=", "comment=", "value=", "url=", "global", "system", "local",
    "worktree", "includes", "no-includes", "null", "name-only", "show-origin", "show-scope", "show-names",
    "no-show-names", "bool", "int", "bool-or-int", "bool-or-str", "path", "expiry-date", "no-type", "all",
    "regexp", "fixed-value", "append",
]
GIT_SHORT_OUTPUT = {"archive", "bugreport", "diagnose", "format-patch", "index-pack", "mailsplit"}
RESTORE_COMMON = [
    "quiet", "no-quiet", "progress", "no-progress", "merge", "no-merge", "conflict=", "ours", "theirs",
    "patch", "unified=", "inter-hunk-context=", "overlay", "no-overlay", "ignore-skip-worktree-bits",
    "recurse-submodules", "no-recurse-submodules", "pathspec-from-file=", "pathspec-file-nul", "help",
]
RESTORE_OPTIONS = {
    "checkout": ("b:B:lqmdtf23pU:h", [
        "guess", "no-guess", "detach", "track", "no-track", "force", "no-force", "orphan=",
        "overwrite-ignore", "no-overwrite-ignore", "ignore-other-worktrees", "no-ignore-other-worktrees",
    ]),
    "restore": ("s:SWqm23pU:h", ["source=", "staged", "worktree", "ignore-unmerged"]),
}
NEW_HEAD = {"-b", "-B", "--orphan", "-d", "--detach", "-t", "--track"}
OPTIONAL_VALUE = re.compile(r"^(--(?:track|recurse-submodules))=.*", re.DOTALL)
PATHSPEC_GLOB = re.compile(r"[*?\[\\]")
UNCLEAR = re.compile(r"`|\$['{\[(]")
MAX_STATES = 32
UNKNOWN_PROGRAM = "程式不在允許清單，無法確認是否寫入 .herdr-tracks 等位置，換參數重試仍會被擋，請改用其他程式或固定入口："
PROTECTED_TARGET = "寫入目標在保護路徑（.herdr-tracks 等），請用 init、引導式設定或固定入口："
PROTECTED_CONTENT = "寫入目標包含保護路徑（.herdr-tracks 等），請縮小範圍："
SED_FORM = "無法確認 sed 是否寫入 .herdr-tracks 等位置，只放行 sed -n <行號>[,<行號>]p <檔案>，檔名不可含變數"
UNCONFIRMED = "無法確認指令是否寫入 .herdr-tracks 等位置，請拆開指令並明列路徑，或改用固定入口。"
STATUS_QUERIES = {"uptime", "pgrep", "ps"}
SED_PRINT = re.compile(r"[0-9]+(?:,[0-9]+)?p")
SED_FILE = re.compile(r"[^-*?\[$`{][^$`{]*")
SORT_OPTIONS = {
    "sort": ("bdfgiMhnRrVcCmo:k:sS:t:T:uz", [
        "ignore-leading-blanks", "dictionary-order", "ignore-case", "general-numeric-sort",
        "ignore-nonprinting", "month-sort", "human-numeric-sort", "numeric-sort", "random-sort",
        "random-source=", "reverse", "sort=", "version-sort", "batch-size=", "check",
        "compress-program=", "debug", "files0-from=", "key=", "merge", "output=", "stable",
        "buffer-size=", "field-separator=", "temporary-directory=", "parallel=", "unique",
        "zero-terminated", "help", "version",
    ]),
    "uniq": ("cdDf:is:uzw:", [
        "count", "repeated", "all-repeated", "skip-fields=", "group", "ignore-case", "skip-chars=",
        "unique", "zero-terminated", "check-chars=", "help", "version",
    ]),
}


def worker_tests(args, cwd):
    env = os.environ
    issue = env.get("HERDR_TRACKS_ISSUE", "")
    return (cwd and args[:4] == ["-I", "-m", "unittest", "discover"]
            and env.get("HERDR_TRACKS_AGENT") == "1" and env.get("HERDR_TRACKS_AGENT_NAME")
            and env.get("HERDR_TRACKS_WS") == str(WS) and issue.isdecimal()
            and cwd.resolve().is_relative_to(WS / "worktree" / issue))


def installed(args, cwd):
    if args[:1] == ["-I"]:
        args = args[1:]
    if not args or args[0].startswith("-") or not cwd and not os.path.isabs(args[0]):
        return False
    script = (cwd or Path("/")).joinpath(args[0]).resolve()
    if script.is_relative_to(APP) and script.suffix == ".py":
        rel = str(script.relative_to(WS))
        return ws_harness._untouched(str(WS), rel, ws_harness.load_manifest(str(WS)).get(rel))
    source = tool_paths.source_root()
    return bool(source and script in (Path(source) / "init" / name for name in ("init.py", "guided.py")))


def transfer_allowed(prog, args, sources, destinations, cwd, writable):
    direct = any(a == "--no-target-directory" or (
        a.startswith("-") and not a.startswith("--") and "T" in a) for a in args)
    symbolic = any(a in ("--symbolic", "--symbolic-link") or (
        a.startswith("-") and not a.startswith("--") and "s" in a) for a in args)
    linked = prog == "ln" or symbolic or any(a == "--link" or (
        a.startswith("-") and not a.startswith("--") and "l" in a) for a in args)
    for dest in destinations:
        paths = uncovered._resolve(dest, str(cwd or ""))
        if not paths or len(paths) != 1:
            return False
        out = Path(paths[0])
        link_base = out if out.is_dir() else out.parent
        for source in sources:
            if out.is_dir():
                contents = direct or source.rstrip("/").split("/")[-1] in ("", ".", "..")
                name = "." if contents else Path(source).name
                if not writable(name, out, tree=prog == "cp"):
                    return False
            if linked and not writable(source, link_base if symbolic else cwd, tree=True):
                return False
    return True


def without_redirects(args, redirects):
    skip = redirects | {i + 1 for i in redirects}
    return [a for i, a in enumerate(args) if i not in skip]


def sort_allowed(prog, words, cwd, writable):
    short, long = SORT_OPTIONS[prog]
    try:
        options, paths = getopt.gnu_getopt(words, short, long)
    except getopt.GetoptError:
        return False
    if prog == "uniq":
        return all(writable(path, cwd) for path in paths[1:])
    return all(name != "--compress-program" and (
        name not in ("-o", "--output", "-T", "--temporary-directory") or writable(value, cwd))
        for name, value in options)


def sed_allowed(words):
    return (words[:1] == ["-n"] and len(words) > 1 and bool(SED_PRINT.fullmatch(words[1]))
            and all(SED_FILE.fullmatch(word) for word in words[2:]))


def path_changes(prog, args, redirects):
    words = without_redirects(args, redirects)
    options = [a for a in words if a.startswith("-")]
    targeted = ("-t", "--target-directory")
    paths = [a for before, a in zip(["", *words], words)
             if not a.startswith("-") and not (prog == "mv" and before in targeted)
             and not (prog == "chmod" and before.startswith("--ref") and "=" not in before)]
    if prog == "mv" and not any(a.partition("=")[0] in targeted for a in options):
        paths = paths[:-1]
    tree = prog != "chmod" or any(
        a.startswith("--rec") or (not a.startswith("--") and "R" in a) for a in options)
    return [(path, tree) for path in paths]


def config_allowed(words, cwd, writable):
    verb = words[0] if words and words[0] in CONFIG_VERBS else ""
    try:
        options, names = getopt.getopt(words[1:] if verb else words, "f:lze", CONFIG_OPTIONS)
    except getopt.GetoptError:
        return False
    flags = {name for name, _ in options}
    if verb:
        read = verb in ("get", "list")
    else:
        read = not flags & CONFIG_WRITES and (bool(flags & CONFIG_READS) or len(names) < 2)
    if read:
        return True
    return not any(name.lower().startswith("alias.") for name in names) and all(
        writable(value, cwd) for name, value in options if name in ("-f", "--file"))


def maybe_pathspec(word, cwd):
    if word.startswith(":") or PATHSPEC_GLOB.search(word):
        return True
    paths = uncovered._resolve(word, str(cwd or ""))
    if not cwd or not paths or any(os.path.lexists(path) for path in paths):
        return True
    return subprocess.run(["git", "-C", str(cwd), "ls-files", "--error-unmatch", "--", word],
                          capture_output=True).returncode == 0


def restored_paths(verb, words, cwd):
    split = words.index("--") if "--" in words else len(words)
    tail = words[split + 1:]
    short, long = RESTORE_OPTIONS[verb]
    options, names = getopt.gnu_getopt(
        [OPTIONAL_VALUE.sub(r"\1", word) for word in words[:split]], short, RESTORE_COMMON + long)
    flags = {name for name, _ in options}
    if flags & {"-S", "--staged"} and not flags & {"-W", "--worktree"}:
        return []
    if "--pathspec-from-file" in flags:
        return [":/"]
    if verb == "restore":
        paths = names + tail
    elif split < len(words) or flags & NEW_HEAD:
        paths = tail
    else:
        paths = [name for name in names[:1] if maybe_pathspec(name, cwd)] + names[1:]
    return paths or ([":/"] if flags & {"-p", "--patch"} else [])


def pathspec_tree(spec, cwd):
    literal, *pattern = PATHSPEC_GLOB.split(spec, maxsplit=1)
    if cwd and (spec.startswith(":") or pattern and ".." in pattern[0]):
        base = cwd.resolve()
        return str(next((path for path in (base, *base.parents) if (path / ".git").exists()), base))
    if pattern:
        folder, slash, _ = literal.rpartition("/")
        return folder + slash or "."
    return spec


def restore_allowed(verb, words, cwd, writable):
    try:
        specs = restored_paths(verb, words, cwd)
    except getopt.GetoptError:
        return False
    return all([writable(pathspec_tree(spec, cwd), cwd, tree=True) for spec in specs])


def output_allowed(prog, args, cwd, writable):
    if prog == "git":
        while args and args[0] in ("-C", "--no-pager", "-P"):
            if args[0] != "-C":
                args = args[1:]
                continue
            if len(args) < 3:
                return False
            paths = uncovered._resolve(args[1], str(cwd or ""))
            if cwd and (not paths or len(paths) != 1):
                return False
            cwd = Path(paths[0]) if paths and len(paths) == 1 else None
            args = args[2:]
        if args and args[0].startswith("-") and args[0] not in ("--version", "--help"):
            return False
        if args[:1] == ["apply"]:
            options = {arg for arg in args[1:] if arg.startswith("-") and arg != "-"}
            views = {"--stat", "--numstat", "--summary", "--check"}
            if not options & views or options - views - {"-v", "--verbose", "-z", "-R", "--reverse"}:
                return False
        if args[:1] == ["grep"] and any(
                arg.startswith("-O") or arg.partition("=")[0] == "--open-files-in-pager" for arg in args[1:]):
            return False
        if args[:1] == ["config"] and not config_allowed(args[1:], cwd, writable):
            return False
        if args[:1] in (["checkout"], ["restore"]) and not restore_allowed(args[0], args[1:], cwd, writable):
            return False
        if args[:2] == ["bundle", "create"]:
            output = next((arg for arg in args[2:] if not arg.startswith("-") or arg == "-"), None)
            if not writable(output, cwd):
                return False
        if args[:1] in (["clone"], ["mv"], ["worktree"], ["init"]) and args[:2] != ["worktree", "list"]:
            names = [arg for arg in args[1:] if not arg.startswith("-")]
            if args[0] == "worktree" and names:
                names[0] = "."
            if not all([writable(name, cwd) for name in names]):
                return False
    if prog == "gh" and args[:2] in (["repo", "clone"], ["gist", "clone"]):
        try:
            _, names = getopt.gnu_getopt(args[2:], "hu:", ["help", "upstream-remote-name=", "no-upstream"])
        except getopt.GetoptError:
            return False
        if not all(writable(name, cwd) for name in names[1:2] if not name.startswith("-")):
            return False
    short = ("-o", "-D", "-O") if prog == "gh" and "download" in args else ("-o",)
    if prog == "git" and not GIT_SHORT_OUTPUT.intersection(args[:1]):
        short = ()
    for i, arg in enumerate(args):
        if arg in (*short, "--output", "--output-directory", "--dest", "--dir"):
            if i + 1 == len(args) or not writable(args[i + 1], cwd):
                return False
        elif arg.startswith(("--output=", "--output-directory=", "--dest=", "--dir=")):
            if not writable(arg.partition("=")[2], cwd):
                return False
        elif arg.startswith(short) and not writable(arg[2:].removeprefix("="), cwd):
            return False
    return True


def without_heredoc(command):
    masked = policy._mask_heredoc(command)
    if masked == command:
        return command
    header = policy._HEREDOC.match(command)
    line = policy._TOKEN_SUBST.sub("<tok>", header[0])
    if header[2] or UNCLEAR.search(line) or line.endswith("\\\n") or not policy._scan(line)[1]:
        return command
    start = header.end(1)
    return command[:start] + "</dev/null" + masked[start:].removeprefix(" HEREDOC")


def without_comments(command):
    if "<<" in command or UNCLEAR.search(command):
        return command.replace("\\\n", "")
    kept, quote, word_start, i = [], "", True, 0
    while i < len(command):
        ch = command[i]
        if ch == "\\" and quote != "'":
            pair = command[i:i + 2]
            i += 2
            if pair != "\\\n":
                kept.append(pair)
                word_start = False
            continue
        if ch == "#" and word_start:
            end = command.find("\n", i)
            i = len(command) if end < 0 else end
            continue
        if quote:
            quote = "" if ch == quote else quote
            word_start = False
        else:
            quote = ch if ch in "'\"" else ""
            word_start = ch in " \t\n;&|"
        kept.append(ch)
        i += 1
    return "".join(kept)


def cd_target(words, cwd):
    if len(words) > 1 or words and words[0].startswith("-"):
        return None
    paths = uncovered._resolve(words[0] if words else "~", str(cwd or ""))
    return Path(paths[0]) if paths and len(paths) == 1 else None


def segment_allowed(segment, cwd, writable, reasons):
    denied = False, cwd
    names, body = policy._assignments(segment.strip())
    if set(names) - {"GH_TOKEN", "GH_REPO", "GH_HOST", "LANG", "LC_ALL", "LC_CTYPE", "TZ", "NO_COLOR"}:
        return denied
    words = uncovered._tokens(body, comments=False)
    if not words:
        return denied
    prog, *args = words
    if "/" in prog:
        binary = Path(prog)
        if binary.parent not in (Path("/bin"), Path("/usr/bin")):
            reasons.append(UNKNOWN_PROGRAM + prog)
            return denied
        prog = binary.name
    if prog in ("cp", "mv", "ln"):
        for i, arg in enumerate(args):
            option, sep, value = arg.partition("=")
            if arg.startswith("-") and not arg.startswith("--") and "t" in arg and arg != "-t":
                return denied
            if option.startswith("--t") and "--target-directory".startswith(option):
                args[i] = "--target-directory" + sep + value
    redirects = uncovered._find_redirects(body, words)
    if redirects is None:
        return denied
    reads, writes, problem = uncovered._targets(args, prog, strict=False, redirects=redirects,
                                              explicit_redirects=True)
    if problem or not all(writable(path, cwd) for path in writes):
        return denied
    if prog in ("rm", "mv", "chmod") and not all(
            writable(path, cwd, tree=tree) for path, tree in path_changes(prog, args, redirects)):
        return denied
    if prog == "cd":
        return True, cd_target(without_redirects(args, redirects), cwd)
    if prog in ("python", "python3"):
        if not worker_tests(args, cwd) and not installed(args, cwd):
            return denied
    elif prog in ("git", "gh", "herdr", "tree"):
        if not output_allowed(prog, without_redirects(args, redirects), cwd, writable):
            return denied
    elif prog in SORT_OPTIONS:
        if not sort_allowed(prog, without_redirects(args, redirects), cwd, writable):
            return denied
    elif prog == "sed":
        if not sed_allowed(without_redirects(args, redirects)):
            reasons.append(SED_FORM)
            return denied
    elif prog not in uncovered.READ_ONLY | uncovered.LOCAL_WRITE | STATUS_QUERIES:
        reasons.append(UNKNOWN_PROGRAM + prog)
        return denied
    elif prog == "rg":
        if any(arg.partition("=")[0] in ("--pre", "--hostname-bin") for arg in args):
            return denied
    elif prog == "xxd":
        words, paths = iter(without_redirects(args, redirects)), []
        for arg in words:
            if arg in ("-c", "-g", "-l", "-n", "-o", "-s", "-R"):
                next(words, None)
            elif arg == "-" or not arg.startswith("-"):
                paths.append(arg)
        if not all(writable(path, cwd) for path in paths[1:]):
            return denied
    elif prog in ("cp", "ln"):
        if not transfer_allowed(prog, args, reads, writes, cwd, writable):
            return denied
    return True, cwd


def shell_allowed(command, cwd, writable, reasons):
    command = policy._TOKEN_SUBST.sub("<tok>", without_heredoc(command))
    command = policy.strip_pipefail(without_comments(command))
    segments, separators, balanced = policy._scan_seps(command)
    if not balanced or not command.strip():
        return False
    states = start = running = skipped = {(cwd, True)}
    operator = ";"
    for index, segment in enumerate(segments):
        if index and (segments[index - 1].strip() or operator not in ("&&", "||", "|")):
            operator = separators[index - 1]
            if operator == "&":
                states = start
            if operator in (";", "\n", "&"):
                start = states
        if not segment.strip():
            continue
        if operator != "|":
            running = {state for state in states
                       if operator not in ("&&", "||") or state[1] == (operator == "&&")}
            skipped = states - running
        states = set(skipped)
        for base in {base for base, _ in running}:
            allowed_here, moved = segment_allowed(segment, base, writable, reasons)
            if not allowed_here:
                return False
            states |= {(moved, True), (base, False)}
            if operator == "|":
                states.add((base, True))
        if len(states) > MAX_STATES:
            states = {(None, True), (None, False)}
    return True


def allowed(event, reasons):
    cwd = Path(event["cwd"])
    if not cwd.is_absolute():
        return False
    pol = policy.load(policy.config_file(path_rules.configured_paths()))
    ctx = dict(ws=str(WS), target=target.path(str(WS)), box=str(WS / ".box"))
    roots = policy._roots(pol["paths"]["deny_write"], ctx)

    def writable(path, base, *, tree=False):
        paths = uncovered._resolve(path, str(base or "")) if path else None
        return bool(paths) and unprotected(paths, tree)

    def unprotected(paths, tree=False):
        inside = [p for p in paths if uncovered._in(p, roots)]
        around = [p for p in paths if tree and p not in inside and any(policy._under(root, p) for root in roots)]
        reasons.extend(PROTECTED_TARGET + p for p in inside)
        reasons.extend(PROTECTED_CONTENT + p for p in around)
        return not inside and not around

    tool, data = event["tool_name"], event["tool_input"]
    if tool in ("Bash", "Monitor"):
        return shell_allowed(data["command"], cwd, writable, reasons)
    path = data.get("notebook_path" if tool == "NotebookEdit" else "file_path")
    return bool(path) and writable(path, cwd) and unprotected([str((cwd / path).resolve())])


if __name__ == "__main__":
    found = []
    try:
        if allowed(json.load(sys.stdin), found):
            sys.exit(0)
    except (OSError, ValueError, TypeError, AttributeError, KeyError, RuntimeError):
        pass
    print("\n".join(dict.fromkeys(found)) or UNCONFIRMED, file=sys.stderr)
    sys.exit(2)
