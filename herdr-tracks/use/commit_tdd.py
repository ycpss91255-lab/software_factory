#!/usr/bin/env python3
__doc__ = """builder 的 commit（#303）：固定參數，政策只放行這支；builder 不直接 git commit，也不把多行訊息塞進指令列。

用法：python3 -I herdr-tracks/use/commit_tdd.py --worktree <該 issue 的 worktree> --message-file <ws>/.box/<檔名>

  - 先 git add <paths> 暫存要提交的內容；腳本只提交已暫存的內容（不帶 -a），沒有暫存內容就拒絕（不建立空 commit）
  - 訊息檔只能放在 <ws>/.box 底下（以實際路徑判定，符號連結指到外面也拒絕）。<ws> 由 worktree 的 git 共用目錄推得：
    worktree 必須是 <ws>/src 的 linked worktree（git 共用目錄＝<ws>/src/.git）。不接受 worktree 內或 git 目錄內的訊息檔：
    前者會被誤加進 commit，後者在 <ws>/src 之下，政策禁止 agent 寫入
  - 訊息先過 gates/commit_lint.py（紅、綠、整理的主旨與必填段落、issue 引用、個資）；空訊息、Merge／Revert 主旨也拒絕。
    讀一次訊息檔，檢查與提交用同一份內容（經 stdin 交給 git commit -F -，--cleanup=strip 去掉 # 註解行）
  - 身分固定：lead_run 寫在 <ws>/.herdr-tracks/identity/i<issue>-builder.json 的身分記錄優先（#408：codex 互動模式的指令
    可能看不到 pane 的環境變數）；沒有記錄才取 pane 預設的 GIT_AUTHOR_NAME／GIT_AUTHOR_EMAIL（lead_run 以設定檔的 builder 帳號設定），
    信箱必須是 users.noreply.github.com；作者與提交者都用這組。子行程去掉 GIT_DIR、GIT_CONFIG_*、日期等環境變數
  - 不帶 --amend、--no-verify、-a、--allow-empty；不在 agent、main、master 或 detached HEAD 上提交
  - 參數只收 --worktree 與 --message-file，不接受縮寫與其他參數

結束碼：0＝已提交、1＝git commit 失敗（例如 hook 拒絕）、2＝拒絕。stdout 第一行是 JSON 結果。
"""
import argparse
import ast
import json
import os
import re
import sys
import tomllib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
sys.path.insert(0, os.path.join(HERE, "..", "gates"))
sys.path.insert(0, os.path.join(HERE, "..", "shared"))
import bounded_run  # noqa: E402
import commit_lint  # noqa: E402
from path_rules import is_test_path, not_tests  # noqa: E402
import red_message  # noqa: E402
import target  # noqa: E402

PROTECTED = ("agent", "main", "master")
MAX_BYTES = 64 * 1024
NOREPLY = re.compile(r"^(?:\d+\+)?[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?(?:\[bot\])?@users\.noreply\.github\.com$")
_DROP = re.compile(r"^GIT_(?:DIR|WORK_TREE|INDEX_FILE|OBJECT_DIRECTORY|ALTERNATE_OBJECT_DIRECTORIES|COMMON_DIR|NAMESPACE|"
                   r"CEILING_DIRECTORIES|DISCOVERY_ACROSS_FILESYSTEM|CONFIG\w*|TRACE\w*|AUTHOR_\w+|COMMITTER_\w+|"
                   r"EDITOR|SEQUENCE_EDITOR|EXEC_PATH|TEMPLATE_DIR|REPLACE_REF_BASE|NO_REPLACE_OBJECTS|GRAFT_FILE)$")


class Refused(Exception):
    pass


def _subprocess_run(argv, cwd=None, env=None, input=None):
    p = bounded_run.run(argv, cwd=cwd, env=env, input=input, capture_output=True, text=True)
    return p.returncode, p.stdout, p.stderr


def _under(path, root):
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def identity(environ):
    name = (environ.get("GIT_AUTHOR_NAME") or "").strip()
    email = (environ.get("GIT_AUTHOR_EMAIL") or "").strip()
    if not name or "\n" in name or not NOREPLY.match(email):
        raise Refused("commit 身分必須是 pane 預設的 noreply 信箱（GIT_AUTHOR_NAME／GIT_AUTHOR_EMAIL，"
                      "<id>+<帳號>@users.noreply.github.com）；目前缺少或不符，請由 lead 重新啟動 builder")
    return name, email


def record_path(ws, issue):
    return os.path.join(ws, ".herdr-tracks", "identity", f"i{issue}-builder.json")


ROLES = ("builder", "test_writer")


def write_record(ws, issue, login, name, email, config, role=None, base=None):
    path = record_path(ws, int(issue))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        rec = {"login": login, "name": name, "email": email, "config": os.path.abspath(config)}
        if role:
            rec["role"] = role
        if base:
            rec["base"] = base
        json.dump(rec, f, ensure_ascii=False)
    os.replace(tmp, path)
    return path


def _issue_of(ws, wt):
    rel = os.path.relpath(os.path.realpath(wt), os.path.realpath(os.path.join(ws, "worktree")))
    first = rel.split(os.sep)[0]
    return first if first.isdigit() else None


def _bad_record(why):
    return Refused(f"身分記錄（<ws>/.herdr-tracks/identity/i<issue>-builder.json）{why}；不提交，請由 lead 重新啟動 builder")


def recorded_identity(ws, wt):
    got = recorded(ws, wt)
    return got[:2] if got else None


def recorded(ws, wt):
    issue = _issue_of(ws, wt)
    path = record_path(ws, issue) if issue else None
    if not path or not os.path.lexists(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            rec = json.load(f)
    except (OSError, ValueError) as e:
        raise _bad_record(f"讀不到或不是 JSON（{type(e).__name__}）")
    if not isinstance(rec, dict) or not all(isinstance(rec.get(k), str) and rec.get(k)
                                             for k in ("login", "name", "email", "config")):
        raise _bad_record("缺少 login、name、email 或 config")
    login, name, email = rec["login"], rec["name"], rec["email"]
    m = NOREPLY.match(email)
    local = email.split("@", 1)[0].split("+", 1)[-1] if m else ""
    if name != login or local != login:
        raise _bad_record("的名稱或信箱不屬於記錄的帳號（信箱須為 <id>+<帳號>@users.noreply.github.com）")
    try:
        with open(rec["config"], "rb") as f:
            cfg = tomllib.load(f)
    except (OSError, ValueError) as e:
        raise _bad_record(f"指向的設定檔讀不到或格式錯誤（{type(e).__name__}）")
    try:
        not_tests(cfg)
    except ValueError as exc:
        raise Refused(str(exc)) from exc
    role = rec.get("role", "builder")
    if role not in ROLES:
        raise _bad_record(f"的角色 {role!r} 不可提交（只有 {'、'.join(ROLES)}）")
    want = ((cfg.get("forge") or {}).get("accounts") or {}).get(role)
    if want != login:
        raise _bad_record(f"的帳號與設定檔 [forge.accounts] {role} 不符")
    return name, email, rec.get("role"), rec.get("base"), cfg


def check_env(environ, name, email):
    for k, want in (("GIT_AUTHOR_NAME", name), ("GIT_AUTHOR_EMAIL", email),
                    ("GIT_COMMITTER_NAME", name), ("GIT_COMMITTER_EMAIL", email)):
        got = (environ.get(k) or "").strip()
        if got and got != want:
            raise Refused(f"環境變數 {k} 與身分記錄不符（不得以環境變數改用其他身分）；不提交")


def ws_of(wt, run, env):
    rc, out, _ = run(["git", "-C", wt, "rev-parse", "--path-format=absolute", "--git-common-dir"], env=env)
    common = os.path.realpath(out.strip()) if rc == 0 and out.strip() else ""
    src = os.path.dirname(common)
    ws = os.path.dirname(src)
    try:
        want = target.name(ws) if common else None
    except (OSError, ValueError):
        want = None
    if not common or os.path.basename(common) != ".git" or not want or os.path.basename(src) != want:
        raise Refused("worktree 必須是 <ws>/<目標 repo> 的 linked worktree（git 共用目錄為 <ws>/<目標 repo>/.git，"
                      "目標 repo 見 <ws>/.herdr-tracks/settings/target_dir.json），無法確認 <ws>，不提交")
    if not _under(os.path.realpath(wt), os.path.join(ws, "worktree")):
        raise Refused("worktree 必須在 <ws>/worktree/<issue>/<slug>，不提交")
    return ws


def read_message(path, box):
    real = os.path.realpath(path)
    if not _under(real, os.path.realpath(box)) or real == os.path.realpath(box):
        raise Refused("訊息檔必須放在 <ws>/.box 底下（不放 worktree 內，也不放 git 目錄），符號連結指到外面也不行")
    if not os.path.isfile(real):
        raise Refused("訊息檔不存在或不是一般檔案")
    if os.path.getsize(real) > MAX_BYTES:
        raise Refused(f"訊息檔超過 {MAX_BYTES} 位元組")
    with open(real, encoding="utf-8") as f:
        msg = f.read()
    subject = commit_lint._subject(msg)
    if not subject:
        raise Refused("訊息是空的（# 開頭的註解行不算）")
    if subject.startswith(("Merge ", "Revert ")):
        raise Refused("不以這支腳本建立 Merge／Revert commit")
    errs = commit_lint.check_before_push(msg)
    if errs:
        raise Refused("訊息沒有通過 commit_lint：" + "；".join(errs) + "。範本見 .agents/skills/tdd-workflow/templates/commit-*.txt")
    return msg, subject


def commit(wt, msg_file, run, environ):
    env = {k: v for k, v in environ.items() if not _DROP.match(k)}
    env["GIT_TERMINAL_PROMPT"] = "0"
    ws = ws_of(wt, run, env)
    box = os.path.join(ws, ".box")
    rec = recorded(ws, wt)
    if rec:
        check_env(environ, *rec[:2])
    name, email = rec[:2] if rec else identity(environ)
    role = rec[2] if rec else None
    base = rec[3] if rec else None
    env.update(GIT_AUTHOR_NAME=name, GIT_AUTHOR_EMAIL=email, GIT_COMMITTER_NAME=name, GIT_COMMITTER_EMAIL=email)
    msg, subject = read_message(msg_file, box)
    if role != "test_writer" and commit_lint.kind(msg) == "premise":
        raise Refused("測試調整只能由寫測試的 tester 提交（#720）")
    if role == "builder" and commit_lint.kind(msg) == "red":
        raise Refused("新鏈路的紅燈由寫測試的 tester 提交，builder 不提交紅燈 commit；認為測試有誤就回報 blocked（#426）")
    rc, branch, _ = run(["git", "-C", wt, "symbolic-ref", "--short", "-q", "HEAD"], env=env)
    branch = branch.strip() if rc == 0 else ""
    if not branch:
        raise Refused("worktree 的 HEAD 不在任何分支上（detached HEAD），不提交")
    if branch in PROTECTED:
        raise Refused(f"不在 {branch} 上提交；一律在 feature branch")
    rc, _, _ = run(["git", "-C", wt, "rev-parse", "--verify", "--quiet", "MERGE_HEAD"], env=env)
    if rc != 1:
        raise Refused("無法確認合併已結束，請先處理 MERGE_HEAD，不提交")
    rc, _, _ = run(["git", "-C", wt, "diff", "--cached", "--quiet"], env=env)
    if rc == 0:
        raise Refused("沒有暫存的內容：先 git add <paths>，腳本不帶 -a、不建立空 commit")
    if rc != 1:
        raise Refused("無法確認暫存內容（git diff --cached 失敗）")
    if commit_lint.kind(msg) == "red":
        bats_summary_names(wt, commit_lint._clean(msg), run, env)
    if role == "test_writer":
        test_writer_scope(wt, msg, run, env, rec[4])
    if role == "builder":
        builder_red_lock(wt, base, run, env, rec[4])
    if commit_lint.kind(msg) == "red":
        errs = commit_lint.root_errors(msg, staged_paths(wt, run, env, "--diff-filter=d"))
        if errs:
            raise Refused("；".join(errs))
    rc, out, err = run(["git", "-C", wt, "commit", "--cleanup=strip", "-F", "-"], env=env, input=msg)
    sha = ""
    if rc == 0:
        rc_h, h, _ = run(["git", "-C", wt, "rev-parse", "HEAD"], env=env)
        sha = h.strip() if rc_h == 0 else ""
        if sha and role == "test_writer" and commit_lint.kind(msg) == "red":
            try:
                from accept import commit_hints
                for command in commit_hints(wt, sha, msg):
                    err = (err or "") + f"\n-k 選到未修改的測試，建議改用：\n{command}\n"
            except (ImportError, OSError, ValueError):
                pass
    return rc, branch, subject, sha, out or "", err or ""


def staged_paths(wt, run, env, *options):
    rc, out, _ = run(["git", "-C", wt, "diff", "--cached", "--name-only", "--no-renames", "-z", *options], env=env)
    if rc != 0:
        raise Refused("無法列出暫存的檔案（git diff --cached --name-only 失敗）")
    return [p for p in out.split("\0") if p]


def bats_summary_names(wt, msg, run, env):
    if not red_message.summary_failures(msg)[0]:
        return
    declared = []
    paths = red_message.bats_paths(msg)
    for path in paths:
        rc, source, _ = run(["git", "-C", wt, "cat-file", "blob", f":{path}"], env=env)
        if rc:
            raise Refused(f"暫存內容沒有指令要執行的 {path}，無法核對測試名稱，拒絕提交（#1182）")
        declared += red_message.bats_test_names(source)
    names = red_message.bats_failure_names(red_message.section(msg, red_message.SUMMARY), declared)
    unknown = [name for name in names if name not in declared]
    if unknown:
        raise Refused(f"失敗輸出摘要的測試名稱不在 {'、'.join(paths)}：{'、'.join(unknown)}。"
                      f"名稱須與測試檔完全相同，說明請寫在其他段落。可用的名稱：{'、'.join(declared) or '（無）'}（#1182）")


def python_test_names(wt, revision, path, run, env):
    rc, source, _ = run(["git", "-C", wt, "cat-file", "blob", f"{revision}:{path}"], env=env)
    if rc:
        raise Refused(f"無法讀取測試檔 {path}，拒絕提交")
    try:
        tree = ast.parse(source, filename=path)
    except SyntaxError as exc:
        raise Refused(f"無法解析測試檔 {path}：{exc}") from exc

    def names(body, prefix):
        for node in body:
            if isinstance(node, ast.ClassDef):
                yield from names(node.body, prefix + node.name + ".")
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test"):
                yield prefix + node.name

    return set(names(tree.body, ""))


def test_writer_scope(wt, msg, run, env, cfg=None):
    if commit_lint.kind(msg) not in commit_lint.WRITER_KINDS:
        raise Refused("寫測試的 tester 只提交紅燈或測試調整（premise），綠燈與整理由 builder 提交（#720）")
    paths = staged_paths(wt, run, env)
    bad = [p for p in paths if not is_test_path(p, cfg)]
    if bad:
        raise Refused("寫測試的 tester 只能提交測試檔，暫存內容含測試檔以外的路徑：" + "、".join(bad) + "（#426）")
    if commit_lint.kind(msg) != "red":
        return
    if set(paths).difference(staged_paths(wt, run, env, "--diff-filter=d")):
        raise Refused("刪除既有測試檔須另以 premise commit 說明原因與依據（#895）")
    added = set(staged_paths(wt, run, env, "--diff-filter=A"))
    for path in paths:
        if path.endswith(".py") and path not in added:
            before = python_test_names(wt, "HEAD", path, run, env)
            removed = before - python_test_names(wt, "", path, run, env)
            if removed:
                raise Refused(f"{path} 移除測試 {'、'.join(sorted(removed))}，須另以 premise commit 說明原因與依據（#895）")


BASE_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]*$")


def red_files(wt, base, run, env):
    if not isinstance(base, str) or not BASE_RX.match(base) or ".." in base:
        raise Refused("身分記錄沒有合法的 base，無法確認本分支的紅燈 commit，拒絕提交；請 lead 重新派工（#428）")
    rc, out, _ = run(["git", "-C", wt, "log", "--no-merges", "--no-renames", "--name-only", "-z",
                      "--format=%x1e%B%x1f", f"origin/{base}..HEAD"], env=env)
    if rc != 0:
        raise Refused(f"讀不到本分支自 origin/{base} 以來的紅燈 commit（git log 失敗），拒絕提交（#428）")
    locked = set()
    for entry in out.removeprefix("\x1e").split("\0\x1e"):
        body, _, files = entry.partition("\x1f\0")
        if commit_lint.kind(body) == "red":
            locked.update(p for p in files.removeprefix("\n").split("\0") if p)
    return locked


def builder_red_lock(wt, base, run, env, cfg=None):
    locked = red_files(wt, base, run, env)
    paths = set(staged_paths(wt, run, env))
    tests = {p for p in paths if is_test_path(p, cfg)}
    if tests - locked:
        tests.difference_update(staged_paths(wt, run, env, "--diff-filter=A"))
    bad = sorted((paths & locked) | tests)
    if bad:
        raise Refused("builder 不得修改紅燈或既有測試檔：" + "、".join(bad)
                      + "；認為測試有誤就回報 blocked（tests_wrong），由寫測試的 tester 修正（#428）")


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        print(json.dumps({"status": "refused", "reason": f"參數不符：{message}；只收 --worktree 與 --message-file"},
                         ensure_ascii=False))
        sys.exit(2)


def main(argv=None, run=None, environ=None):
    ap = _Parser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter, allow_abbrev=False)
    ap.add_argument("--worktree", required=True)
    ap.add_argument("--message-file", required=True)
    a = ap.parse_args(argv)
    run = run or _subprocess_run
    environ = dict(os.environ if environ is None else environ)
    try:
        rc, branch, subject, sha, out, err = commit(os.path.abspath(a.worktree), a.message_file, run, environ)
    except bounded_run.CommandTimeout as e:
        print(json.dumps({"status": "failed", "reason": str(e)}, ensure_ascii=False))
        return 1
    except (OSError, UnicodeDecodeError, Refused) as e:
        print(json.dumps({"status": "refused", "reason": str(e)}, ensure_ascii=False))
        return 2
    status = "committed" if rc == 0 else "failed"
    print(json.dumps({"status": status, "branch": branch, "sha": sha, "subject": subject}, ensure_ascii=False))
    if out.strip():
        print(out.rstrip())
    if err.strip():
        print(err.rstrip(), file=sys.stderr)
    return 0 if rc == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
