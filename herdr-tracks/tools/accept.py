#!/usr/bin/env python3
__doc__ = """檢出目標提交並執行驗收。"""

import argparse
import ast
from collections import deque
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
import fnmatch
from functools import partial
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "use"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "gates"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared"))
import commit_lint  # noqa: E402
from file_runner import check_execution, configured_command, file_command  # noqa: E402
from go_runner import configured_go_command, go_red_markers, validate_go_test_args  # noqa: E402
from path_rules import configured_paths, is_test_path  # noqa: E402
from replay_config import checked_config, dispatched_config  # noqa: E402
from pr_gates import CODE_RX, PRIVACY  # noqa: E402
from red_message import (  # noqa: E402
    SUMMARY, bats_failure_names, bats_paths, bats_test_names, has_legacy_python_name, python_failure_names,
    replay_commands, section, summary_failure_details, without_bats_note,
)
import remote_suite  # noqa: E402
import tool_paths  # noqa: E402

ROOT = Path(tool_paths.clone_dir() or os.getcwd())

NOREPLY = re.compile(r"[^@\s]+@users\.noreply\.github\.com")
COMMIT_PRIVACY = (
    *PRIVACY.values(),
    re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{8,}|github_pat_[A-Za-z0-9_]{8,})"),
)
HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")
DISCOVER_VALUE = {"-s": "start", "--start-directory": "start", "-p": "pattern", "--pattern": "pattern",
                  "-t": "top", "--top-level-directory": "top", "-k": "k", "--durations": "durations"}
CASE_LINE = re.compile(
    r"""^(?:[ \t]*@test[ \t]+("(?:\\.|[^"\\\n])*"|'[^'\n]*'|\S+)|func[ \t]+(Test\w*)[ \t]*\()""", re.M)
RED_LINE = re.compile(r"^Red:\s*([0-9a-f]{7,40})\s*$", re.M)
REPLAY_DIR = "replay"
REPLAY_TIMEOUT = 1800
REPLAY_RETRIES = 2
REPLAY_TAIL = 20
RESULT_LINE = re.compile(r"^(Ran \d+ tests? in .*|OK\b.*|FAILED\b.*|NO TESTS RAN\b.*|=+ .*\d+ (?:passed|failed|error).* =+)$",
                         re.M)
REPLAY_ENV_KEEP = {"PATH", "HOME", "LANG", "LANGUAGE", "TZ", "USER", "LOGNAME", "TERM"}
REMOTE_ENV_KEEP = REPLAY_ENV_KEEP | {"MALLOC_ARENA_MAX"}
REMOTE_RUN_PY = r"""
import json, os, shutil, subprocess, sys, tempfile
keep, timeout, commands = json.loads(sys.argv[1])
env = {k: v for k, v in os.environ.items() if k in keep or k.startswith("LC_")}
env["TMPDIR"] = tempfile.gettempdir()
results = []
for where, extra, argv in commands:
    try:
        proc = subprocess.run(argv, cwd=where, env={**env, **extra}, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                              encoding="utf-8", errors="replace", timeout=timeout)
        results.append(["done", proc.returncode, proc.stdout])
    except subprocess.TimeoutExpired:
        results.append(["timeout", -1, ""])
    except OSError as exc:
        name = argv[0]
        outside = os.path.isabs(name) or "/" not in name
        missing = outside and shutil.which(name, path=env.get("PATH")) is None
        results.append(["missing" if missing else "error", -1, exc.strerror or str(exc)])
print(json.dumps(results))
"""


class ReplayEnvironmentError(Exception):
    def __init__(self, cause, mask=str):
        super().__init__(mask(str(cause)))
        self.exit_code = cause.exit_code


def replay_env(extra):
    env = {k: v for k, v in os.environ.items() if k in REPLAY_ENV_KEEP or k.startswith("LC_")}
    env.update(extra)
    return env


def run_command(cmd, cwd=ROOT, extra=None, merge=False, timeout=None, hermetic=False):
    env = replay_env({}) if hermetic else os.environ.copy()
    if cmd[0] == "gh":
        if not env.get("GH_TOKEN"):
            raise ValueError("驗收 PR 須透過 GH_TOKEN 指定帳號")
    else:
        env.pop("GH_TOKEN", None)
        env.pop("GITHUB_TOKEN", None)
    if extra is not None:
        env = {k: v for k, v in env.items() if not k.startswith("GIT_")}
        env.update(extra)
    streams = {"stdout": subprocess.PIPE, "stderr": subprocess.STDOUT} if merge else {"capture_output": True}
    return subprocess.run(
        cmd, cwd=cwd, env=env, text=True, encoding="utf-8", errors="replace",
        check=False, timeout=timeout, **streams,
    )


def require(run, cmd, error):
    result = run(cmd)
    if result.returncode:
        raise ValueError(error)
    return result.stdout.strip()


def checkout(args, run):
    dirs = require(
        run, ["git", "rev-parse", "--path-format=absolute", "--git-dir", "--git-common-dir"],
        "無法辨識 Git 工作樹",
    ).splitlines()
    if len(dirs) != 2 or not all(Path(directory).is_absolute() for directory in dirs):
        raise ValueError("無法辨識 Git 工作樹")
    if Path(dirs[0]).resolve() == Path(dirs[1]).resolve():
        raise ValueError("不得在主工作樹執行驗收")

    if require(run, ["git", "status", "--porcelain"], "無法確認工作樹狀態"):
        raise ValueError("工作樹含有未提交或未追蹤檔案")

    if args.pr is None:
        target = require(
            run, ["git", "rev-parse", "--verify", f"refs/heads/{args.branch}^{{commit}}"],
            "無法解析本機分支",
        )
        base = None
    else:
        payload = require(
            run, ["gh", "pr", "view", str(args.pr), "--json", "headRefOid,baseRefName"],
            "無法讀取 PR",
        )
        try:
            metadata = json.loads(payload)
        except json.JSONDecodeError:
            raise ValueError("PR 資訊無法用於驗收：JSON 格式錯誤") from None
        if not isinstance(metadata, dict) or not all(
            isinstance(metadata.get(key), str) and metadata[key]
            for key in ("headRefOid", "baseRefName")
        ):
            raise ValueError("PR 資訊無法用於驗收：缺少有效的目標提交或基底分支")
        target = metadata["headRefOid"]
        base = f"refs/remotes/origin/{metadata['baseRefName']}"

    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", target):
        raise ValueError("目標提交格式錯誤")
    if args.pr is not None:
        require(run, ["git", "fetch", "origin", f"refs/pull/{args.pr}/head"], "無法取得 PR 提交")
        fetched = require(run, ["git", "rev-parse", "--verify", "FETCH_HEAD"], "無法解析 PR 提交")
        if fetched != target:
            raise ValueError("PR 提交已變更，請重新驗收")

    switched = run(["git", "switch", "--detach", target])
    if switched.returncode:
        raise ValueError(f"無法檢出目標提交（git 退出碼 {switched.returncode}）")
    head = require(run, ["git", "rev-parse", "--verify", "HEAD"], "無法讀取 HEAD")
    if head != target:
        raise ValueError("HEAD 與目標提交不符")
    base = args.base or base
    remote = re.fullmatch(r"(?:refs/remotes/)?origin/(.+)", base)
    if remote:
        branch = remote.group(1)
        if any(c in branch for c in ":*"):
            raise ValueError("基底分支格式錯誤")
        refspec = f"refs/heads/{branch}:refs/remotes/origin/{branch}"
        require(run, ["git", "fetch", "origin", refspec], "無法更新基底分支")
    return base


def run_checks(run, base):
    python = [sys.executable, "-I"]
    discover = [*python, "-m", "unittest", "discover", "-s"]
    commits = f"{base}..HEAD"
    checks = (
        ("herdr-tracks 測試", [*discover, "herdr-tracks/tests"], None),
        ("worktree-tools 測試", [*discover, "worktree-tools/tests"], None),
        ("隱私掃描", [*python, "herdr-tracks/tests/test_privacy.py"], None),
        ("ghscan", [*python, "herdr-tracks/use/ghscan.py"], None),
        ("提交作者使用 noreply", ["git", "log", "--format=%ae", commits, "--"],
         lambda output: all(NOREPLY.fullmatch(email) for email in output.splitlines())),
        ("無追蹤的 .pyc", ["git", "ls-files", "--", ":(glob)**/*.pyc"], lambda output: not output),
        ("提交訊息無個資字串", ["git", "log", "--format=%B", commits, "--"],
         lambda output: not any(pattern.search(output) for pattern in COMMIT_PRIVACY)),
    )
    all_passed = True
    for label, cmd, validate in checks:
        try:
            result = run(cmd)
            passed = result.returncode == 0 and (validate is None or validate(result.stdout.strip()))
        except OSError:
            passed = False
        all_passed &= passed
        print(f"{'通過' if passed else '不通過'}：{label}")
    print("驗收通過" if all_passed else "驗收不通過")
    return 0 if all_passed else 1


def git_in(repo, *args):
    result = run_command(["git", *args], cwd=repo, extra={})
    if result.returncode:
        raise ValueError(f"git {args[0]} 失敗：{(result.stderr or result.stdout).strip()[:200]}")
    return result.stdout if "-z" in args else result.stdout.strip()


def changed_lines(repo, red, where):
    diff = git_in(repo, "diff", "-U0", "--no-color", "--no-ext-diff", f"{red}^", red, "--", where)
    lines, path = {}, None
    for line in diff.splitlines():
        if line.startswith("+++ "):
            path = line[6:] if line.startswith("+++ b/") else None
            continue
        hunk = HUNK.match(line)
        if hunk and path:
            start, count = int(hunk.group(1)), int(hunk.group(2) or 1)
            lines.setdefault(path, set()).update(range(start, start + max(count, 1)))
    return lines


def changed_tests(repo, red, path, touched=None):
    try:
        tree = ast.parse(git_in(repo, "show", f"{red}:{path}"))
    except (ValueError, SyntaxError):
        if touched is None:
            raise ValueError(f"{red} 無法解析 {path}")
        return []
    return [f"*.{node.name}.{item.name}" for node in tree.body if isinstance(node, ast.ClassDef)
            for item in node.body
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name.startswith("test")
            and (touched is None or touched & set(range(item.lineno, item.end_lineno + 1)))]


def discover_options(argv):
    if argv[2:5] != ["-m", "unittest", "discover"]:
        return None
    opts, positional, keep, toks, i = {}, [], [], argv[5:], 0
    while i < len(toks):
        tok = toks[i]
        if tok.startswith("-k") and tok != "-k":
            toks[i:i + 1] = ["-k", tok[2:].removeprefix("=")]
            tok = "-k"
        if tok in DISCOVER_VALUE:
            if i + 1 >= len(toks):
                return None
            key = DISCOVER_VALUE[tok]
            if key == "k":
                pattern = toks[i + 1]
                opts.setdefault("k", []).append(pattern if "*" in pattern else f"*{pattern}*")
            else:
                opts[key] = toks[i + 1]
            if key not in ("pattern", "k"):
                keep += toks[i:i + 2]
            i += 2
            continue
        if not tok.startswith("-"):
            positional.append(tok)
        keep.append(tok)
        i += 1
    if len(positional) > 1:
        return None
    opts.setdefault("start", positional[0] if positional else ".")
    return opts, keep


def hint_tests(repo, red, path, touched=None):
    try:
        tree = ast.parse(git_in(repo, "show", f"{red}:{path}"))
    except (ValueError, SyntaxError):
        if touched is None:
            raise ValueError(f"{red} 無法解析 {path}")
        return []
    classes = {}
    mixins = {"object"}
    for node in tree.body:
        if not isinstance(node, ast.ClassDef):
            continue
        methods = {}
        if all(isinstance(base, ast.Name) and base.id in mixins for base in node.bases):
            mixins.add(node.name)
        for base in reversed(node.bases):
            if isinstance(base, ast.Name):
                methods.update(classes.get(base.id, {}))
        for item in node.body:
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name.startswith("test"):
                methods[item.name] = item
        classes[node.name] = methods

    def first_line(item):
        if item.decorator_list:
            return item.decorator_list[0].lineno
        return item.lineno

    return [f"*.{cls}.{item.name}" for cls, methods in classes.items() if cls not in mixins
            for item in methods.values()
            if touched is None or touched & set(range(first_line(item), item.end_lineno + 1))]


class DiscoveryParser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError(message)


def hint_options(argv):
    if argv[2:5] != ["-m", "unittest", "discover"]:
        return None
    parser = DiscoveryParser(add_help=False, argument_default=argparse.SUPPRESS)
    parser.add_argument("-s", "--start-directory", dest="start")
    parser.add_argument("-p", "--pattern")
    parser.add_argument("-t", "--top-level-directory", dest="top")
    for key in ("start", "pattern", "top"):
        parser.add_argument(key, nargs="?")
    parser.add_argument("-k", action="append")
    parser.add_argument("--durations")
    for flag in ("verbose", "quiet", "failfast", "catch", "buffer"):
        short = "-" + flag[0]
        parser.add_argument(short, "--" + flag, dest="flags", action="append_const", const=short)
    parser.add_argument("--locals", dest="flags", action="append_const", const="--locals")
    try:
        opts = vars(parser.parse_args(argv[5:]))
    except (ValueError, argparse.ArgumentError):
        return None
    if "k" in opts:
        opts["k"] = [p if "*" in p else f"*{p}*" for p in opts["k"]]
    opts.setdefault("start", ".")
    keep = ["-s", opts["start"], *opts.pop("flags", [])]
    if "top" in opts:
        keep.extend(["-t", opts["top"]])
    if "durations" in opts:
        keep.extend(["--durations", opts["durations"]])
    return opts, keep


def discovery_module(path, top):
    return os.path.splitext(os.path.relpath(path, top))[0].replace(os.sep, ".")


def selected_tests(names, path, top, filters):
    module = discovery_module(path, top)
    return [name for name in names
            if any(fnmatch.fnmatchcase(module + name[1:], pattern) for pattern in filters)]


def shown(where, env, argv):
    head = "python3" if argv[0] == sys.executable else argv[0]
    words = [f"{key}={value}" for key, value in env.items()] + [head, *argv[1:]]
    return (f"cd {shlex.quote(where)} && " if where else "") + shlex.join(words)


def narrow(repo, red, commands, runner, *, for_hint=False):
    parse_options = hint_options if for_hint else discover_options
    collect_tests = hint_tests if for_hint else changed_tests
    runs = []
    tests = set()
    unmatched = []
    fallback = []
    for line, (where, env, argv) in commands:
        found = parse_options(argv)
        narrowed = []
        if found:
            opts, keep = found
            start = os.path.normpath(os.path.join(where or ".", opts["start"]))
            top = os.path.join(where, opts["top"]) if "top" in opts else start
            for path, touched in sorted(changed_lines(repo, red, start).items()):
                base = os.path.basename(path)
                if not fnmatch.fnmatchcase(base, opts.get("pattern", "test*.py")):
                    continue
                names = collect_tests(repo, red, path, touched)
                if "k" in opts:
                    names = selected_tests(names, path, top, opts["k"])
                if names:
                    tests.update((path, name) for name in names)
                    if for_hint:
                        module = discovery_module(path, top)
                        names = [module + "[.*]" + name[2:] for name in names]
                    ks = [part for name in names for part in ("-k", name)]
                    if runner:
                        narrowed.append(("", env, [*runner, path]))
                    else:
                        narrowed.append((where, env, [*argv[:5], *keep, "-p", base, *ks]))
        missed = found and "k" in opts and not narrowed
        if runner and not narrowed:
            if found:
                paths = [opts.get("pattern", "")]
                where = start
            else:
                paths = [arg.split("::")[0] for arg in argv if arg.split("::")[0].endswith((".py", ".bats"))]
            if not paths or not all(paths):
                raise ValueError("無法執行：找不到可交給執行器的測試檔")
            narrowed = [("", env, [*runner, os.path.join(where, path)]) for path in paths]
        batch = narrowed or [(where, env, argv)]
        if missed:
            unmatched.append(line)
            fallback.extend(batch)
        else:
            runs.extend(batch)
    actual = [(shlex.join(run[2]) if runner else shown(*run), run) for run in runs or fallback]
    return actual, tests, unmatched


def commit_hints(repo, sha, message):
    for command in replay_commands(message):
        line, (where, env, argv) = command
        found = hint_options(argv)
        if not found or "k" not in found[0]:
            continue
        opts, keep = found
        runs, changed, _ = narrow(repo, sha, [command], None, for_hint=True)
        if not changed:
            discovery = [*argv[:5], *keep, "-p", opts.get("pattern", "test*.py")]
            runs, changed, _ = narrow(repo, sha, [(line, (where, env, discovery))], None, for_hint=True)
        if not changed:
            continue
        start = os.path.normpath(os.path.join(where, opts["start"]))
        top = os.path.join(where, opts["top"]) if "top" in opts else start
        files = git_in(repo, "ls-tree", "-r", "--name-only", "-z", sha, "--", start)
        paths = set(files.split("\0"))
        for path in sorted(paths):
            if not path.endswith(".py") or not fnmatch.fnmatchcase(os.path.basename(path), opts.get("pattern", "test*.py")):
                continue
            parents = Path(path).relative_to(start).parents
            if any(str(Path(start) / parent / "__init__.py") not in paths for parent in parents if parent.parts):
                continue
            try:
                names = hint_tests(repo, sha, path)
            except ValueError:
                continue
            selected = selected_tests(names, path, top, opts["k"])
            if any((path, name) not in changed for name in selected):
                yield from (line for line, _ in runs)
                break


def snapshot_tests(repo, sha, paths):
    files = git_in(repo, "ls-tree", "-r", "--name-only", "-z", sha, "--", *sorted(paths))
    return {(path, name) for path in files.split("\0") if path in paths
            for name in changed_tests(repo, sha, path)}


def retraction(repo, red, green, tests, premises):
    if not tests or not premises:
        return None
    paths = {path for path, _ in tests}
    if tests & snapshot_tests(repo, green, paths):
        return None
    author = git_in(repo, "log", "-1", "--format=%ae", red)
    history = git_in(repo, "rev-list", "--first-parent", "--ancestry-path", f"{red}..{green}")
    for sha in history.splitlines():
        present = tests & snapshot_tests(repo, f"{sha}^", paths)
        if not present:
            continue
        if present == tests and sha in premises and git_in(repo, "log", "-1", "--format=%ae", sha) == author:
            return sha
        return None
    return None


def named_tests(repo, sha, paths):
    found = {}
    files = git_in(repo, "ls-tree", "-r", "--name-only", "-z", sha, "--", *sorted(paths))
    for path in files.split("\0"):
        if path not in paths:
            continue
        source = git_in(repo, "show", f"{sha}:{path}")
        if path.endswith(".py"):
            try:
                tree = ast.parse(source)
            except SyntaxError:
                raise ValueError(f"{sha} 無法解析 {path}") from None
            owners = [("", tree.body)]
            owners += [(f"{node.name}.", node.body) for node in tree.body if isinstance(node, ast.ClassDef)]
            for owner, body in owners:
                for item in body:
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name.startswith("test"):
                        found[path, owner + item.name] = ast.dump(item)
            continue
        cases = list(CASE_LINE.finditer(source))
        ends = [case.start() for case in cases[1:]] + [len(source)]
        for case, end in zip(cases, ends):
            found[path, case.group(1) or case.group(2)] = source[case.start():end].strip()
    return found


def red_test_paths(repo, red):
    cfg = configured_paths()
    changed = git_in(repo, "diff", "--no-renames", "--name-only", "-z", f"{red}^", red)
    return {path for path in changed.split("\0") if path and is_test_path(path, cfg)}


def missing_premise_tests(repo, red, premise, target, tests, runs):
    paths = red_test_paths(repo, red)
    expected = set(named_tests(repo, premise, paths))
    if tests and all("-k" in argv for _, (_, _, argv) in runs):
        expected = {(path, name) for path, name in expected if (path, f"*.{name}") in tests}
    return sorted(name for _, name in expected - named_tests(repo, target, paths).keys())


def adopted_premise(repo, red, green, target, premises):
    if not premises:
        return None
    paths = red_test_paths(repo, red)
    if not paths:
        return None
    author = git_in(repo, "log", "-1", "--format=%ae", red)
    history = git_in(repo, "rev-list", "--first-parent", "--ancestry-path", f"{green}..{target}")
    for sha in history.splitlines():
        if sha not in premises or git_in(repo, "log", "-1", "--format=%ae", sha) != author:
            continue
        revised = git_in(repo, "diff", "--no-renames", "--name-only", "-z", f"{sha}^", sha)
        if paths.isdisjoint(revised.split("\0")):
            continue
        before, after = named_tests(repo, f"{red}^", paths), named_tests(repo, red, paths)
        tests = {name for name, body in after.items() if before.get(name) != body} or set(after)
        tests &= named_tests(repo, green, paths).keys()
        return sha if tests and tests <= named_tests(repo, sha, paths).keys() else None
    return None


def _base_sync(repo, sha, parents):
    if len(parents[sha]) != 2 or parents[sha][1] in parents:
        return False
    return not git_in(repo, "show", "--remerge-diff", "--format=", "--raw", "--no-ext-diff", sha)


def replay_pairs(repo, base, target, *, report_replaced=False):
    history = git_in(repo, "rev-list", "--reverse", "--topo-order", "--parents", f"{base}..{target}")
    parents = {sha: rest for sha, *rest in (line.split() for line in history.splitlines())}
    commits = list(parents)
    latest = {}
    replaced = []
    cfg = configured_paths()
    premise_only = True
    premises = set()
    for index, green in enumerate(commits):
        if premise_only and _base_sync(repo, green, parents):
            continue
        message = git_in(repo, "log", "-1", "--format=%B", green)
        if len(parents[green]) == 1 and commit_lint.kind(message) == "premise":
            premises.add(green)
            names = git_in(repo, "diff", "--no-renames", "--name-only", "-z", f"{green}^", green)
            paths = [p for p in names.split("\0") if p]
            if commit_lint.check(message) or not paths or not all(is_test_path(p, cfg) for p in paths):
                raise ValueError(f"{green} 測試調整須說明原因且只改測試檔")
            continue
        premise_only = False
        for ref in RED_LINE.findall(message):
            try:
                red = git_in(repo, "rev-parse", "--verify", f"{ref}^{{commit}}")
            except ValueError:
                red = ref
            if red in latest and latest[red][1] != green:
                replaced.append((red, latest[red][1]))
            latest[red] = (red, green, red in commits[:index])
    if report_replaced:
        for red, old in replaced:
            print(f"紅 {red[:12]} 綠 {old[:12]}：已由後面的提交補齊（綠 {latest[red][1][:12]}）")
    return list(latest.values()), premises, bool(premises) and premise_only


def apply_replay_diff(clone, tmp, patch, tests):
    with tempfile.NamedTemporaryFile(dir=tmp, delete=False) as body:
        body.write(patch.encode())
    result = run_command(
        ["git", "apply", "--index", "--unidiff-zero", body.name], cwd=clone, hermetic=True,
    )
    if result.returncode:
        raise ValueError("本文 diff 無法套用")
    changes = git_in(clone, "diff", "--cached", "--raw", "--no-renames", "-z").split("\0")[:-1]
    if not changes:
        raise ValueError("本文 diff 沒有生效")
    cfg = configured_paths()
    test_paths = {path for path, _ in tests}
    for meta, path in zip(changes[::2], changes[1::2]):
        old, new, _, _, status = meta[1:].split()
        if (status != "M" or old != new or old not in {"100644", "100755"}
                or path in test_paths or is_test_path(path, cfg, refactor=True) or not CODE_RX.search(path)):
            raise ValueError("本文 diff 只能修改既有程式檔")


def create_clone(repo, directory):
    clone, tmp = os.path.join(directory, "repo"), os.path.join(directory, "tmp")
    os.mkdir(tmp)
    git_in(repo, "clone", "--shared", "--no-checkout", "-q", repo, clone)
    return clone, tmp


def prepare_snapshot(clone, tmp, sha, patch, tests):
    git_in(clone, "checkout", "-q", "--detach", "-f", sha)
    git_in(clone, "clean", "-qfdx")
    if patch is not None:
        apply_replay_diff(clone, tmp, patch, tests)
    return Path(clone).resolve()


def snapshot_command(clone_root, where, argv, runner, go_runner):
    run_cwd = Path(clone_root, where).resolve() if where else clone_root
    if not run_cwd.is_relative_to(clone_root):
        raise ValueError(f"無法執行：目錄超出快照範圍（{where}）")
    if argv[:2] == ["go", "test"]:
        for package in validate_go_test_args(argv[2:]):
            if not (run_cwd / package).resolve().is_relative_to(clone_root):
                raise ValueError(f"無法執行：Go 套件超出快照範圍（{package}）")
        if go_runner:
            argv = [*go_runner, *argv[2:]]
    elif runner:
        argv = file_command(runner, clone_root, argv[-1])
    return run_cwd, argv


def snapshot_result(results):
    code = next((line_code for line_code, _ in results if line_code), 0)
    return code, "\n".join(output for _, output in results), results


def remote_results(clone, plan, rcfg):
    lines = []
    spec = json.dumps([sorted(REMOTE_ENV_KEEP), REPLAY_TIMEOUT, plan])
    try:
        result = remote_suite.run_remote(
            clone, ["python3", "-I", "-c", REMOTE_RUN_PY, spec], rcfg,
            timeout=REPLAY_TIMEOUT * len(plan) + 60, on_line=lambda line, mask: lines.append((line, mask)),
        )
        try:
            line, mask = lines[-1]
            results = json.loads(line)
        except (IndexError, ValueError):
            raise remote_suite.RemoteTestError(
                f"遠端重跑結果不完整（退出碼 {result['returncode']}）：{result['stderr'].strip()[-1500:]}"
            ) from None
        for (_, _, argv), (status, _, detail) in zip(plan, results, strict=True):
            if status == "missing":
                raise remote_suite.RemoteTestError(f"遠端測試機無法執行 {argv[0]}：{detail}")
    except remote_suite.RemoteTestError as exc:
        raise ReplayEnvironmentError(exc) from exc
    return results, mask


def run_remote_at(clone, tmp, rcfg, sha, commands, runner, go_runner=None, *, patch=None, tests=()):
    with rcfg["prepare"]:
        clone_root = prepare_snapshot(clone, tmp, sha, patch, tests)
    plan = []
    for _, (where, env, argv) in commands:
        run_cwd, argv = snapshot_command(clone_root, where, argv, runner, go_runner)
        plan.append([str(run_cwd.relative_to(clone_root)), env,
                     ["python3" if arg == sys.executable else arg for arg in argv]])
    received, mask = remote_results(clone, plan, rcfg)
    results = []
    for (_, _, argv), (status, code, output) in zip(plan, received, strict=True):
        if status == "timeout":
            if runner:
                raise ValueError("無法執行：測試執行器逾時")
            output = f"逾時（{REPLAY_TIMEOUT} 秒）"
        elif status == "error":
            output = f"無法執行 {argv[0]}：{output}"
            if runner:
                raise ValueError(output)
        elif runner:
            check_execution(code, output)
        results.append((code, output))
    code, output, results = snapshot_result(results)
    return code, output, results, mask(output)


def run_at(clone, tmp, sha, commands, runner, go_runner=None, *, patch=None, tests=()):
    clone_root = prepare_snapshot(clone, tmp, sha, patch, tests)
    results = []
    for _, (where, env, argv) in commands:
        run_cwd, argv = snapshot_command(clone_root, where, argv, runner, go_runner)
        try:
            result = run_command(argv, cwd=str(run_cwd), extra={**env, "TMPDIR": tmp},
                                 merge=True, timeout=REPLAY_TIMEOUT, hermetic=True)
            line_code, output = result.returncode, result.stdout
            if runner:
                check_execution(line_code, output)
        except subprocess.TimeoutExpired:
            if runner:
                raise ValueError("無法執行：測試執行器逾時") from None
            line_code, output = -1, f"逾時（{REPLAY_TIMEOUT} 秒）"
        except OSError as exc:
            if runner:
                raise ValueError(f"無法執行 {argv[0]}：{exc.strerror or exc}") from exc
            line_code, output = -1, f"無法執行 {argv[0]}：{exc.strerror or exc}"
        results.append((line_code, output))
    code, output, results = snapshot_result(results)
    return code, output, results, output


def red_reason(message, output, repo, red, runs):
    kind, names = summary_failure_details(message)
    if not names:
        if kind == "python" and has_legacy_python_name(message):
            return False, "不符（失敗輸出摘要有測試名稱但缺少失敗結果行）"
        if kind == "go":
            return False, "不符（失敗輸出摘要沒有列出 Go 測試失敗或編譯缺符號）"
        return True, "未比對（失敗輸出摘要沒有列出測試名稱）"
    if kind == "bats":
        declared = []
        for path in bats_paths(message):
            try:
                declared += bats_test_names(git_in(repo, "show", f"{red}:{path}"))
            except ValueError:
                continue
        names = bats_failure_names(section(message, SUMMARY), declared)
        failed = set(bats_failure_names(output, declared))
        seen = [name for name in names if name in failed or without_bats_note(name, declared) in failed]
    elif kind == "go":
        failed = set(go_red_markers(output))
        seen = [name for name in names if name in failed]
    else:
        paths = None

        def valid_path(path):
            nonlocal paths
            if paths is None:
                paths = set(git_in(repo, "ls-tree", "-r", "--name-only", "-z", red).split("\0"))
            return path in paths or any((Path(where) / path).as_posix() in paths for _, (where, _, _) in runs)

        failed = set(python_failure_names(output, valid_path=valid_path))
        seen = [name for name in names if name in failed]
    missing = [name for name in names if name not in seen]
    if kind == "go":
        if missing:
            return False, f"不符（摘要列出的 {'、'.join(missing)} 未出現在紅燈輸出）"
        return True, f"符合（{'、'.join(seen)}）"
    if not seen:
        marker = "not ok" if kind == "bats" else "FAIL／ERROR"
        return False, f"不符（摘要列出的 {'、'.join(names)} 都沒有以 {marker} 出現在紅燈輸出）"
    return True, f"符合（{'、'.join(seen)}）" + (f"；未出現：{'、'.join(missing)}" if missing else "")


def files_without_red(message, repo, red, runs, results):
    return [argv[-1] for (_, (_, _, argv)), (code, output) in zip(runs, results, strict=True)
            if code == 0 or not red_reason(message, output, repo, red, runs)[0]]


def show_side(emit, side, code, output):
    results = "；".join(line.strip() for line in RESULT_LINE.findall(output))
    emit(f"  {side} 退出碼 {code}")
    emit(f"    結果：{results or '輸出沒有 unittest／pytest 結果行'}")
    lines = [line.rstrip() for line in output.splitlines() if line.strip()]
    for line in lines[-REPLAY_TAIL:]:
        emit(f"    | {line}")


def judge_local(pairs, repo, snapshot, judge):
    execute = partial(run_at, *create_clone(repo, snapshot))
    for pair in pairs:
        yield judge(pair, execute, print)


def run_with_retry(work, count, shared):
    limit = min(shared["parallel"], count)
    waiting, running, finished = deque(range(count)), {}, {}
    failures = [0] * count
    cuts = 0
    pool = ThreadPoolExecutor(limit)
    try:
        while waiting or running:
            while waiting and len(running) < limit:
                index = waiting.popleft()
                running[pool.submit(work, index, shared)] = index, limit, cuts
            crowd = len(running)
            lowered = False
            for job in wait(running, return_when=FIRST_COMPLETED).done:
                index, started_limit, started_cuts = running.pop(job)
                error = job.exception()
                if not isinstance(error, ReplayEnvironmentError):
                    finished[index] = job
                    continue
                failures[index] += 1
                if (error.exit_code != remote_suite.RemoteUnavailableError.exit_code
                        or started_limit == 1 and failures[index] > REPLAY_RETRIES):
                    raise error
                waiting.appendleft(index)
                lowered = lowered or started_cuts == cuts
            if lowered:
                cuts += 1
                limit = max(1, min(limit, crowd) // 2)
                shared["connections"].resume()
    finally:
        pool.shutdown(cancel_futures=True)
    return [finished[index] for index in range(count)]


def judge_remote(pairs, repo, snapshot, judge, rcfg):
    def work(index, shared):
        report = []
        with tempfile.TemporaryDirectory(dir=snapshot, ignore_cleanup_errors=True) as directory:
            with shared["prepare"]:
                clone, tmp = create_clone(repo, directory)
            return judge(pairs[index], partial(run_remote_at, clone, tmp, shared), report.append), report

    try:
        with remote_suite.shared_connections(rcfg, snapshot, REPLAY_TIMEOUT + 60) as shared:
            jobs = run_with_retry(work, len(pairs), shared)
            remote_suite.confirm_clean(shared)
    except remote_suite.RemoteTestError as exc:
        raise ReplayEnvironmentError(exc) from exc
    for job in jobs:
        verdict, report = job.result()
        for line in report:
            print(line)
        yield verdict


def replay(args):
    runner = configured_command()
    go_runner = configured_go_command()
    repo, box = os.path.abspath(args.worktree), args.box
    if not os.path.isdir(repo):
        raise ValueError("--worktree 不是目錄")
    if not os.path.isabs(box) or not os.path.isdir(box):
        raise ValueError("--box 須是已存在的絕對路徑目錄")
    target = git_in(repo, "rev-parse", "--verify", f"refs/heads/{args.branch}^{{commit}}")
    if args.head and target != args.head:
        raise ValueError(f"分支 {args.branch} 在 {target}，已不是審查對象 {args.head}")
    base = git_in(repo, "rev-parse", "--verify", f"{args.base}^{{commit}}")
    print(f"目標提交：{target}")
    pairs, premises, premise_only = replay_pairs(repo, base, target, report_replaced=True)
    if premise_only:
        print("只有測試調整，無須重播紅綠快照")
        return 0
    if not pairs:
        raise ValueError(f"{args.base}..{args.branch} 沒有紅綠 commit 對（綠 commit 本文的 Red: 行）")
    try:
        rcfg = remote_suite.load_config(os.environ.get("HERDR_TRACKS_CONFIG"))
    except remote_suite.RemoteTestError as exc:
        raise ReplayEnvironmentError(exc) from exc
    parent = os.path.join(box, REPLAY_DIR)
    os.makedirs(parent, exist_ok=True)
    snapshot = tempfile.mkdtemp(prefix="replay.", dir=parent)
    try:
        cache, locks, guard = {}, {}, threading.Lock()

        def judge(pair, execute, emit):
            red, green, ordered = pair
            head = f"紅 {red[:12]} 綠 {green[:12]}"
            try:
                if not ordered:
                    raise ValueError("Red: 指向的不是本分支上在綠 commit 之前的 commit")
                message = git_in(repo, "log", "-1", "--format=%B", red)
                commands = replay_commands(message)
                is_go = commands[0][1][2][0] == "go"
                has_system = any(argv[0] == "bats" for _, (_, _, argv) in commands)
                if has_system and not runner:
                    raise ValueError("系統測試須設定 [test] command 才能重跑測試檔")
                unmatched = []
                if is_go:
                    if rcfg is None and not go_runner and shutil.which("go") is None:
                        raise ValueError("找不到 go 執行檔，且未設定 test.go_command")
                    runs = []
                    for _, (where, env, argv) in commands:
                        exec_argv = [*go_runner, *argv[2:]] if go_runner else argv
                        runs.append((shown(where, env, exec_argv), (where, env, exec_argv)))
                    tests = set()
                else:
                    runs, tests, unmatched = narrow(repo, red, commands, runner)
                empty = len(unmatched) == len(commands)
                premise = not empty and retraction(repo, red, green, tests, premises)
                if premise:
                    emit(f"{head}：已由 premise 撤回（{premise}）")
                    return None
                adopted = adopted_premise(repo, red, green, target, premises)
            except ValueError as exc:
                emit(f"{head}：不通過\n  無法重跑：{exc}")
                return False

            def run_cached(sha):
                key = (sha, tuple(line for line, _ in runs))
                with guard:
                    lock = locks.setdefault(key, threading.Lock())
                with lock:
                    if key not in cache:
                        if is_go:
                            cache[key] = execute(sha, commands, None, go_runner)
                        else:
                            cache[key] = execute(sha, runs, runner)
                    return cache[key]

            red_code, red_out, red_results, red_shown = run_cached(red)
            green_code, _, _, green_shown = run_cached(adopted or green)
            used = adopted or green
            choice = "premise 已通過" if adopted else "沒有可採用的 premise"
            if adopted and green_code:
                choice = f"premise {adopted} 未通過，退出碼 {green_code}"
                if adopted == target:
                    choice += "；它就是審查對象"
                else:
                    try:
                        missing = missing_premise_tests(repo, red, adopted, target, tests, runs)
                        problem = f"缺少 premise 的測試 {'、'.join(missing)}" if missing else ""
                    except ValueError as exc:
                        problem = str(exc)
                    if problem:
                        choice += f"；未改用審查對象 {target}：{problem}"
                    else:
                        used = target
                        green_code, _, _, green_shown = run_cached(target)
                        choice += "；改用審查對象"
            patches = re.findall(r"^```diff[ \t]*\n(.*?)^```[ \t]*$", message, re.M | re.S)
            if red_code == 0 and patches:
                head += "（附diff）"
                try:
                    if not summary_failure_details(message)[1]:
                        raise ValueError("附 diff 的紅燈摘要沒有列出失敗測試")
                    red_code, red_out, red_results, red_shown = execute(
                        red, commands if is_go else runs, None if is_go else runner,
                        go_runner if is_go else None, patch="".join(patches), tests=tests,
                    )
                except ValueError as exc:
                    emit(f"{head}：不通過\n  無法重跑：{exc}")
                    return False
            matched, reason = red_reason(message, red_out, repo, red, runs)
            if matched and has_system:
                without_red = files_without_red(message, repo, red, runs, red_results)
                if without_red:
                    matched, reason = False, f"不符（{'、'.join(without_red)} 在紅燈沒有摘要列出的失敗）"
            passed = not empty and red_code != 0 and green_code == 0 and matched
            emit(f"{head}：{'通過' if passed else '不通過'}")
            emit(f"  指令：{' ; '.join(dict.fromkeys(line for line, _ in commands))}")
            for line in unmatched:
                emit(f"  沒有選到這筆改到的測試：{line}")
            if empty:
                emit("  -k 與紅燈改動的測試交集為空，該指令未縮小，不能判定通過")
            if [run for _, run in runs] != [run for _, run in commands]:
                emit(f"  實跑：{' ; '.join(line for line, _ in runs)}")
            show_side(emit, "紅", red_code, red_shown)
            emit(f"  紅燈原因：{reason}")
            emit(f"  綠燈採用的提交：{used}（{choice}）")
            show_side(emit, "綠", green_code, green_shown)
            return passed

        if rcfg is None:
            verdicts = list(judge_local(pairs, repo, snapshot, judge))
        else:
            verdicts = list(judge_remote(pairs, repo, snapshot, judge, rcfg))
    finally:
        shutil.rmtree(snapshot, ignore_errors=True)
        try:
            os.rmdir(parent)
        except OSError:
            pass
    active = len(pairs) - verdicts.count(None)
    failed = verdicts.count(False)
    if not active:
        print("紅綠重跑不通過（全部紅燈已撤回）")
        return 1
    if failed:
        print(f"紅綠重跑不通過（{failed}／{active} 組不通過）")
        return 1
    print(f"紅綠重跑通過（{active} 組）")
    return 0


def main(argv=None, *, run=run_command):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--pr", type=int, help="origin 的 PR 編號")
    target.add_argument("--branch", help="本機分支名稱")
    parser.add_argument("--base", help="提交掃描的基底 ref")
    parser.add_argument("--replay", action="store_true", help="逐組重跑紅綠，不檢出、不跑全套")
    parser.add_argument("--config", help="--replay 使用的設定檔")
    parser.add_argument("--worktree", help="--replay 讀取的 worktree")
    parser.add_argument("--box", help="--replay 建立暫時快照的目錄")
    parser.add_argument("--head", help="--replay 的審查對象（40 位 SHA），分支不等於它就拒絕")
    args = parser.parse_args(argv)
    if args.replay:
        if args.branch is None or not args.base or not args.worktree or not args.box:
            parser.error("--replay 須同時指定 --worktree、--branch、--base、--box")
        if args.base.startswith("-"):
            parser.error("基底 ref 不得以連字號開頭")
        if args.head is not None and not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", args.head):
            parser.error("--head 須是完整的提交 SHA")
        try:
            config = checked_config(dispatched_config(args.box, args.worktree), args.config)
            if config is not None:
                os.environ["HERDR_TRACKS_CONFIG"] = config
            return replay(args)
        except ReplayEnvironmentError as exc:
            retry = exc.exit_code == remote_suite.RemoteUnavailableError.exit_code
            print(f"遠端重跑未完成，沒有判定結果（{'可重試' if retry else '須先排除環境問題'}）：{exc}")
            return exc.exit_code
        except (ValueError, OSError) as exc:
            print(f"紅綠重跑不通過：{exc}")
            return 1
    if args.pr is not None and args.pr <= 0:
        parser.error("PR 編號須為正整數")
    if args.base and args.base.startswith("-"):
        parser.error("基底 ref 不得以連字號開頭")
    if args.branch is not None and not args.base:
        parser.error("--branch 須同時指定 --base（PR 的目標分支，例如 origin/agent 或 origin/milestone/vX.Y.0）")
    try:
        base = checkout(args, run)
    except (ValueError, OSError) as exc:
        print(f"驗收不通過：{exc}" if isinstance(exc, ValueError) else "驗收不通過：無法執行檢出指令")
        return 1
    return run_checks(run, base)


if __name__ == "__main__":
    sys.exit(main())
