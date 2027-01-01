#!/usr/bin/env python3
import argparse
import ast
import hashlib
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path
import json
import os
import re
import sys
import tomllib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "shared"))
import bounded_run  # noqa: E402
import commit_tdd  # noqa: E402
import tool_paths  # noqa: E402
from path_rules import merge_test_paths  # noqa: E402

EXIT_CONFLICT = 3
MARKER = re.compile(r"^(?:<{7}|>{7}|\|{7})(?: |$)")
USAGE = f"用法：python3 -I {tool_paths.tool('use/merge_base.py')} --worktree <該 issue 的 worktree>"


@dataclass(frozen=True)
class Check:
    expression: str
    line: int = field(compare=False)
    shape: tuple | None = None
    items: tuple = ()

    @classmethod
    def from_node(cls, node):
        expression = ast.dump(node)
        if (isinstance(node, ast.Call) and len(node.args) >= 2
                and getattr(node.func, "attr", "") in {"assertEqual", "assertListEqual",
                                                      "assertSequenceEqual", "assertCountEqual"}):
            for index, arg in enumerate(node.args[:2]):
                if isinstance(arg, ast.List) and not isinstance(node.args[1 - index], ast.List):
                    shape = (ast.dump(node.func), index, ast.dump(node.args[1 - index]),
                             tuple(map(ast.dump, node.args[2:])), tuple(map(ast.dump, node.keywords)))
                    return cls(expression, node.lineno, shape, tuple(map(ast.dump, arg.elts)))
        return cls(expression, node.lineno)


class Refused(Exception):
    pass


class Failed(Exception):
    pass


class Conflicted(Exception):
    def __init__(self, files):
        super().__init__("、".join(files))
        self.files = files


class RedConflict(Conflicted):
    pass


def _subprocess_run(argv, cwd=None, env=None, input=None):
    p = bounded_run.run(argv, cwd=cwd, env=env, input=input, capture_output=True, text=True, errors="replace")
    return p.returncode, p.stdout, p.stderr


class Merge:
    def __init__(self, wt, run, environ):
        self.wt, self.run = wt, run
        self.env = {k: v for k, v in environ.items() if not commit_tdd._DROP.match(k)}
        self.env.update(GIT_TERMINAL_PROMPT="0", GIT_MERGE_AUTOEDIT="no")
        ws = commit_tdd.ws_of(wt, run, self.env)
        rec = commit_tdd.recorded(ws, wt)
        if not rec:
            raise Refused("沒有 lead_run 寫的身分記錄（<ws>/.herdr-tracks/identity/i<issue>-builder.json），"
                          "無法確認要合併的 base 與提交身分，不合併；請由 lead 重新啟動 builder")
        name, email, role, base, self.cfg = rec
        commit_tdd.check_env(environ, name, email)
        if base is None:
            base = self.default_base(ws)
        if not isinstance(base, str) or not commit_tdd.BASE_RX.match(base) or ".." in base:
            raise Refused("身分記錄沒有合法的 base，無法確認要合併的分支，不合併；請 lead 重新派工")
        self.role, self.base, self.target = role, base, f"origin/{base}"
        self.env.update(GIT_AUTHOR_NAME=name, GIT_AUTHOR_EMAIL=email, GIT_COMMITTER_NAME=name, GIT_COMMITTER_EMAIL=email)
        rc, out, _ = self.git("symbolic-ref", "--short", "-q", "HEAD")
        self.branch = out.strip() if rc == 0 else ""
        if not self.branch:
            raise Refused("worktree 的 HEAD 不在任何分支上（detached HEAD），不合併")
        if self.branch in commit_tdd.PROTECTED or self.branch == base:
            raise Refused(f"不在 {self.branch} 上合併；一律在本 issue 的 feature branch")

    def default_base(self, ws):
        with open(commit_tdd.record_path(ws, commit_tdd._issue_of(ws, self.wt)), encoding="utf-8") as f:
            config = json.load(f)["config"]
        with open(config, "rb") as f:
            base = str(((tomllib.load(f).get("workspace") or {}).get("default_branch") or "")).strip()
        if base:
            return base
        rc, out, _ = self.git("symbolic-ref", "--short", "-q", "refs/remotes/origin/HEAD")
        head = out.strip() if rc == 0 else ""
        return head.split("/", 1)[1] if head.startswith("origin/") else None

    def git(self, *args, input=None):
        return self.run(["git", "-C", self.wt, *args], env=self.env, input=input)

    def out(self, *args):
        rc, out, err = self.git(*args)
        if rc != 0:
            raise Failed(f"git {' '.join(args)} 失敗：{err.strip()[:300]}")
        return out

    def rev(self, ref):
        rc, out, _ = self.git("rev-parse", "-q", "--verify", ref)
        return out.strip() if rc == 0 else None

    def subject(self):
        return f"Merge remote-tracking branch '{self.target}' into {self.branch}"

    def execute(self):
        target = self.rev(f"{self.target}^{{commit}}")
        if not target:
            raise Refused(f"讀不到 {self.target}：先 git fetch origin 再執行")
        heads = self.merge_heads()
        if self.role == "test_writer" and not heads:
            raise Refused("tester 只能交接進行中的紅燈測試衝突")
        if heads and heads != [target]:
            raise Refused(f"進行中的 merge（MERGE_HEAD）不是 {self.target} 的目前版本，不提交；"
                          "以 git merge --abort 還原後再執行同一指令")
        if not heads:
            rc, _, _ = self.git("merge-base", "--is-ancestor", target, "HEAD")
            if rc == 0:
                return {"status": "up_to_date", "branch": self.branch, "base": self.target}
            rc, _, _ = self.git("diff", "--cached", "--quiet", "HEAD")
            if rc != 0:
                raise Refused("暫存區有尚未提交的內容，不開始合併；先以 commit_tdd 提交或 git restore --staged 還原")
        tree = self.base_red(target)
        if not heads:
            local = self.names("diff", "--name-only", "--no-renames", "HEAD")
            local += self.names("ls-files", "--others", "--exclude-standard")
            rc, out, err = self.git("merge", "--no-ff", "--no-commit", target)
            if rc != 0 and not (self.rev("MERGE_HEAD") and self.unmerged()):
                raise Failed(f"git merge 失敗：{(err or out).strip()[:300]}")
            record, key = self.local_record()
            record.write_text(json.dumps({"merge": key, "paths": local}), encoding="utf-8")
        left = self.unmerged()
        if tree and self.role == "builder":
            changed = self.names("diff", "--cached", "--name-only", "--no-renames", tree)
            hit = sorted(merge_test_paths(changed + left, self.red_locked(), self.cfg) - self.red_conflicts)
            if hit:
                self.abort_test_edit("暫存內容改了紅燈 commit 的測試檔，與自動合併結果不符", hit, tree)
        if self.red_conflicts:
            result = self.handoff(target, not heads, tree)
            if result:
                return result
        elif self.role == "test_writer":
            raise Refused("沒有可交接的紅燈衝突")
        return self.finish(left)

    def merge_heads(self):
        path = self.out("rev-parse", "--path-format=absolute", "--git-path", "MERGE_HEAD").strip()
        try:
            with open(path, encoding="utf-8") as f:
                return [ln.strip() for ln in f if ln.strip()]
        except FileNotFoundError:
            return []

    def names(self, command, *args):
        return sorted({p for p in self.out(command, "-z", *args).split("\0") if p})

    def unmerged(self):
        return self.names("diff", "--name-only", "--diff-filter=U")

    def blob(self, ref):
        rc, out, _ = self.git("cat-file", "-p", ref)
        return out if rc == 0 else ""

    def markers(self, path):
        sides = {ln for ref in (f"HEAD:{path}", f"MERGE_HEAD:{path}") for ln in self.blob(ref).splitlines()}
        return any(MARKER.match(ln) and ln not in sides for ln in self.blob(f":{path}").splitlines())

    def red_locked(self):
        if not hasattr(self, "_locked"):
            self._locked = (commit_tdd.red_files(self.wt, self.base, self.run, self.env)
                            if self.role in ("builder", "test_writer") else set())
        return self._locked

    def base_red(self, target):
        self.red_conflicts = set()
        if self.role not in ("builder", "test_writer"):
            return None
        locked = self.red_locked()
        rc, out, err = self.git("merge-tree", "--write-tree", "--name-only", "-z", "HEAD", target)
        if rc not in (0, 1) or not out.strip():
            raise Failed(f"git merge-tree 失敗：{err.strip()[:300]}")
        tree, *conflicts = out.partition("\0\0")[0].rstrip("\0").split("\0")
        self.red_conflicts = merge_test_paths(conflicts, locked, self.cfg)
        if not locked:
            return tree
        hit = set()
        stats = self.out("diff", "--numstat", "-z", "--minimal", "--no-renames", "--no-textconv", "HEAD", tree)
        for row in stats.split("\0"):
            if not row:
                continue
            added, deleted, path = row.split("\t", 2)
            if path in locked - self.red_conflicts and (deleted != "0" or added == "0"):
                if deleted != "-" and self.rev(f"{tree}:{path}"):
                    self.red_conflicts.add(path)
                else:
                    hit.add(path)
        if hit:
            raise Refused("紅燈 commit 的測試檔有衝突或非純新增變更：" + "、".join(sorted(hit))
                          + "；builder 不決定紅燈測試檔的合併結果，不合併。已開始的 merge 以 git merge --abort 還原，"
                            "回報 blocked_real，blockers 列出這些檔案，由 lead 上報")
        return tree

    def outside_snapshot(self):
        paths = ["--", ".", *(":(exclude,literal)" + p for p in sorted(self.red_conflicts))]
        digest = hashlib.sha256()
        for args in (("ls-files", "--stage", "-z"), ("ls-files", "--others", "--exclude-standard", "-z"),
                     ("diff", "--binary", "--no-ext-diff", "--no-textconv")):
            digest.update(self.out(*args, *paths).encode())
        return digest.hexdigest()

    def resolution(self):
        files = sorted(self.red_conflicts)
        if self.unmerged_red() or self.out("diff", "--name-only", "-z", "--", *files):
            raise Refused("紅燈測試檔尚未完整暫存")
        return self.red_index()

    def red_index(self):
        return self.out("ls-files", "--stage", "-z", "--", *sorted(self.red_conflicts))

    def unmerged_red(self):
        return self.red_conflicts.intersection(self.unmerged())

    def handoff(self, target, starting, tree):
        path = Path(self.out("rev-parse", "--absolute-git-dir").strip()) / "red-conflict.json"
        key = [self.rev("HEAD"), target, sorted(self.red_conflicts), (path.parent / "MERGE_HEAD").stat().st_ctime_ns]
        if starting:
            state = {"merge": key, "outside": self.outside_snapshot(), "initial": self.red_index()}
            path.write_text(json.dumps(state), encoding="utf-8")
            raise RedConflict(sorted(self.red_conflicts))
        state = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        if state.get("merge") != key:
            reason = "紅燈交接不屬於目前的合併" if state else "缺少紅燈衝突交接記錄"
            if self.role == "builder":
                changed = self.names("diff", "--cached", "--name-only", "--no-renames", tree)
                edited = self.red_conflicts.intersection(changed) - self.unmerged_red()
                if edited:
                    self.abort_test_edit(reason, sorted(edited), tree)
            raise Refused(reason + "：" + "、".join(sorted(self.red_conflicts)))
        if self.role == "test_writer":
            if "resolved" in state or state["outside"] != self.outside_snapshot():
                raise Refused("已交接或 tester 改動了紅燈衝突以外的檔案")
            state["resolved"] = self.resolution()
            for file in self.red_conflicts:
                self.check_tests(file)
            path.write_text(json.dumps(state), encoding="utf-8")
            return {"status": "resolved", "files": sorted(self.red_conflicts)}
        if "resolved" not in state and state.get("initial") == self.red_index():
            raise RedConflict(sorted(self.red_conflicts))
        if state.get("resolved") != self.red_index() or self.out("diff", "--name-only", "-z", "--", *sorted(self.red_conflicts)):
            self.abort_test_edit("紅燈測試檔與 tester 交接版本不符", sorted(self.red_conflicts), tree)
        return None

    def local_record(self):
        directory = Path(self.out("rev-parse", "--absolute-git-dir").strip())
        key = [self.rev("HEAD"), self.rev("MERGE_HEAD"), (directory / "MERGE_HEAD").stat().st_ctime_ns]
        return directory / "merge-local.json", key

    def abort_test_edit(self, reason, files, tree):
        record, key = self.local_record()
        state = json.loads(record.read_text(encoding="utf-8")) if record.exists() else {}
        if state.get("merge") == key:
            local = set(state["paths"])
            staged = self.names("diff", "--cached", "--name-only", "--no-renames", "HEAD")
            saved = local.intersection(staged)
            if saved:
                self.out("--literal-pathspecs", "restore", "--staged", "--", *sorted(saved))
        for source in ("HEAD", tree):
            deleted = self.names("diff", "--cached", "--name-only", "--no-renames", "--diff-filter=D", source)
            if deleted:
                copies = set(deleted).intersection(self.names("ls-files", "--others"))
                if copies:
                    self.out("--literal-pathspecs", "restore", "--source", source,
                             "--staged", "--worktree", "--", *sorted(copies))
        staged = self.names("diff", "--cached", "--name-only", "--no-renames", "--diff-filter=AMT", "HEAD")
        dirty = set(staged).intersection(self.names("diff", "--name-only", "--no-renames"))
        if dirty:
            self.out("--literal-pathspecs", "restore", "--worktree", "--", *sorted(dirty))
        self.out("merge", "--abort")
        raise Refused(reason + "：" + "、".join(files) + "；已執行 git merge --abort 還原，請交由寫測試的 tester 處理")

    def check_tests(self, file):
        if self.markers(file) or not self.rev(":" + file):
            raise Refused("紅燈測試檔缺失或仍有衝突標記")

        def checks(ref):
            code = self.blob(f"{ref}:{file}")
            if not file.endswith(".py"):
                return {(): [line.strip() for line in code.splitlines() if re.search(r"assert|expect|test\(", line)]}
            try:
                tree = ast.parse(code)
            except SyntaxError as e:
                raise Refused(f"{file} 語法錯誤：{e.msg}") from e
            result = defaultdict(list)
            definitions = Counter()
            test_scopes = set()

            def visit(node, scope):
                if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                    scope += (node.name,)
                    definitions[scope] += 1
                    if node.name.startswith("test"):
                        result[scope].append(None)
                        test_scopes.update(scope[:i] for i in range(1, len(scope) + 1))
                if isinstance(node, ast.Assert) or (isinstance(node, ast.Call) and
                        getattr(node.func, "attr", getattr(node.func, "id", "")).startswith(("assert", "raises", "fail"))):
                    result[scope].append(Check.from_node(node))
                for child in ast.iter_child_nodes(node):
                    visit(child, scope)
            visit(tree, ())
            if not ref:
                for scope, count in definitions.items():
                    if count > 1 and scope in test_scopes:
                        raise Refused(f"{file} 同名定義覆蓋測試：{'.'.join(scope)}")
            return result

        ancestor = checks(self.out("merge-base", "HEAD", "MERGE_HEAD").strip())
        ours, theirs, resolved = checks("HEAD"), checks("MERGE_HEAD"), checks("")
        for scope in ours.keys() | theirs.keys():
            original = ancestor.get(scope, [])
            left, right = ours.get(scope, []), theirs.get(scope, [])
            missing = self.missing_checks(original, left, right, resolved.get(scope, []))
            if missing:
                lines = sorted({check.line for check in missing if isinstance(check, Check)})
                location = "、".join(f"第 {line} 行" for line in lines)
                raise Refused(f"{file} 未保留雙方測試與斷言：{'.'.join(scope)} {location}")

    @staticmethod
    def missing_checks(original, left, right, resolved):
        def replacements(side):
            changes = {}
            for tag, i, j, start, end in SequenceMatcher(None, original, side, autojunk=False).get_opcodes():
                if tag == "replace" and j - i == end - start:
                    changes.update(enumerate(side[start:end], i))
                elif tag == "replace":
                    for index in range(i, j):
                        old = original[index]
                        if isinstance(old, Check) and old.shape:
                            matches = [c for c in side[start:end] if isinstance(c, Check) and c.shape == old.shape]
                            if len(matches) == 1 and sum(isinstance(c, Check) and c.shape == old.shape
                                                         for c in original[i:j]) == 1:
                                changes[index] = matches[0]
            return changes

        base, ours, theirs = map(Counter, (original, left, right))
        common = ours & theirs & base
        required = (ours - base) | (theirs - base)
        available = Counter(resolved)
        if not common <= available:
            return common - available
        available -= common
        if required <= available:
            return Counter()
        first, second = replacements(left), replacements(right)
        for index in sorted(first.keys() & second.keys()):
            a, b = first[index], second[index]
            if a == b or not required[a] or not required[b]:
                continue
            old = original[index]
            if isinstance(old, Check) and old.shape:
                if not (isinstance(a, Check) and isinstance(b, Check) and old.shape == a.shape == b.shape):
                    continue
                before, one, two = (Counter(check.items) for check in (old, a, b))
                needed = (before & one & two) + ((one - before) | (two - before))
                for candidate in available - (required - Counter((a, b))):
                    if (isinstance(candidate, Check) and candidate.shape == old.shape
                            and needed <= Counter(candidate.items)):
                        required[a] -= 1
                        required[b] -= 1
                        available[candidate] -= 1
                        break
                continue
            for missing, chosen in ((a, b), (b, a)):
                if available[missing] < required[missing] and available[chosen]:
                    required[missing] -= 1
                    required[chosen] -= 1
                    available[chosen] -= 1
                    break
        return required - available

    def finish(self, left):
        if left:
            raise Conflicted(left)
        mb = self.out("merge-base", "HEAD", "MERGE_HEAD").strip()
        ours = set(self.names("diff", "--name-only", "--no-renames", mb, "HEAD"))
        theirs = set(self.names("diff", "--name-only", "--no-renames", mb, "MERGE_HEAD"))
        extra = sorted(set(self.names("diff", "--cached", "--name-only", "--no-renames", "HEAD")) - theirs)
        if extra:
            raise Refused(f"暫存內容含 {self.target} 沒有帶進的變更：" + "、".join(extra)
                          + "；merge commit 只放合併結果，其他修改另以 commit_tdd 提交（git restore --staged <檔案> 移出），不提交")
        marked = sorted(p for p in ours & theirs if self.markers(p))
        if marked:
            raise Refused("暫存內容仍有衝突標記（<<<<<<<、>>>>>>>、|||||||）：" + "、".join(marked)
                          + "；編輯解完後 git add 再執行同一指令，不提交")
        subject = self.subject()
        rc, out, err = self.git("commit", "--cleanup=strip", "-F", "-", input=subject + "\n")
        if rc != 0:
            raise Failed(f"git commit 失敗：{(err or out).strip()[:300]}")
        return {"status": "merged", "branch": self.branch, "sha": self.out("rev-parse", "HEAD").strip(), "subject": subject}


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        print(json.dumps({"status": "refused", "reason": f"參數不符：{message}；只收 --worktree"}, ensure_ascii=False))
        sys.exit(2)


def main(argv=None, run=None, environ=None):
    ap = _Parser(description=USAGE, allow_abbrev=False)
    ap.add_argument("--worktree", required=True)
    try:
        a = ap.parse_args(argv)
    except SystemExit as e:
        return e.code
    run = run or _subprocess_run
    environ = dict(os.environ if environ is None else environ)
    try:
        res = Merge(os.path.abspath(a.worktree), run, environ).execute()
    except (OSError, ValueError, KeyError, commit_tdd.Refused, Refused) as e:
        print(json.dumps({"status": "refused", "reason": str(e)}, ensure_ascii=False))
        return 2
    except (Failed, bounded_run.CommandTimeout) as e:
        print(json.dumps({"status": "failed", "reason": str(e)}, ensure_ascii=False))
        return 1
    except RedConflict as e:
        print(json.dumps({"status": "red_conflict", "files": e.files,
                          "next": "保留 merge，回報 red_conflict，blockers 列出 files，交由寫測試的 tester 處理"}, ensure_ascii=False))
        return EXIT_CONFLICT
    except Conflicted as e:
        print(json.dumps({"status": "conflicts", "files": e.files,
                          "next": "以 CLI 內建的編輯功能解完這些檔案的衝突，git add 這些檔案，再執行同一指令；"
                                  "無法解決時以 git merge --abort 還原並回報 blocked_real"}, ensure_ascii=False))
        return EXIT_CONFLICT
    print(json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
