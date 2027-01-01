#!/usr/bin/env python3
__doc__ = """PR 品質閘門（#126）：輸入 PR 快照 JSON，輸出閘門、警示與判斷清單。唯讀，不連 GitHub。

用法：pr_gates.py <snapshot.json> [--config gates.toml] [--checklist]
結束碼：0 = 沒有閘門失敗（警示不影響）；1 = 至少一個閘門失敗

快照格式（由使用者以 GET 類指令取得後整理成檔案，詳見 .agents/skills/tdd-workflow/references/gates.md）：
{"title": str, "body": str,
 "commits": [{"sha": str, "subject": str, "body": str, "files": [{"path": str, "additions": int, "deletions": int}]}],
 "files": [{"path": str, "additions": int, "deletions": int}],
 "comments": [{"body": str}]}
"""
import json
import os
import re
import sys
import tomllib
from datetime import datetime, timezone
from html.parser import HTMLParser

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "use"))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shared"))
import evidence  # noqa: E402
import single_issue  # noqa: E402
from path_rules import is_test_path, merge_test_paths  # noqa: E402
import decisions  # noqa: E402
import handoff  # noqa: E402
import full_suite  # noqa: E402
import no_comment_lint  # noqa: E402
import whitelist_approval  # noqa: E402

DEFAULTS_NOTE = ("警示門檻為保守的起始值，尚未以真實資料校準（待校準）；"
                 "累積足夠的 PR 資料後再依實際分布調整，可用設定檔覆寫。")

FULL_SUITE_PASS = "完整測試通過：test --all (exit 0)"

DEFAULTS = {
    "max_commit_lines": 300,
    "max_commit_files": 15,
    "max_pr_files": 40,
    "max_pr_lines": 1000,
    "max_pr_commits": 20,
    "require_handoff": False,
    "trusted_authors": None,
    "test_writer_accounts": None,
    "builder_account": None,
    "require_red": True,
}

CLOSES_RX = re.compile(r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s+#(\d+)", re.I)
REFACTOR_RX = re.compile(r"(?:（REFACTOR）|\(REFACTOR\))")
DOC_RX = re.compile(r"(?:^|/)(?:README\.md|LICENSE|\.gitignore|skills/[^/]+/SKILL\.md|skills/[^/]+/references/[^/]+\.md)$")
CODE_RX = re.compile(r"\.(?:py|sh|bash|zsh|fish|js|mjs|cjs|ts|tsx|jsx|go|rs|rb|pl|php|lua|c|h|cc|cpp|hpp|java|kt|swift)$")

PRIVACY = {
    "內網 IP": re.compile(r"\b(?:172\.(?:1[6-9]|2\d|3[01])|192\." + "168|10\\.\\d+)\\.\\d+\\.\\d+\\b"),
    "Linux 家目錄路徑": re.compile(r"/ho" + r"me/(?!<)[A-Za-z0-9_.-]+"),
    "Windows 家目錄路徑": re.compile(r"[A-Za-z]:[\\/]+Us" + r"ers[\\/]+(?!<)[A-Za-z0-9_.-]+"),
    "非 noreply 信箱": re.compile(r"[\w.+-]+@(?!users\.noreply\.github\.com)[\w-]+\.(?:com|net|org|io|tw)\b"),
}


def load_config(path):
    return tomllib.load(open(path, "rb"))


def _res(name, level, status, detail=""):
    return {"name": name, "level": level, "status": status, "detail": detail}


def _paths(files):
    return (p for f in files for p in (f["path"], f.get("previous_filename")) if p)


def is_behavior_change(pr, cfg=None):
    paths = list(_paths(pr.get("files", [])))
    if all(DOC_RX.search(p) for p in paths):
        return False
    if not all(is_test_path(p, cfg) for p in paths):
        return True
    own = _own_commits(pr)
    if not own or any(_commit_lint().kind(_full(c)) != "premise" for c in own):
        return True
    if any(not is_test_path(p, cfg) for c in own for p in _paths(c.get("files", []))):
        return True
    return any(len(c["parents"]) != 2 or _unconfirmed_extras(pr, c, cfg or {})
               for c in pr.get("commits", []) if is_merge(c))


def _section(body, title):
    m = re.search(r"^##\s*" + re.escape(title) + r"\s*\n(.*?)(?=^##\s|\Z)", body, re.S | re.M | re.I)
    return m.group(1).strip() if m else None


def gate_closes(pr):
    reason = single_issue.validate(pr, repo=pr.get("repo", ""))
    return _res("closes_exactly_one", "gate", "fail" if reason else "pass", reason)


SHA_TOKEN = re.compile(r"(?<![0-9A-Za-z])[0-9a-f]{7,40}(?![0-9A-Za-z])")
DECISION_PREFIXES = "|".join(re.escape(prefix) for _, prefix in decisions.DECIDERS.values())
DECISION_ID = re.compile(
    rf"(?<![0-9A-Za-z_-])(?:(?:{DECISION_PREFIXES})[0-9a-f]{{10}}|lead-[0-9a-f]{{16}})(?![0-9A-Za-z])")
BARE_DECISION_ID = re.compile(
    r"(?:決定|決策)(?:編號)?\s*[:：]?\s*`?([0-9a-f]{10}|[0-9a-f]{16})(?![0-9A-Za-z])")
DESC_SECTIONS = ("事件", "Commit 對照表", "Test seams", "未涵蓋", "檢查結果")
EVIDENCE_HEAD_RX = re.compile(r"^##\s*(?:Red|Green) evidence\b", re.I | re.M)


def _commit_lint():
    import commit_lint
    return commit_lint


def _full(c):
    return (c.get("subject", "") + "\n\n" + c.get("body", "")).strip()


def _kinds(pr):
    cl = _commit_lint()
    return [cl.kind(_full(c)) for c in pr.get("commits", [])]


def _find(ref, commits):
    return [i for i, c in enumerate(commits) if c.get("sha", "").lower().startswith(ref.lower())]


NO_RED = "文件或研究 issue（--no-behavior 或 research 標籤），不要求紅燈"


def code_files(pr, cfg=None):
    return sorted({f["path"] for f in pr.get("files", [])
                   if CODE_RX.search(f["path"]) and not is_test_path(f["path"], cfg)})


def _merge_extras(pr, c):
    if "remerge_paths" in c:
        return set(c["remerge_paths"])
    touched = set(_paths(c.get("files", [])))
    inherited = set(c.get("base_files") or ()) if len(c["parents"]) == 2 else set()
    own = {p for commit in _own_commits(pr) for p in _paths(commit.get("files", []))}
    unexplained = set(_paths(pr.get("files", []))) - own
    return (touched - inherited) | (touched & unexplained)


def _unconfirmed_extras(pr, merge, cfg):
    extras = _merge_extras(pr, merge)
    blobs = merge.get("remerge_blobs") or {}
    if not blobs or len(merge["parents"]) != 2:
        return extras
    writers = {a.lower() for a in cfg.get("test_writer_accounts") or () if a}
    writers.discard(str(cfg.get("builder_account") or "").lower())
    commits = pr["commits"]
    for c in commits[commits.index(merge) + 1:]:
        if is_merge(c) or commit_author(c) not in writers or _commit_lint().kind(_full(c)) != "premise":
            continue
        for line in c.get("body", "").splitlines():
            match = re.fullmatch(r"Merge-Proof: ([0-9a-f]{40}) ([0-9a-f]{40}) (.+)", line)
            if match:
                sha, blob, path = match.groups()
                if sha == merge["sha"] and is_test_path(path, cfg) and blobs.get(path) == blob and blob != "0" * 40:
                    extras.discard(path)
    return extras


def gate_chain(pr, cfg=None):
    if not (cfg or {}).get("require_red", True):
        code = code_files(pr, cfg)
        if code:
            return _res("commit_chain", "gate", "fail",
                        "no-behavior／research PR 不可改程式，請拆出行為 issue：" + "、".join(code))
        return _res("commit_chain", "gate", "skip", NO_RED)
    if not is_behavior_change(pr, cfg):
        return _res("commit_chain", "gate", "skip", "只改文件或只有測試調整，不需要紅綠鏈")
    cl = _commit_lint()
    commits, kinds = pr.get("commits", []), _kinds(pr)
    errs, referenced = [], set()
    if "red" not in kinds:
        errs.append("找不到紅 commit")
    for i, (c, k) in enumerate(zip(commits, kinds)):
        sha7 = c.get("sha", "")[:7]
        text = _full(c)
        if k == "green":
            refs = [m.group(1) for m in cl.RED_REF.finditer(text)]
            if not refs:
                errs.append(f"綠 commit {sha7} 缺 Red: SHA")
                continue
            for ref in refs:
                hit = _find(ref, commits)
                if not hit:
                    errs.append(f"綠 commit {sha7} 引用的紅 SHA {ref} 不存在於此 PR 歷史")
                elif kinds[hit[0]] != "red":
                    errs.append(f"綠 commit {sha7} 引用的 {ref} 不是紅 commit")
                elif hit[0] > i:
                    errs.append(f"順序錯誤：綠 commit {sha7} 在它引用的紅 commit {ref} 之前")
                else:
                    referenced.add(hit[0])
        elif k == "refactor":
            m = cl.GREEN_REF.search(text)
            hit = _find(m.group(1), commits) if m else []
            if not m:
                errs.append(f"REFACTOR commit {sha7} 缺 Green: SHA")
            elif not hit or kinds[hit[0]] != "green" or hit[0] > i:
                errs.append(f"REFACTOR commit {sha7} 引用的 Green SHA {m.group(1)} 不存在、不是綠 commit 或順序不對")
    for i, k in enumerate(kinds):
        if k == "red" and i not in referenced:
            errs.append(f"紅 commit {commits[i].get('sha', '')[:7]} 沒有對應的綠 commit")
    return _res("commit_chain", "gate", "fail" if errs else "pass", "；".join(errs) or "每個行為都有先紅後綠的 SHA 鏈")


def gate_description_shas(pr):
    shas = [c.get("sha", "").lower() for c in pr.get("commits", [])]
    bad = []
    body = DECISION_ID.sub(" ", pr.get("body", ""))
    bare = sorted(t for t in set(BARE_DECISION_ID.findall(body)) if not any(s.startswith(t) for s in shas))
    for t in SHA_TOKEN.findall(BARE_DECISION_ID.sub(" ", body)):
        if (any(ch.isdigit() for ch in t) and any(ch in "abcdef" for ch in t)) or len(t) == 40:
            if not any(s.startswith(t) for s in shas):
                bad.append(t)
    errors = []
    if bad:
        errors.append("描述中的 SHA 不存在於此 PR 歷史：" + "、".join(sorted(set(bad))))
    if bare:
        errors.append("決策編號缺少前綴：" + "、".join(bare))
    return _res("description_shas", "gate", "fail" if errors else "pass", "；".join(errors) or "描述中的 SHA 都存在")


def gate_table(pr):
    kinds = _kinds(pr)
    listed = set(SHA_TOKEN.findall(pr.get("body", "")))
    for c in pr.get("comments", []):
        listed |= set(SHA_TOKEN.findall(c.get("body", "")))
    need = [c["sha"] for c, k in zip(pr.get("commits", []), kinds) if k in ("red", "green", "refactor")]
    if not need:
        return _res("commit_table", "gate", "skip", "沒有紅綠整理 commit")
    miss = [s[:7] for s in need if not any(s.lower().startswith(t) for t in listed)]
    return _res("commit_table", "gate", "fail" if miss else "pass",
                ("描述或留言的對照表沒有列出這些 commit：" + "、".join(miss)) if miss else "對照表涵蓋所有紅綠整理 commit")


def gate_messages(pr):
    cl = _commit_lint()
    errs = []
    for c in pr.get("commits", []):
        if c.get("subject", "").startswith("Merge ") and not is_merge(c):
            errs.append(f"{c.get('sha', '')[:7]} 主旨以 Merge 開頭但不是 merge commit（parent 少於 2）")
        for e in cl.check(_full(c), sha=c.get("sha")):
            errs.append(f"{c.get('sha', '')[:7]} {e}")
    return _res("commit_messages", "gate", "fail" if errs else "pass", "；".join(errs) or "commit 訊息格式正確")


def gate_description_format(pr):
    body = pr.get("body", "")
    bad = [t for t in DESC_SECTIONS if not (_section(body, t) or "").strip()]
    return _res("pr_description_format", "gate", "fail" if bad else "pass",
                ("描述缺少或為空的段落：" + "、".join("## " + t for t in bad)) if bad else "描述五個段落齊全")


def warn_evidence_in_description(pr):
    hit = bool(EVIDENCE_HEAD_RX.search(pr.get("body", "")))
    return _res("evidence_not_in_description", "warn", "warn" if hit else "pass",
                "描述不重貼測試證據；證據在 commit 訊息，補充驗證用留言" if hit else "描述沒有重貼證據")


def gate_refactor(pr, cfg=None):
    rcs = [c for c in pr.get("commits", []) if REFACTOR_RX.search(c["subject"])]
    if not rcs:
        return _res("refactor_no_test_change", "gate", "skip", "沒有 REFACTOR commit")
    bad = [p for c in rcs for p in _paths(c.get("files", [])) if is_test_path(p, cfg)]
    return _res("refactor_no_test_change", "gate", "fail" if bad else "pass",
                ("REFACTOR 動到測試檔：" + "、".join(sorted(set(bad)))) if bad else
                "REFACTOR 未動測試檔（檔案層級的代理判斷；斷言層級仍由 reviewer 檢查）")


def commit_author(c):
    m = re.match(r"^(?:\d+\+)?([A-Za-z0-9-]+)@users\.noreply\.github\.com$", str(c.get("author_email") or "").strip())
    return m.group(1).lower() if m else None


def is_merge(c):
    return len(c.get("parents") or ()) >= 2


def _own_commits(pr):
    return [c for c in pr.get("commits", []) if not is_merge(c)]


def _check_test_roles(pr, cfg):
    return cfg.get("require_red", True) or any(
        any(is_test_path(p, cfg) for p in _merge_extras(pr, c)) if is_merge(c) else
        _commit_lint().kind(_full(c)) == "premise" or any(is_test_path(p, cfg) for p in _paths(c.get("files", [])))
        for c in pr.get("commits", []))


def gate_red_author(pr, cfg):
    writers = {str(a).lower() for a in cfg.get("test_writer_accounts") or () if a}
    if not _check_test_roles(pr, cfg):
        return _res("red_by_test_writer", "gate", "skip", NO_RED)
    if not writers:
        if "premise" in _kinds(pr):
            return _res("red_by_test_writer", "gate", "fail", "未設定 test_writer 帳號，無法核對測試調整作者")
        return _res("red_by_test_writer", "gate", "skip", "沒有設定 test_writer 帳號")
    cl = _commit_lint()
    builder = str(cfg.get("builder_account") or "").lower()
    errs = []
    for c in _own_commits(pr):
        who, kind = commit_author(c), cl.kind(_full(c))
        if kind in cl.WRITER_KINDS and who not in writers:
            errs.append(f"{kind} commit {c.get('sha', '')[:7]} 的作者 {who or '不明'} 不是 test_writer 帳號")
        elif kind not in cl.WRITER_KINDS and who != builder:
            errs.append(f"commit {c.get('sha', '')[:7]} 的作者 {who or '不明'} 不是 builder 帳號")
    return _res("red_by_test_writer", "gate", "fail" if errs else "pass",
                "；".join(errs) or "紅燈與測試調整由 test_writer 帳號提交，其餘由 builder 帳號提交")


def _red_locked(pr):
    cl = _commit_lint()
    return {f["path"] for c in _own_commits(pr) if cl.kind(_full(c)) == "red" for f in c.get("files", [])}


def _merge_red_touches(pr, locked):
    return [(c, p) for c in pr.get("commits", []) if is_merge(c)
            for f in c.get("files", []) for p in (f["path"], f.get("previous_filename")) if p in locked]


def warn_merge_overlap(pr, cfg):
    if not cfg.get("require_red", True) or not any(cfg.get("test_writer_accounts") or ()):
        return _res("merge_red_test_overlap", "warn", "skip", "不檢查紅燈測試檔")
    touches = _merge_red_touches(pr, _red_locked(pr))
    hit = sorted({f"{c.get('sha', '')[:7]}:{p}" for c, p in touches if p in set(c.get("base_files") or ())})
    unknown = sorted({f"{c.get('sha', '')[:7]}:{p}" for c, p in touches if "base_files" not in c})
    msgs = []
    if hit:
        msgs.append("merge commit 帶進 base 對紅燈測試檔的修改，閘門無法確認合併結果未被竄改，請 reviewer 比對：" + "、".join(hit))
    if unknown:
        msgs.append("取不到 merge commit 的 base 端變更清單（compare 失敗或達 300 檔上限），改到的紅燈測試檔按未知處理：" + "、".join(unknown))
    return _res("merge_red_test_overlap", "warn", "warn" if msgs else "pass",
                "；".join(msgs) or "merge commit 沒有改到紅燈測試檔")


def _existing_test_change(f):
    return (f.get("previous_filename") or f.get("deletions", 0) or
            f.get("status") in ("modified", "removed", "renamed", "changed"))


def gate_builder_tests(pr, cfg):
    if not _check_test_roles(pr, cfg):
        return _res("builder_no_red_test_change", "gate", "skip", NO_RED)
    if not any(cfg.get("test_writer_accounts") or ()):
        return _res("builder_no_red_test_change", "gate", "skip", "沒有設定 test_writer 帳號")
    cl = _commit_lint()
    locked = _red_locked(pr)
    bad = set()
    missing = []
    for c in pr.get("commits", []):
        if is_merge(c):
            for p in sorted(merge_test_paths(_unconfirmed_extras(pr, c, cfg), locked, cfg)):
                blob = c.get("remerge_blobs", {}).get(p)
                missing.append(f"Merge-Proof: {c['sha']} {blob} {p}" if blob else f"{c['sha']}:{p} 缺少合併後檔案或快照")
            continue
        if cl.kind(_full(c)) in cl.WRITER_KINDS:
            continue
        for f in c.get("files", []):
            for p in _paths([f]):
                if p in locked or (is_test_path(p, cfg) and _existing_test_change(f)):
                    bad.add(f"{c.get('sha', '')[:7]}:{p}")
    if missing:
        result = _res("builder_no_red_test_change", "gate", "fail",
                    "缺少 tester 確認。請 test_writer 核對後將記錄寫入測試目錄的確認檔，"
                    "git add <確認檔> 並在 premise 本文逐行補上相同記錄，以 "
                    "python3 -I .herdr-tracks/app/use/commit_tdd.py --worktree <worktree> --message-file <訊息檔> 提交：\n"
                    + "\n".join(missing))
        result["merge_proofs"] = [line for line in missing if line.startswith("Merge-Proof: ")]
        result["missing_merge_files"] = [line for line in missing if not line.startswith("Merge-Proof: ")]
        return result
    return _res("builder_no_red_test_change", "gate", "fail" if bad else "pass",
                ("builder 修改了紅燈或既有測試檔：" + "、".join(sorted(bad))) if bad else "builder 未修改紅燈或既有測試檔")


def gate_red_tests_only(pr, cfg):
    if not _check_test_roles(pr, cfg):
        return _res("red_tests_only", "gate", "skip", NO_RED)
    if not any(cfg.get("test_writer_accounts") or ()):
        return _res("red_tests_only", "gate", "skip", "沒有設定 test_writer 帳號")
    cl = _commit_lint()
    bad = sorted({f"{c.get('sha', '')[:7]}:{p}" for c in _own_commits(pr) if cl.kind(_full(c)) in cl.WRITER_KINDS
                  for f in c.get("files", []) for p in (f["path"], f.get("previous_filename")) if p and not is_test_path(p, cfg)})
    return _res("red_tests_only", "gate", "fail" if bad else "pass",
                ("紅燈或測試調整修改了測試檔以外的檔案：" + "、".join(bad)) if bad else "紅燈與測試調整只修改測試檔")


def gate_privacy(pr):
    texts = [("title", pr.get("title", "")), ("body", pr.get("body", ""))]
    texts += [(f"comment[{i}]", c.get("body", "")) for i, c in enumerate(pr.get("comments", []))]
    texts += [(f"commit[{i}]", c.get("subject", "")) for i, c in enumerate(pr.get("commits", []))]
    hits = [f"{where}[{name}]" for where, t in texts for name, rx in PRIVACY.items() if rx.search(t)]
    return _res("privacy_clean", "gate", "fail" if hits else "pass",
                ("命中：" + "、".join(hits)) if hits else "沒有個資")


def _latest_handoffs(pr, cfg):
    trusted = cfg.get("trusted_authors")
    trusted = None if trusted is None else {str(a).strip().lower() for a in trusted}
    items, comments = [], {}
    for c in pr.get("comments", []):
        author = c.get("author")
        if trusted is not None and (author or "").strip().lower() not in trusted:
            continue
        for raw in handoff.blocks(c.get("body", "")):
            items.append((author, raw))
            comments[(author, raw)] = c
    return [(a, raw, comments[(a, raw)]) for a, raw in handoff.latest_per_author_role(items)]


def _handoff_time(value, label):
    if value is None or value == "":
        return None, f"缺少{label}"
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", value):
        return None, f"{label}格式錯誤"
    try:
        stamp = datetime.fromisoformat(value)
    except ValueError:
        return None, f"{label}無效"
    if stamp > datetime.now(timezone.utc):
        return None, f"{label}晚於現在"
    return stamp, ""


def _handoff_cutoff():
    data, reason = _commit_lint().read_upgrade_snapshot()
    if reason:
        return None, reason
    return _handoff_time(data.get("since"), "交接起算時間")


def _handoff_errors(raw, comment, cutoff):
    errors = handoff.check_raw(raw)
    since, reason = cutoff
    if since is not None:
        created, reason = _handoff_time(comment.get("createdAt"), "GitHub 留言或審查時間")
        if created is not None and created < since:
            return errors
    violations = evidence.check_comment(comment["body"])
    if violations and reason:
        errors.append(f"{reason}，仍檢查交接根據")
    return errors + violations


def draft_handoff_errors(body, require_block=True):
    found = _latest_handoffs({"comments": [{"author": "", "body": body}]}, {})
    if not found:
        return ["缺少機器可讀的 JSON 區塊"] if require_block else []
    errors = handoff.decision_errors(handoff.parse(body))
    for _, raw, comment in found:
        errors += _handoff_errors(raw, comment, (None, ""))
    return list(dict.fromkeys(errors))


def handoff_failures(pr, cfg):
    out = []
    cutoff = _handoff_cutoff()
    for author, raw, comment in _latest_handoffs(pr, cfg):
        errs = _handoff_errors(raw, comment, cutoff)
        if errs:
            try:
                data = json.loads(raw)
            except ValueError:
                data = None
            role = data.get("role") if isinstance(data, dict) and isinstance(data.get("role"), str) else None
            out.append({"author": author, "role": role, "raw": raw, "body": comment["body"], "errors": errs})
    return out


class _SuiteHTML(HTMLParser):
    EXCLUDED = {"pre", "code", "script", "style", "textarea", "template", "title", "xmp", "iframe"}

    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.excluded = []
        self.found = False

    def handle_starttag(self, tag, attrs):
        if tag in self.EXCLUDED or "hidden" in dict(attrs):
            self.excluded.append(tag)

    def handle_endtag(self, tag):
        if self.excluded and self.excluded[-1] == tag:
            self.excluded.pop()

    def handle_data(self, data):
        if not self.excluded and f"\n{FULL_SUITE_PASS}\n" in data:
            self.found = True


def _has_suite_record(body, raw):
    fence = None
    prose = []
    for line in handoff.before_block(body, raw).splitlines():
        marker = re.match(r" {0,3}(`{3,}|~{3,})(.*)$", line)
        if marker:
            run, suffix = marker.groups()
            if fence is None:
                if run[0] == "~" or "`" not in suffix:
                    fence = run
            elif run.startswith(fence) and not suffix.strip():
                fence = None
        elif fence is None:
            prose.append(line)
    html = _SuiteHTML()
    html.feed("\n" + "\n".join(prose) + "\n")
    html.close()
    return html.found and fence is None and not html.excluded


def gate_full_suite(pr, cfg):
    head = pr.get("head_sha") or ""
    if not re.fullmatch(r"[0-9a-f]{40}", head):
        return _res("full_suite", "gate", "fail", "缺少完整的 PR head SHA")
    if cfg.get("full_suite_ci_check"):
        account = cfg.get("full_suite_ci_account") or full_suite.CI_ACCOUNT
    else:
        account = cfg.get("final_reviewer_account") or cfg.get("tester_account")
    row = full_suite.latest(pr.get("statuses") or [], head, account)
    if full_suite.passed(row):
        return _res("full_suite", "gate", "pass", f"{head} {full_suite.CONTEXT} {row['description']}")
    state = row.get("state") if row else "缺少指定建立者的狀態"
    return _res("full_suite", "gate", "fail", f"{head} {full_suite.CONTEXT} 未通過（{state}）")


def _legacy_suite_snapshot(pr, cfg):
    head = pr.get("head_sha") or ""
    if not re.fullmatch(r"[0-9a-f]{40}", head):
        return _res("full_suite", "gate", "fail", "缺少完整的 PR head SHA")
    check = cfg.get("full_suite_ci_check")
    if check:
        runs = [r for r in pr.get("check_runs") or [] if r.get("name") == check and r.get("head_sha") == head]
        passed = runs and all(r.get("status") == "completed" and r.get("conclusion") == "success" for r in runs)
        return _res("full_suite", "gate", "pass" if passed else "fail",
                    f"CI {check} 在 {head} " + ("通過" if passed else "缺少成功紀錄"))
    final = cfg.get("final_reviewer_account")
    verifier = (final or cfg.get("tester_account") or "").strip().lower()
    phase, role = ("review", "reviewer") if final else ("test", "tester")
    for author, raw, comment in _latest_handoffs(pr, cfg):
        if not verifier or (author or "").strip().lower() != verifier or handoff.check_raw(raw):
            continue
        data = json.loads(raw)
        if (data["phase"] == phase and data["role"] == role and data["status"] == "ok"
                and pr.get("number") and data["pr"] == pr["number"] and data["head_sha"] == head
                and _has_suite_record(comment["body"], raw)):
            return _res("full_suite", "gate", "pass", f"最終驗證者在 {head} 完整測試通過")
    return _res("full_suite", "gate", "fail", f"缺少最終驗證者在 {head} 的完整測試通過紀錄")


def gate_handoff(pr, cfg):
    blocks = _latest_handoffs(pr, cfg)
    if not blocks:
        if cfg["require_handoff"]:
            return _res("handoff_schema", "gate", "fail", "要求交接留言，但沒有找到 JSON 區塊")
        return _res("handoff_schema", "gate", "skip", "沒有交接留言，且未要求")
    errs = []
    cutoff = _handoff_cutoff()
    for i, (_, raw, comment) in enumerate(blocks):
        errs += [f"區塊 {i}：{e}" for e in _handoff_errors(raw, comment, cutoff)]
    return _res("handoff_schema", "gate", "fail" if errs else "pass", "；".join(errs) or f"{len(blocks)} 個區塊通過")


def _records(pr, cfg):
    trusted = cfg.get("decision_authors", cfg.get("trusted_authors")) or ()
    comments = [*pr.get("comments", []), *pr.get("issue_decisions", [])]
    for index, key, body in decisions.trusted_decisions(comments, trusted):
        body = body.replace("\r\n", "\n")
        title = re.search(r"(?m)^(owner|coordinator|supervisor|lead) 決定（", body)
        summary = re.search(r"(?ms)^決定：(.*?)(?=^(?:類型|理由|依據)：)", body)
        basis = re.search(r"(?m)^依據：(.+)$", body)
        if not title or not summary or not basis:
            continue
        by = {"owner": "admin", "lead": "supervisor"}.get(title[1], title[1])
        record = dict(id=key, by=by, summary=summary[1].strip(), basis=basis[1],
                      created=comments[index].get("createdAt"))
        if not decisions._matches_comment(record, body) or evidence.check_decision(record["summary"], basis[1]):
            continue
        kind = re.search(r"(?m)^類型：(.+)$", body)
        if kind:
            record["kind"] = kind[1].strip()
            if decisions.check_decision(record):
                continue
        yield record


def _matches_item(item, record):
    if isinstance(item, dict):
        if not all(isinstance(item.get(k), str) for k in ("id", "by", "kind", "summary")):
            return False
        if decisions.check_decision(item) or any(item[k] != record[k] for k in ("id", "by")):
            return False
        if "kind" in record and item["kind"] != record["kind"]:
            return False
        item = item["summary"]
    if not isinstance(item, str):
        return False
    summary = record["summary"]
    if item.strip() == summary:
        return True
    suffix = item.removeprefix(summary)
    if suffix == item or not suffix.startswith((" ", "（", "(", "\n")):
        return False
    source = suffix.strip(" \n()（）\x60")
    return bool(re.fullmatch(r"https?://\S+", source) or evidence.FILE_LINE.fullmatch(source))


def _reports(pr, cfg):
    trusted = cfg.get("decision_authors", cfg.get("trusted_authors")) or ()
    for comment in [*pr.get("comments", []), *pr.get("issue_decisions", [])]:
        block = handoff.parse(comment.get("body") or "")
        if comment.get("author") not in trusted or block is None or handoff.validate(block):
            continue
        if (block["phase"], block["role"], block["status"]) == ("report", "supervisor", "blocked"):
            yield comment, [b for b in block["blockers"] if isinstance(b, str)]


REPORT_ITEM_START = r"(?:\A|；|無法完成：|無法解開紅燈衝突：|無法確認合併：|本輪回報的原因與依據：)\s*"
REPORT_ITEM_END = r"(?=\Z|[\s；，。、（(])"


def _lists_blocker(text, item):
    return bool(re.search(REPORT_ITEM_START + re.escape(item.strip()) + REPORT_ITEM_END, text))


def _check_blocker(item, comment, records, reports):
    if not isinstance(item, str) or not item.strip():
        return False, []
    stopped, reason = _handoff_time(comment.get("createdAt"), "交接時間")
    gaps = [] if comment.get("url") else ["缺少交接網址"]
    gaps += [reason] if reason else []
    confirmed = not gaps
    urls = [comment["url"]] if comment.get("url") else []
    for report, blockers in reports:
        if not any(_lists_blocker(b, item) for b in blockers):
            continue
        reported, reason = _handoff_time(report.get("createdAt"), "上報時間")
        if reported and stopped and reported < stopped:
            continue
        gaps += [] if report.get("url") else ["缺少上報網址"]
        gaps += [reason] if reason else []
        if report.get("url") and reported:
            urls.append(report["url"])
    deciders = {by for by, _ in decisions.DECIDERS.values()}
    for record in records:
        if record["by"] not in deciders or record.get("kind") not in ("approve", "return"):
            continue
        if not any(re.search(re.escape(url) + r"(?![0-9A-Za-z])", record["basis"]) for url in urls):
            continue
        created, reason = _handoff_time(record["created"], "決定時間")
        if confirmed and created and created > stopped:
            return True, []
        gaps += [reason] if reason else []
    return False, list(dict.fromkeys(gaps))


def _defer_review_blockers(block, pr, cfg):
    if cfg.get("merging") or block["role"] not in ("reviewer", "tester"):
        return False
    head = pr.get("head_sha") or ""
    reviewed = block["head_sha"]
    if not head or not reviewed:
        return False
    if head.startswith(reviewed) or reviewed.startswith(head):
        return cfg.get("review_in_progress_head") == head
    return any(c["sha"].startswith(reviewed) for c in pr.get("commits", []))


def _decision_cutoff():
    try:
        with open(".herdr-tracks/settings/decision_records_since.json", encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return _handoff_cutoff()[0]
    except (OSError, ValueError, RecursionError):
        return None
    return _handoff_time(data.get("since"), "決策起算時間")[0] if isinstance(data, dict) else None


def gate_decision_records(pr, cfg):
    since = _decision_cutoff()
    created, _ = _handoff_time(pr.get("createdAt"), "PR 建立時間")
    if since and created and created < since:
        return _res("decision_records", "gate", "skip", "PR 早於升級")
    records = list(_records(pr, cfg))
    paths = set(_paths(pr.get("files", [])))
    for commit in reversed(_own_commits(pr)):
        for change in commit.get("files", []):
            if change["path"] in paths and change.get("previous_filename"):
                paths.add(change["previous_filename"])
    missing = []
    names = {os.path.basename(p) for p in paths}
    for name in sorted(names):
        if name != cfg.get("policy_name") and not re.fullmatch(r"policy(?:\.[^.]+)*\.toml", name):
            continue
        token = rf"(?<![\w.-]){re.escape(name)}(?![A-Za-z0-9_.-])"
        if not any(re.search(token, r["summary"]) and r.get("kind", "approve") == "approve" for r in records):
            missing.append(name)
    reports = list(_reports(pr, cfg))
    for _, raw, comment in _latest_handoffs(pr, cfg):
        if handoff.check_raw(raw):
            continue
        block = json.loads(raw)
        for field in ("decisions", "blockers"):
            if field == "blockers" and _defer_review_blockers(block, pr, cfg):
                continue
            for index, item in enumerate(block[field]):
                decided, gaps = _check_blocker(item, comment, records, reports) if field == "blockers" else (False, [])
                if not decided and not any(_matches_item(item, r) for r in records):
                    note = f"（{'、'.join(gaps)}）" if gaps else ""
                    missing.append(f"{block['role']} {field}[{index}]{note}")
    return _res("decision_records", "gate", "fail" if missing else "pass",
                "缺少對應決策留言：" + "、".join(missing) if missing else "決策留言齊全")


def gate_whitelist(pr, cfg):
    if not any(key in pr for key in ("head_sha", "diff", "sources")):
        return _res("whitelist_approval", "gate", "skip", "快照沒有 head 與差異，無法比對白名單")
    premises = {p for c in _own_commits(pr) if _commit_lint().kind(_full(c)) == "premise"
                for p in _paths(c.get("files", []))}
    missing, found = whitelist_approval.pending(pr, cfg, premises)
    if not missing:
        return _res("whitelist_approval", "gate", "pass", "白名單的放寬已有使用者核准" if found else "沒有放寬白名單")
    listed = "\n".join(f"- {item}\n  影響：{effect}" for item, effect in missing)
    return _res("whitelist_approval", "gate", "fail",
                f"這個 PR 會放寬 lead 可自行決定的白名單，或無法判斷是否放寬，需要使用者核准才能合併：\n{listed}\n"
                "使用者在 issue 留言同意後，由 lead 在同一則留言逐行列出上列每個項目（不含「影響」），"
                "另起一行寫「使用者核准：<留言連結>」，再重跑原指令。核准只對列出的項目有效。")


def gate_no_comments(pr):
    if "diff" not in pr:
        return _res("no_functional_comments", "gate", "skip", "快照沒有 diff")
    found = no_comment_lint.check_diff(pr["diff"], (pr.get("sources") or {}).get)
    if not found:
        return _res("no_functional_comments", "gate", "pass", "新增或修改的程式行沒有功能說明註解")
    shown = "；".join(f"{v['path']}:{v['line']} [{v['kind']}] {v['text'][:80]}" for v in found[:10])
    more = f"；另有 {len(found) - 10} 處" if len(found) > 10 else ""
    return _res("no_functional_comments", "gate", "fail",
                "程式內不寫功能說明註解（含 docstring），說明寫在 commit 訊息：" + shown + more)


def _lines(f):
    return f.get("additions", 0) + f.get("deletions", 0)


def _warn(name, value, limit, what):
    status = "warn" if value > limit else "pass"
    return _res(name, "warn", status, f"{what} {value}（門檻 {limit}）")


def warnings(pr, cfg):
    out = []
    worst = max(pr.get("commits", []) or [{"files": []}], key=lambda c: sum(_lines(f) for f in c["files"]))
    out.append(_warn("commit_lines", sum(_lines(f) for f in worst["files"]), cfg["max_commit_lines"], "單一 commit 最大變更行數"))
    wf = max((len(c["files"]) for c in pr.get("commits", [])), default=0)
    out.append(_warn("commit_files", wf, cfg["max_commit_files"], "單一 commit 最大檔案數"))
    out.append(_warn("pr_files", len(pr.get("files", [])), cfg["max_pr_files"], "PR 檔案數"))
    out.append(_warn("pr_lines", sum(_lines(f) for f in pr.get("files", [])), cfg["max_pr_lines"], "PR 變更行數"))
    out.append(_warn("pr_commits", len(pr.get("commits", [])), cfg["max_pr_commits"], "PR commit 數"))
    return out


def evaluate(pr, config=None):
    cfg = dict(DEFAULTS)
    cfg.update(config or {})
    gates = [gate_closes(pr), gate_description_format(pr), gate_chain(pr, cfg), gate_description_shas(pr), gate_table(pr),
             gate_messages(pr), gate_refactor(pr, cfg), gate_privacy(pr), gate_handoff(pr, cfg), gate_no_comments(pr),
             gate_red_author(pr, cfg), gate_builder_tests(pr, cfg),
             gate_red_tests_only(pr, cfg), gate_decision_records(pr, cfg), gate_whitelist(pr, cfg)]
    if cfg.get("require_full_suite"):
        gates.append(gate_full_suite(pr, cfg) if "statuses" in pr else _legacy_suite_snapshot(pr, cfg))
    return gates + [warn_evidence_in_description(pr), warn_merge_overlap(pr, cfg)] + warnings(pr, cfg)


def exit_code(results):
    return 1 if any(r["level"] == "gate" and r["status"] == "fail" for r in results) else 0


def judgment_checklist():
    qs = [
        "測試是否只透過 issue 約定的公開介面（seam）？",
        "有沒有 mock 自己的模組或內部協作者？",
        "期望值是否來自獨立來源，而不是用與實作相同的算法算出？",
        "紅燈的失敗原因是否與預期行為吻合？",
        "這個 PR 是否真的只處理單一事件？",
        "留言與描述是否聚焦、沒有冗餘或重複？",
        "每個影響結果的決定是否都有記錄與理由？",
    ]
    return [{"question": q, "require_reason": True} for q in qs]


ICON = {"pass": "✓", "fail": "✗", "warn": "!", "skip": "-"}


def render(results):
    lines = []
    for lvl, title in (("gate", "閘門（不通過不能合併）"), ("warn", "警示（超過門檻提醒，不擋合併）")):
        lines.append(f"## {title}")
        for r in results:
            if r["level"] == lvl:
                lines.append(f"{ICON[r['status']]} {r['name']}  {r['detail']}")
        lines.append("")
    lines.append("備註：" + DEFAULTS_NOTE)
    return "\n".join(lines)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    cfg = {}
    if "--config" in argv:
        i = argv.index("--config")
        cfg = load_config(argv[i + 1])
        del argv[i:i + 2]
    show_list = "--checklist" in argv
    argv = [a for a in argv if a != "--checklist"]
    if not argv:
        print(__doc__)
        return 2
    pr = json.load(open(argv[0], encoding="utf-8"))
    pr.setdefault("statuses", [])
    res = evaluate(pr, cfg)
    print(render(res))
    if show_list:
        print("\n## 判斷（reviewer 逐項回答是／否，並寫一句理由）")
        for it in judgment_checklist():
            print(f"- [ ] {it['question']}")
    return exit_code(res)


if __name__ == "__main__":
    sys.exit(main())
