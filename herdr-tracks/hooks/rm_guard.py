import json
import os
from pathlib import Path
import re
import shlex
import stat
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared"))
from agent_temp import private_dir


def targets(command):
    if "\n" in command or "\r" in command:
        return []
    quote = None
    for index, char in enumerate(command):
        if char in ";&|<>()$`*?[]{}~!\\":
            return []
        if quote:
            if char == quote:
                quote = None
        elif char in "'\"":
            quote = char
        elif char == "#" and (index == 0 or command[index - 1] in " \t"):
            command = command[:index]
            break
    try:
        words = shlex.split(command)
    except ValueError:
        return []
    return rm_paths(words)


def rm_paths(words):
    if not words or words[0] not in ("rm", "/bin/rm", "/usr/bin/rm"):
        return []
    paths = []
    options = True
    for word in words[1:]:
        if options and word == "--":
            options = False
        elif options and word.startswith("-") and word != "-":
            if word in (
                "--force", "--recursive", "--verbose", "--interactive",
                "--interactive=never", "--interactive=once", "--interactive=always",
                "--dir", "--one-file-system", "--no-preserve-root",
                "--preserve-root", "--preserve-root=all",
            ):
                continue
            if set(word[1:]) - set("fIiRrdv"):
                return []
        elif word:
            paths.append(word)
    return paths


def tree_root(path):
    for directory in (path, *path.parents):
        try:
            marker = directory / ".git"
            if stat.S_ISDIR(marker.stat().st_mode):
                (marker / "HEAD").stat()
        except (FileNotFoundError, NotADirectoryError):
            continue
        return directory
    return None


def nested_tree(path):
    try:
        if not stat.S_ISDIR(path.lstat().st_mode):
            return None
    except FileNotFoundError:
        return None

    def fail(error):
        raise error

    for directory, dirs, files in os.walk(path, onerror=fail):
        if ".git" in dirs or ".git" in files:
            root = tree_root(Path(directory))
            if root:
                return root
    return None


def respond(decision, reason):
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": decision,
        "permissionDecisionReason": reason,
    }}, ensure_ascii=False))


def resolve_missing(path, active, require_dir=False):
    current = Path(os.path.realpath(path.anchor, strict=True))
    for index, part in enumerate(path.parts[1:], 1):
        if part == "..":
            current = current.parent
            continue
        current /= part
        try:
            mode = current.lstat().st_mode
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(mode):
            if current in active:
                raise RuntimeError("symlink loop")
            content = os.readlink(current)
            target = current.parent / content
            current = resolve_missing(target, active | {current}, os.path.basename(content) in ("", "."))
        if require_dir or index < len(path.parts) - 1:
            try:
                mode = current.stat().st_mode
            except FileNotFoundError:
                continue
            if not stat.S_ISDIR(mode):
                raise NotADirectoryError(current)
    return current


def resolve_path(path):
    if os.name == "posix" and sys.version_info < (3, 14):
        return resolve_missing(path, set())
    if hasattr(os.path, "ALLOW_MISSING"):
        return Path(os.path.realpath(path, strict=os.path.ALLOW_MISSING))
    try:
        return Path(os.path.realpath(path, strict=True))
    except FileNotFoundError:
        return resolve_missing(path, set())


def agent_removal(cwd, paths):
    try:
        temp = private_dir()
    except (KeyError, ValueError, OSError, RuntimeError):
        respond("deny", "無法確認身分或暫存目錄，請確認派工環境後用 move_temp.py 移動未追蹤檔案")
        return
    for name in paths:
        target = cwd / name
        try:
            entry = resolve_path(target.parent) / target.name
            if target.is_absolute() and temp in entry.parents and temp in resolve_path(target).parents:
                continue
        except (OSError, RuntimeError, ValueError):
            pass
        cli = Path(__file__).resolve().parents[1] / "use" / "move_temp.py"
        command = shlex.join(["python3", "-I", str(cli), name])
        respond("deny", f"只可刪除 {temp} 內的內容。工作樹內未追蹤的檔案可用 {command} 移入。")
        return
    respond("allow", f"所有 rm 目標都在 {temp} 內")


AGY_UNSUPPORTED = "無法判斷 rm 的目標。請單獨執行 rm，並使用絕對路徑；受版控的檔案請用 git rm"
AGY_EXECUTORS = set(("sudo env xargs command exec find sh bash dash zsh ksh eval time nice nohup timeout "
                     "doas builtin busybox runuser setsid watch stdbuf flock ionice chroot coproc "
                     "taskset setarch unshare prlimit chrt").split())
AGY_CONTROL = set("{ } cd pushd popd exit if then else elif fi while until for do done case esac select function !".split())


def shell_commands(command):
    quoted = r"""'[^']*'|"(?:\\.|[^"\\])*"|\\."""
    word = rf"""(?:{quoted}|[^\s;&|()<>'"\\\x60])+"""
    redirect = rf"\d*(?:&>>?|>>?|>&|<&|<>|<|>\|)[ \t]*{word}"
    tokens = re.compile(rf"#[^\n]*|<<|(?P<redirect>{redirect})|{word}|&&|\|\||\S|\n", re.S)
    words = []
    for match in tokens.finditer(command):
        token = match.group()
        if match.lastgroup or token.startswith("#"):
            continue
        token = re.sub(r"\\(\\|\n)", lambda m: "" if m[1] == "\n" else m[0], token)
        if not token:
            continue
        if token[0] in ";&|()<>\n\x60":
            yield words, token
            words = []
        else:
            words.append(token)
    yield words, ""


def git_runs_command(args):
    index = 0
    while index < len(args) and args[index].startswith("-"):
        index += 2 if args[index] in ("-C", "-c", "--git-dir", "--work-tree", "--namespace") else 1
    if index >= len(args):
        return False
    action = next((arg for arg in args[index + 1:] if not arg.startswith("-")), None)
    return (args[index], action) in {("submodule", "foreach"), ("bisect", "run")}


def agy_denial(command, cwd):
    base = Path(cwd) if isinstance(cwd, str) else None
    paths = []
    unsupported = False
    first = True
    leading_cd = False
    chain_ended = False
    for words, separator in shell_commands(command):
        unsupported |= separator not in ("", "&&", ";", "\n")
        if not words:
            continue
        unsupported |= any(re.search(r"[$*?{}\[\]~]", w) for w in words)
        try:
            args = shlex.split(" ".join(words))
        except ValueError:
            unsupported = True
            args = []
        head = os.path.basename(args[0] if args else words[0])
        if first and words[0] == "cd" and separator == "&&" and len(args) == 2 and not args[1].startswith("-"):
            leading_cd = True
            if base is not None:
                base = Path(os.path.normpath(base / args[1]))
        else:
            unsupported |= head in AGY_CONTROL or ("cd" in words and (head in AGY_EXECUTORS or "=" in head))
        first = False
        uncertain_cwd = chain_ended
        chain_ended |= leading_cd and separator in (";", "\n")
        if not any(w == "rm" or w.endswith("/rm") for w in words):
            continue
        index = 0
        while index < len(args) and words[index] in ("if", "then", "elif", "else", "while", "until", "do", "{", "!"):
            index += 1
        while index < len(args) and re.match(r"[A-Za-z_][A-Za-z_0-9]*=", words[index]):
            index += 1
        if index < len(args) and os.path.basename(args[index]) == "git":
            if git_runs_command(args[index + 1:]):
                return AGY_UNSUPPORTED
            continue
        if head in AGY_EXECUTORS and args[1:3] == ["git", "rm"]:
            continue
        if unsupported or head in AGY_EXECUTORS or "=" in head:
            return AGY_UNSUPPORTED
        if head == "rm":
            if uncertain_cwd:
                return AGY_UNSUPPORTED
            targets = rm_paths(["rm", *args[1:]])
            if not targets:
                return AGY_UNSUPPORTED
            paths.extend(targets)
    if paths:
        return AGY_UNSUPPORTED if unsupported else agy_rm_denial(base, paths)


def agy_rm_denial(base, paths):
    if base is None or not base.is_absolute():
        if any(not Path(name).is_absolute() for name in paths):
            return "無法確認 cwd，已擋下相對路徑的 rm"
        base = Path()
    try:
        reason = check_worktrees(base, paths, deny=True, emit_allow=False)
    except (ValueError, OSError, RuntimeError):
        return "無法判斷 rm 目標"
    if reason:
        return reason + "，受版控的檔案請改用 git rm"


def evaluate(data, codex=False):
    if data.get("tool_name") != "Bash":
        return
    paths = targets(data["tool_input"]["command"])
    if not paths:
        return
    cwd = Path(data.get("cwd", Path.cwd()))
    if os.environ.get("HERDR_TRACKS_AGENT") == "1":
        return agent_removal(cwd, paths)
    if not cwd.is_absolute():
        return "rm 的工作目錄不是絕對路徑" if codex else None
    return check_worktrees(cwd, paths, deny=codex)


def check_worktrees(cwd, paths, *, deny, emit_allow=True):
    uncertain = False
    for name in paths:
        target = cwd / name
        try:
            entry = resolve_path(target.parent) / target.name
            root = tree_root(entry)
            if not root:
                resolved = resolve_path(target)
                root = tree_root(resolved) or nested_tree(resolved if name.endswith("/") else entry)
        except (OSError, RuntimeError):
            if deny:
                return f"無法解析 rm 目標 {name}"
            uncertain = True
            continue
        if root:
            reason = f"rm 目標 {name} 涉及 Git 工作樹 {root}"
            if deny:
                return reason
            respond("ask", reason)
            return
    if emit_allow and not uncertain:
        respond("allow", "所有 rm 目標都在 Git 工作樹外")


def guard(data=None, codex=False):
    try:
        return evaluate(json.load(sys.stdin) if data is None else data, codex)
    except (AttributeError, ImportError) as error:
        print(f"rm_guard: {error}", file=sys.stderr)
    except (ValueError, TypeError, KeyError, OSError, RuntimeError):
        return "無法判斷 rm 目標" if codex else None


if __name__ == "__main__":
    guard()
