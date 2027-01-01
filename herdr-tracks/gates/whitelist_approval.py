import ast
import hashlib
import json
import os
import re
import sys
import tomllib
import unittest
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "use"))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shared"))
import evidence  # noqa: E402
from no_comment_lint import git_path  # noqa: E402
from path_rules import is_test_path  # noqa: E402
from policy import LEAD_CHECKS  # noqa: E402

HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
POLICY_NAME = re.compile(r"policy(?:\.[^.]+)*\.toml")
DEFAULT_POLICY = "policy.default.toml"
DATA_FILE = re.compile(r"\.(?:json|ya?ml|ini|cfg|conf)$", re.I)
WHITELIST_TEST = re.compile(r"lead_whitelist|lead_decision|whitelist_approval")
MENTION = re.compile("|".join(["lead_whitelist", "lead_decision", "whitelist_approval", "LEAD_CHECKS",
                               *map(re.escape, LEAD_CHECKS)]))
TEST_HOOKS = {"load_tests", "setUpModule", "tearDownModule"}
FIXTURES = {"setUp", "setUpClass", "asyncSetUp"}
FRAMEWORK = {*dir(unittest.IsolatedAsyncioTestCase), "__test__"}
EFFECTS = {
    "scope": "修改範圍是否限於本 issue",
    "gates": "是否碰到閘門檔案",
    "reversible": "修改是否可還原",
    "external_writes": "對外寫入是否只有推送與留言",
    "tests_only": "是否只修改測試檔",
    "test_count": "測試數量是否減少",
    "assertions": "斷言是否被刪除",
    "skip": "是否新增跳過的測試",
    "red_names": "紅燈失敗的測試名稱是否保留",
    "replay": "紅綠重播是否通過",
    "worktree": "是否在同一個 issue 的工作樹",
    "restore": "檔案是否逐位元組還原",
    "no_push": "未提交的內容是否被推送",
}


class Unreadable(ValueError):
    pass


def _sections(diff):
    sections, current, hunk = [], None, None
    old_left = new_left = 0
    for raw in (diff or "").split("\n"):
        if old_left > 0 or new_left > 0:
            tag = raw[:1] or " "
            if tag == "\\":
                continue
            hunk["lines"].append((tag, raw[1:]))
            old_left -= tag != "+"
            new_left -= tag != "-"
            continue
        match = HUNK.match(raw)
        if raw.startswith("diff --git "):
            current = dict(header=raw, old=None, new=None, binary=False, hunks=[])
            sections.append(current)
        elif current is None:
            continue
        elif match:
            start, count, new_start, new_count = match.groups()
            old_left, new_left = int(count or 1), int(new_count or 1)
            hunk = dict(old=(int(start), old_left), new=(int(new_start), new_left), lines=[])
            current["hunks"].append(hunk)
        elif raw.startswith(("--- ", "+++ ")):
            path = git_path(raw[4:].strip())
            current["old" if raw[0] == "-" else "new"] = None if path == "/dev/null" else path[2:]
        elif raw.startswith(("rename from ", "rename to ")):
            _, side, path = raw.split(" ", 2)
            current["old" if side == "from" else "new"] = git_path(path)
        elif raw.startswith(("Binary files ", "GIT binary patch")):
            current["binary"] = True
    return sections


def _section(sections, path):
    found = [s for s in sections if (s["new"] or s["old"]) == path
             or not (s["new"] or s["old"]) and s["header"].endswith(" b/" + path)]
    return found[0] if len(found) == 1 else None


def _changed_lines(section, tag):
    return [text for hunk in section["hunks"] for kind, text in hunk["lines"] if kind == tag]


def _whole_file(section):
    return len(section["hunks"]) == 1 and (0, 0) in (section["hunks"][0]["old"], section["hunks"][0]["new"])


def _texts(section, change, source):
    if section is None or section["binary"]:
        raise Unreadable
    if any(len(_changed_lines(section, tag)) != change.get(key, 0) for tag, key in (("+", "additions"), ("-", "deletions"))):
        raise Unreadable
    if _whole_file(section):
        return "\n".join(_changed_lines(section, "-")), "\n".join(_changed_lines(section, "+"))
    if source is None:
        raise Unreadable
    lines = source.split("\n")
    for hunk in reversed(section["hunks"]):
        start, count = hunk["new"]
        at = start - 1 if count else start
        lines += [""] * (at + count - len(lines))
        if at < 0 or lines[at:at + count] != [text for tag, text in hunk["lines"] if tag != "-"]:
            raise Unreadable
        lines[at:at + count] = [text for tag, text in hunk["lines"] if tag != "+"]
    return "\n".join(lines), source


def _is_policy(path, cfg):
    name = os.path.basename(path)
    return bool(POLICY_NAME.fullmatch(name)) or name == cfg.get("policy_name")


def _is_rules_file(change, cfg):
    return any(p.endswith(".toml") or _is_policy(p, cfg) for p in _names(change))


def _names(change):
    return [p for p in (change["path"], change.get("previous_filename")) if p]


def source_paths(files, diff, cfg=None):
    cfg = cfg or {}
    sections = _sections(diff)
    out = []
    for change in files:
        if not _is_rules_file(change, cfg) and not any(is_test_path(p, cfg) for p in _names(change)):
            continue
        section = _section(sections, change["path"])
        if section and not section["binary"] and not _whole_file(section):
            if section["hunks"] or change.get("previous_filename"):
                out.append(change["path"])
    return out


def _digest(*texts):
    return hashlib.sha256("\0".join(texts).encode("utf-8", "replace")).hexdigest()[:12]


def _show(value):
    return value if re.fullmatch(r"[\w./-]+", value) else json.dumps(value, ensure_ascii=False)


def _unknown(path, mark):
    return f"{_show(path)} 無法判斷白名單是否放寬（內容 {mark}）", "程式無法確認這次修改是否讓 lead 多了自行決定的權限"


def _rules(text):
    rules = tomllib.loads(text).get("lead_whitelist", {})
    if not isinstance(rules, dict):
        raise ValueError("lead_whitelist 必須是表")
    return rules


def _valid(rule):
    return (isinstance(rule, dict) and set(rule) == {"script", "checks"} and isinstance(rule["script"], str)
            and isinstance(rule["checks"], list) and all(isinstance(c, str) for c in rule["checks"]))


def _policy_items(change, old, new, cfg):
    path = change["path"]
    mark = _digest(old, new)
    try:
        after = _rules(new)
        before = {} if change.get("previous_filename") or not after else _rules(old)
    except (ValueError, RecursionError):
        if any(_is_policy(p, cfg) for p in _names(change)) or "lead_whitelist" in old + new:
            yield _unknown(path, mark)
        return
    prefix = "" if os.path.basename(path) == DEFAULT_POLICY else f"{_show(path)}："
    for name, rule in after.items():
        label = prefix + _show(name)
        previous = before.get(name)
        if name in before and previous == rule:
            continue
        if not _valid(rule) or name in before and not _valid(previous):
            yield f"{label} 設定無法判斷（內容 {mark}）", "程式無法確認這個類別是否放寬"
        elif name not in before:
            checks = "、".join(map(_show, rule["checks"])) or "無"
            yield (f"{label} 新增類別（腳本 {_show(rule['script'])}，檢查 {checks}）",
                   "lead 可自行決定這一類事項，不再逐次詢問")
        else:
            if previous["script"] != rule["script"]:
                yield (f"{label} 檢查腳本由 {_show(previous['script'])} 改為 {_show(rule['script'])}",
                       "改由另一支程式判斷 lead 能否自行決定")
            for check in sorted(set(previous["checks"]) - set(rule["checks"])):
                yield f"{label} 移除 {_show(check)}", f"lead 自行決定前，不再檢查{EFFECTS.get(check, '這一項')}"


def _bound_name(node):
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return [node.name]
    if isinstance(node, (ast.Import, ast.ImportFrom)):
        return [(a.asname or a.name).split(".")[0] for a in node.names]
    if isinstance(node, ast.Assign) and all(isinstance(t, ast.Name) for t in node.targets):
        return [t.id for t in node.targets]
    return []


def _references(node):
    return frozenset(n.id if isinstance(n, ast.Name) else n.attr for n in ast.walk(node)
                     if isinstance(n, (ast.Name, ast.Attribute)))


def _units(text):
    out = []
    for node in ast.parse(text).body:
        names = tuple(_bound_name(node))
        if isinstance(node, ast.ClassDef):
            members, node.body = node.body, []
            out += [(node.name, tuple(_bound_name(m)), ast.dump(m), _references(m)) for m in members]
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                node.names = [alias]
                out.append((None, tuple(_bound_name(node)), ast.dump(node), frozenset()))
            continue
        out.append((None, names, ast.dump(node), _references(node)))
    return out


def _related(units):
    related, names = set(), set()
    while True:
        found = {u for u in units if u not in related
                 and (MENTION.search(u[2]) or u[0] in names or names & u[3])}
        if not found:
            return related
        related |= found
        for owner, bound, _, _ in found:
            names.update(bound)
            if owner and FIXTURES.intersection(bound):
                names.add(owner)


def _holders(units):
    return {name for owner, bound, _, _ in units for name in ((owner,) if owner else bound)}


def _protected(units):
    protected = _related(units)
    while protected:
        used = set().union(*(u[3] for u in protected))
        holders = _holders(protected)
        found = {u for u in units if u not in protected
                 and (used.intersection(u[1])
                      or u[0] in holders and FRAMEWORK.intersection(u[1])
                      or u[0] is None and (holders | TEST_HOOKS).intersection(u[1]))}
        if not found:
            break
        protected |= found
    return protected


def _interferes(unit, protected):
    owner, names, _, _ = unit
    if not protected or owner is not None and owner not in _holders(protected):
        return False
    used = set().union(*(u[3].union(u[1]) for u in protected))
    return not names or "*" in names or bool((used | (FRAMEWORK if owner else TEST_HOOKS)).intersection(names))


def _harmless_addition(unit, old, classes):
    owner, names, _, _ = unit
    if owner is not None and owner not in classes:
        return True
    words = set(re.findall(r"\w+", old))
    return (bool(names) and not words.intersection(names) and not TEST_HOOKS.intersection(names) and "*" not in names
            and (owner is None or all(n.startswith("test") for n in names)))


def _tests_changed(old, new, dedicated):
    try:
        before, after = _units(old), _units(new)
    except (SyntaxError, ValueError, RecursionError):
        return dedicated or bool(MENTION.search(old))
    missing, added = Counter(before) - Counter(after), Counter(after) - Counter(before)
    if not dedicated:
        protected = _protected(before)
        return bool(protected.intersection(missing)) or any(_interferes(u, protected) for u in added)
    if missing:
        return True
    classes = {owner for owner, _, _, _ in before if owner}
    classes |= {names[0] for owner, names, dump, _ in before if owner is None and dump.startswith("ClassDef(")}
    return not all(_harmless_addition(u, old, classes) for u in added)


def _still_runs(change):
    previous = change.get("previous_filename")
    if not previous:
        return True
    return (os.path.dirname(previous) == os.path.dirname(change["path"])
            and all(re.fullmatch(r"test_.*\.py", os.path.basename(p)) for p in (previous, change["path"])))


def _test_items(change, section, source, premises, head):
    path = change["path"]
    dedicated = any(WHITELIST_TEST.search(os.path.basename(p)) for p in _names(change))
    effect = "少了原本保護白名單的測試，之後放寬時不一定會被發現"
    try:
        old, new = _texts(section, change, source)
    except Unreadable:
        if section is None:
            relevant = dedicated or bool(change.get("deletions"))
        else:
            relevant = dedicated or section["binary"] or bool(MENTION.search("\n".join(_changed_lines(section, "-"))))
        if relevant:
            yield f"{_show(path)} 無法判斷白名單測試是否刪改（版本 {head[:12]}）", effect
        return
    if not old.strip():
        return
    mark = _digest(old, new)
    if not _still_runs(change):
        new = ""
    if path.endswith(".py") or str(change.get("previous_filename")).endswith(".py"):
        changed = _tests_changed(old, new, dedicated)
    else:
        changed = bool(change.get("deletions") or not new) and (dedicated or bool(MENTION.search(old)))
    if changed or dedicated and premises.intersection(_names(change)):
        yield f"{_show(path)} 修改或刪除既有白名單測試（內容 {mark}）", effect


def _removed(old, new):
    try:
        return set(_rules(old)) - set(_rules(new))
    except (ValueError, RecursionError):
        return set()


def _moved_items(change, section, removed, head):
    path = change["path"]
    if section is None or section["binary"]:
        if removed:
            yield _unknown(path, head[:12])
        return
    added = "\n".join(_changed_lines(section, "+"))
    if (DATA_FILE.search(path) and "lead_whitelist" in added
            or any(re.search(rf"(?<!\w){re.escape(name)}(?!\w)", added) for name in removed)):
        yield _unknown(path, _digest(added))


def relaxations(pr, cfg, premises=()):
    sections = _sections(pr.get("diff"))
    sources = pr.get("sources") or {}
    head = pr.get("head_sha") or next((c["sha"] for c in reversed(pr.get("commits", [])) if c.get("sha")), "未知")
    out, others, removed = [], [], set()
    for change in pr.get("files", []):
        path = change["path"]
        section = _section(sections, path)
        edited = change.get("additions") or change.get("deletions") or change.get("previous_filename")
        if not edited and not (section and section["binary"]):
            continue
        source = sources.get(path)
        if _is_rules_file(change, cfg):
            try:
                if section and not section["hunks"] and change.get("previous_filename") and source is not None:
                    old = new = source
                else:
                    old, new = _texts(section, change, source)
            except Unreadable:
                out.append(_unknown(path, head[:12]))
                continue
            out += _policy_items(change, old, new, cfg)
            removed |= _removed(old, new)
        elif any(is_test_path(p, cfg) for p in _names(change)):
            out += _test_items(change, section, source, set(premises), head)
        elif not path.endswith(".md"):
            others.append((change, section))
    for change, section in others:
        out += _moved_items(change, section, removed, head)
    return list(dict.fromkeys(out))


def _approved_by(body, item, repo):
    from body_lint import APPROVAL
    prose = "".join(line for _, _, line, code in evidence.markdown_blocks(body.replace("\r\n", "\n")) if not code)
    links = [m.group(0).strip() for m in APPROVAL.finditer(prose)]
    if repo:
        links = [link for link in links if f"github.com/{repo}/issues/".lower() in link.lower()]
    line = (r"^[ \t]*(?:(?:[-*]|\d+[.)])[ \t]+)?" + re.escape(item) + r"[ \t]*(?:（[0-9a-f]{7,40}）)?[ \t]*$")
    return bool(links) and bool(re.search(line, prose, re.M))


def pending(pr, cfg, premises=()):
    items = relaxations(pr, cfg, premises)
    if not items:
        return [], False
    trusted = {str(a).lower() for a in cfg.get("decision_authors", cfg.get("trusted_authors")) or () if a}
    bodies = [c.get("body") or "" for c in [*pr.get("comments", []), *pr.get("issue_decisions", [])]
              if str(c.get("author") or "").lower() in trusted]
    left = [(item, effect) for item, effect in items
            if not any(_approved_by(body, item, pr.get("repo")) for body in bodies)]
    return left, True
