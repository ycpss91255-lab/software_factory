import argparse
import ast
from collections import Counter
import json
from pathlib import Path
import sys


def snapshot(root):
    files = {}
    if root.is_symlink() or not root.is_dir():
        raise ValueError
    for path in root.rglob("*"):
        if path.is_symlink():
            raise ValueError
        if path.is_file():
            files[path.relative_to(root).as_posix()] = path.read_bytes()
    return files


def inventory(files, paths):
    tests, assertions, skips = Counter(), Counter(), Counter()
    for path in paths:
        tree = ast.parse(files[path])
        for node in ast.walk(tree):
            if isinstance(node, (ast.Name, ast.Attribute)):
                name = node.id if isinstance(node, ast.Name) else node.attr
                if name.lower().startswith(("skip", "xfail", "expectedfailure")):
                    skips[path, ast.dump(node)] += 1
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if node.name.startswith("test"):
                tests[node.name] += 1
            for item in ast.walk(node):
                if isinstance(item, ast.Assert) or (
                    isinstance(item, ast.Call) and
                    getattr(item.func, "attr", getattr(item.func, "id", "")).startswith(("assert", "fail"))
                ):
                    assertions[path, node.name, ast.dump(item)] += 1
    return tests, assertions, skips


def gated(name):
    parts = Path(name).parts
    return bool(set(parts) & {".github", ".claude", ".git", ".githooks", "CODEOWNERS", "conftest.py",
                              "pyproject.toml", "tox.ini", "setup.cfg", "pytest.ini", ".coveragerc",
                              "policy.default.toml", ".gitlab-ci.yml"})


def evaluate(category, before, after, evidence):
    checks = {}

    def check(key, passed, detail=""):
        checks[key] = dict(command=f"lead_decision.py --category {category} ({key})",
                           result=("通過" if passed else "拒絕") + detail, passed=bool(passed))

    changed = {p for p in before.keys() | after.keys() if before.get(p) != after.get(p)}
    paths = set(before) | set(after) if category == "stash_builder" else changed
    scope = evidence["scope"]
    writes = evidence["external_writes"]
    check("scope", paths and isinstance(scope, list) and paths <= set(scope), f"（{len(paths)} 個檔案）")
    check("gates", not any(map(gated, paths)))
    check("reversible", evidence["reversible"] is True)
    check("external_writes", isinstance(writes, list) and set(writes) <= {"push", "comment"})
    if category == "stash_builder":
        issue = evidence["issue"]
        check("worktree", type(issue) is int and issue > 0 and type(evidence["worktree_issue"]) is int
              and issue == evidence["worktree_issue"])
        check("restore", before == after)
        check("no_push", evidence["pushed_uncommitted"] is False and "push" not in writes)
    elif category == "strengthen_tests":
        check("tests_only", before.keys() <= after.keys() and all(
            "tests" in Path(p).parts[:-1] and Path(p).match("test_*.py") for p in paths))
        old, asserts, skips = inventory(before, before.keys() & paths)
        new, now, ignored = inventory(after, after.keys() & paths)
        check("test_count", new and old <= new, f"（{old.total()} → {new.total()}）")
        check("assertions", asserts <= now, f"（{asserts.total()} → {now.total()}）")
        check("skip", ignored <= skips)
        names, replay = evidence["red_names"], evidence["replay"]
        current, _, _ = inventory(after, [p for p in after if Path(p).match("test_*.py")])
        check("red_names", isinstance(names, list) and names and set(names) <= current.keys())
        check("replay", isinstance(replay, dict) and replay.get("green") is True
              and isinstance(replay.get("red"), list) and set(names) <= set(replay["red"]) <= current.keys(),
              "（accept.py --replay）")
    else:
        raise ValueError
    return checks


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--category", required=True)
    parser.add_argument("--before", type=Path, required=True)
    parser.add_argument("--after", type=Path, required=True)
    args = parser.parse_args()
    try:
        checks = evaluate(args.category, snapshot(args.before), snapshot(args.after), json.load(sys.stdin))
    except (ValueError, TypeError, KeyError, SyntaxError, OSError, RecursionError):
        checks = {"input": dict(command="lead_decision.py", result="證據不足或格式錯誤", passed=False)}
    allowed = all(item["passed"] for item in checks.values())
    print(json.dumps(dict(category=args.category, allowed=allowed, checks=checks), ensure_ascii=False))
    return 0 if allowed else 1


if __name__ == "__main__":
    sys.exit(main())
