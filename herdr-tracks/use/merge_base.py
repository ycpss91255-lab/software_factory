#!/usr/bin/env python3
import argparse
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

EXIT_CONFLICT = 3
MARKER = re.compile(r"^(?:<{7}|>{7}|\|{7})(?: |$)")
USAGE = f"用法：python3 -I {tool_paths.tool('use/merge_base.py')} --worktree <該 issue 的 worktree>"


class Refused(Exception):
    pass


class Failed(Exception):
    pass


class Conflicted(Exception):
    def __init__(self, files):
        super().__init__("、".join(files))
        self.files = files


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
        name, email, role, base = rec
        commit_tdd.check_env(environ, name, email)
        if role == "test_writer":
            raise Refused("寫測試的 tester 不合併 base；合併由 builder 執行")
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
            rc, out, err = self.git("merge", "--no-ff", "--no-commit", target)
            if rc != 0 and not (self.rev("MERGE_HEAD") and self.unmerged()):
                raise Failed(f"git merge 失敗：{(err or out).strip()[:300]}")
        return self.finish(tree)

    def merge_heads(self):
        path = self.out("rev-parse", "--path-format=absolute", "--git-path", "MERGE_HEAD").strip()
        try:
            with open(path, encoding="utf-8") as f:
                return [ln.strip() for ln in f if ln.strip()]
        except FileNotFoundError:
            return []

    def names(self, *args):
        return sorted({p for p in self.out(*args).splitlines() if p.strip()})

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
                            if self.role == "builder" else set())
        return self._locked

    def base_red(self, target):
        locked = self.red_locked()
        if not locked:
            return None
        rc, out, err = self.git("merge-tree", "--write-tree", "--name-only", "HEAD", target)
        if rc not in (0, 1) or not out.strip():
            raise Failed(f"git merge-tree 失敗：{err.strip()[:300]}")
        tree, *conflicts = out.partition("\n\n")[0].splitlines()
        hit = locked.intersection(conflicts)
        stats = self.out("diff", "--numstat", "--minimal", "--no-renames", "--no-textconv", "HEAD", tree)
        for row in stats.splitlines():
            added, deleted, path = row.split("\t", 2)
            if path in locked and (deleted != "0" or added == "0"):
                hit.add(path)
        if hit:
            raise Refused("紅燈 commit 的測試檔有衝突或非純新增變更：" + "、".join(sorted(hit))
                          + "；builder 不決定紅燈測試檔的合併結果，不合併。已開始的 merge 以 git merge --abort 還原，"
                            "回報 blocked_real，blockers 列出這些檔案，由 lead 上報")
        return tree

    def finish(self, tree):
        left = self.unmerged()
        if tree:
            changed = self.names("diff", "--cached", "--name-only", "--no-renames", tree)
            hit = sorted(self.red_locked().intersection(changed + left))
            if hit:
                raise Refused("暫存內容改了紅燈 commit 的測試檔，與自動合併結果不符：" + "、".join(hit)
                              + "；以 git merge --abort 還原並回報 blocked_real")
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
    except Conflicted as e:
        print(json.dumps({"status": "conflicts", "files": e.files,
                          "next": "以 CLI 內建的編輯功能解完這些檔案的衝突，git add 這些檔案，再執行同一指令；"
                                  "無法解決時以 git merge --abort 還原並回報 blocked_real"}, ensure_ascii=False))
        return EXIT_CONFLICT
    print(json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
