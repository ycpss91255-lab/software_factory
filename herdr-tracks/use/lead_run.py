#!/usr/bin/env python3
"""issue lead 的命令列入口（#164）：把 lead.run_issue 需要的 verify／fix／cleanup 接到 herdr_drive.py。

用法（lead agent 在自己的 herdr pane 內執行）：
  python3 -I lead_run.py --config <設定檔> --issue <n> --slug <slug> --ws <ws> --cwd <cwd> [--base <分支>] [--dry-run]

做的事：建 worktree（一個 issue 一個）→ 驅動 builder（紅綠證據）→ PR 閘門（#126）→ 驅動 reviewer（Spec、Standards）
與 tester → 依結果退回修正或合併（--merge）→ 清理 → 最終交接留言與回報。
所有 agent 都由 herdr_drive.py 在 herdr 內啟動；本檔不自己判斷程式內容，只組任務、驗證結構化結果、套用閘門。

結束碼：0 done；2 blocked（已上報）；3 needs-decision（已上報）；
        4 waiting（驅動中的 agent 需要處理或仍在工作，stdout 的 reason／detail 說明；處理後以相同參數重跑即可接續，不會重複交派）；
        1 設定或參數錯誤；
        6 init 未完成（use 預檢，#251；讀 <ws>/.herdr-tracks/init.json，沒有略過旗標，--dry-run 也受管）。
"""
import argparse
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import time
import tomllib
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)   # python -I 不含腳本目錄
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shared"))  # 共用程式（#287）
sys.path.insert(0, os.path.join(HERE, "..", "gates"))
import approvals  # noqa: E402
import commit_tdd  # noqa: E402
import decisions  # noqa: E402
import handoff  # noqa: E402
import herdr_drive  # noqa: E402
import team_layout  # noqa: E402
import lead  # noqa: E402
import lead_io  # noqa: E402
import preflight  # noqa: E402
import report  # noqa: E402
import body_lint  # noqa: E402
import no_comment_lint  # noqa: E402
import policy  # noqa: E402
import pr_gates  # noqa: E402
import roles  # noqa: E402
import round_restart  # noqa: E402
import sandbox  # noqa: E402
import seams  # noqa: E402
import use_check  # noqa: E402
import wtlayout  # noqa: E402
import trust  # noqa: E402

TRUST_PY = os.path.abspath(trust.__file__)   # trust.py 在 shared/（#287），以模組實際位置解析，不寫死目錄（#373）

BRANCH_TYPES = ("feat", "fix", "docs", "chore", "test", "refactor")
_SLUG = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")

# builder 與 reviewer／tester 結構化結果的唯一定義（#118、#119；舊 JS 流程腳本已移除，#316）
BUILD_SCHEMA = {
    "type": "object",
    "properties": {
        "status": {"type": "string", "enum": ["done", "blocked_real", "stalled", "tests_wrong"]},
        "summary": {"type": "string"},
        "pr": {"type": "string"},
        "blockers": {"type": "array", "items": {"type": "string"}},
        "approvals": {"type": "array", "items": {"type": "string"}},
        "evidence": {
            "type": "object",
            "properties": {
                "local_tests": {"type": "boolean"}, "behavior_change": {"type": "boolean"},
                "red": {"type": "boolean"}, "green": {"type": "boolean"},
                "red_reason": {"type": "string"}, "pairs": {"type": "integer"},
            },
            "required": ["local_tests", "behavior_change", "red", "green", "red_reason", "pairs"],
        },
    },
    "required": ["status", "summary", "pr", "blockers", "approvals", "evidence"],
}
TESTW_SCHEMA = {
    "type": "object",
    "properties": {
        "status": {"type": "string", "enum": ["done", "blocked_real", "stalled"]},
        "summary": {"type": "string"},
        "blockers": {"type": "array", "items": {"type": "string"}},
        "red_commits": {"type": "array", "items": {"type": "string"}},
        "approvals": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["status", "summary", "blockers", "red_commits", "approvals"],
}
RERUN_RUN = {"type": "object", "properties": {"command": {"type": "string"}, "exit_code": {"type": "integer"},
                                              "output": {"type": "string"}},
             "required": ["command", "exit_code", "output"]}
FIND_SCHEMA = {
    "type": "object",
    "properties": {
        "axis": {"type": "string", "enum": ["spec", "standards", "tester"]},
        "findings": {"type": "array", "items": {"type": "object", "properties": {
            "file": {"type": "string"}, "issue": {"type": "string"}, "fix": {"type": "string"},
            "severity": {"type": "string", "enum": ["blocker", "major", "minor"]},
            # 重現證據（#306）：選填，缺了由 review_outcome 降為建議，不讓 driver 因 schema 不符而失敗
            "repro": {"type": "object", "properties": {
                "command": {"type": "string"}, "output": {"type": "string"}, "sha": {"type": "string"}}},
            "base": {"type": "object", "properties": {
                "reproduces": {"type": "boolean"}, "command": {"type": "string"}, "output": {"type": "string"},
                "sha": {"type": "string"}}}},
            "required": ["file", "issue", "fix", "severity"]}},
        "checks": {"type": "array", "items": {"type": "object", "properties": {
            "id": {"type": "string"}, "pass": {"type": "boolean"}, "reason": {"type": "string"},
            "rerun": {"type": "object", "properties": {side: RERUN_RUN for side in ("red", "green")}}},
            "required": ["id", "pass", "reason"]}},
    },
    "required": ["axis", "findings", "checks"],
}
FINAL_SCHEMA = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": ["pass", "fixes"]},
        "summary": {"type": "string"},
        "fixes": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["verdict", "summary", "fixes"],
}
REQUIRED_CHECKS = {
    "spec": ("requirements_met", "evidence_verified", "single_event"),
    "standards": ("seam_only", "no_internal_mock", "independent_expected", "red_reason_match", "slice_pairs"),
    "tester": (),
}


_IDENTITY = re.compile(r"\b(spec|standards|tester|final)-r(\d+)\b")
_BLOCK_RE = re.compile(r"```json\s*\n.*?\n\s*```", re.S)


class Waiting(Exception):
    """驅動中的 agent 需要處理（blocked）或還在工作（running）；lead 處理後重跑同一個指令即可接續。"""

    def __init__(self, reason, detail="", approve_cmd=None, approve_cmds=None):
        super().__init__(f"{reason}: {detail}")
        self.reason, self.detail, self.approve_cmd = reason, detail, approve_cmd
        self.approve_cmds = list(approve_cmds) if approve_cmds is not None else ([approve_cmd] if approve_cmd else [])


class DriveFailed(RuntimeError):
    pass


# 下層畫面（#380）：herdr_drive 認得的需要人畫面（信任、登入、工作目錄外讀取）立即上報；認不得的可能是啟動或重繪中的暫時畫面，
# 同一畫面跨多次輪詢持續 UNRECOGNISED_GRACE_S 秒才上報，之前回結束碼 4（lead 稍候重跑）
HUMAN_SCREEN_REASONS = tuple(r for r, _, _ in herdr_drive.BLOCK_RULES)
UNRECOGNISED_GRACE_S = 90


def screen_key(screen):
    """畫面比對鍵：去掉行尾空白與頭尾空行後的雜湊（只差重繪空白視為同一畫面）。"""
    norm = "\n".join(x.rstrip() for x in (screen or "").strip().splitlines())
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]


class WorkerNeedsHuman(DriveFailed):
    """下層 agent（builder、tester、reviewer、researcher）停在需要人的畫面（信任、登入、工作目錄外讀取…，#380）：
    使用者只與 coordinator 和 lead 互動，不操作下層 pane；這是規則或工具缺陷，verify 以 coordinator_decision 上報（needs-coordinator）。"""


RestartFailed = round_restart.RestartFailed   # 每輪重啟失敗（#247）：舊 agent 關不掉或偵測到沿用，不派工


SEAM_FORMAT_HINT = ("格式：每個 seam 一行，三個欄位都必填：`介面｜抓得到：<能抓到的問題>｜抓不到：<抓不到的問題>`，"
                    "例如 `decide(command)｜抓得到：判定錯誤｜抓不到：hook 是否被真實載入`。")


def exit_code(status):
    return {"done": 0, "blocked": 2, "needs-decision": 3}[status]


def emit_result(res):
    """輸出結果 JSON（第一行，回報行在其 report 欄位）。不寫回報檔（#371：狀態以 forge 為準，沒有讀者）。
    上報（決策請求留言已在 issue 上）時第二行是 session message 的固定格式 `<標籤> #<n> <留言連結>`（#380），
    由 lead 以 SendMessage 原樣送給 coordinator；done 不輸出。"""
    print(json.dumps(res, ensure_ascii=False))
    line = session_line(res)
    if line:
        print(line)


def session_line(res):
    """結果 → 要送給 coordinator 的一行（#380）；done、沒有上報留言連結或格式不符回 None。"""
    msg = res.get("session_message") if isinstance(res, dict) and res.get("status") != "done" else None
    if not msg:
        return None
    return msg if report.parse_session_message(msg) else None


def evidence_gaps(ev):
    """builder 的本機測試與紅綠證據缺口（#118）；沒有缺口回傳空清單。"""
    if not ev:
        return ["缺 evidence 欄位（本機測試與紅綠證據）"]
    gaps = []
    if not ev.get("local_tests"):
        gaps.append("缺本機測試記錄")
    if ev.get("behavior_change"):
        if not ev.get("red"):
            gaps.append("缺紅燈記錄")
        if not ev.get("green"):
            gaps.append("缺綠燈記錄")
        if not str(ev.get("red_reason") or "").strip():
            gaps.append("缺紅燈原因")
        if not (isinstance(ev.get("pairs"), int) and ev["pairs"] >= 1):
            gaps.append("缺紅綠 commit 對")
    return gaps


def pr_number(text):
    m = re.search(r"(?:/pull/|#)(\d+)\s*$", str(text or "")) or re.fullmatch(r"\s*(\d+)\s*", str(text or ""))
    return int(m.group(1)) if m else None


def rerun_gaps(check):
    """Spec 的 evidence_verified 重跑產物缺口（#315）：紅、綠各一次重跑的指令、整數退出碼、輸出摘要；紅須非 0、綠須為 0。"""
    rr = check.get("rerun")
    if not isinstance(rr, dict):
        return ["缺 rerun（紅、綠各一次重跑的指令、退出碼、輸出摘要）"]
    gaps = []
    for side, want_fail in (("red", True), ("green", False)):
        run = rr.get(side)
        if not isinstance(run, dict):
            gaps.append(f"缺 {side} 重跑")
            continue
        for key in ("command", "output"):
            if not (isinstance(run.get(key), str) and run[key].strip()):
                gaps.append(f"{side} 重跑缺 {key}")
        code = run.get("exit_code")
        if not isinstance(code, int) or isinstance(code, bool):
            gaps.append(f"{side} 重跑缺整數 exit_code")
        elif (code != 0) != want_fail:
            gaps.append(f"{side} 重跑退出碼 {code} 不符（紅須非 0、綠須為 0）")
    return gaps


_HEX_SHA = re.compile(r"[0-9a-fA-F]{7,40}")


def _proof(d):
    """重現證據三欄（指令、輸出摘要、SHA）都有內容且 SHA 是 7 到 40 位十六進位才算；否則回 None。"""
    if not isinstance(d, dict):
        return None
    cmd, out, sha = (str(d.get(k) or "").strip() for k in ("command", "output", "sha"))
    return (cmd, out, sha.lower()) if cmd and out and _HEX_SHA.fullmatch(sha) else None


def _in_pr(sha, pr_shas):
    return any(str(p).lower().startswith(sha) for p in pr_shas or ())


def classify_finding(f, pr_shas):
    """必須修正（blocker、major）的發現分流（#306），回傳 (類別, 理由)：
    blocking：重現證據齊全且 SHA 屬於本 PR 的 commit；pre_existing：base 上同樣重現（base 證據齊全且 SHA 不屬於本 PR）；
    suggestion：其餘一律降為建議，不擋。minor 原樣回 ("minor", "")。程式只看欄位與 SHA 歸屬，無法驗證輸出是否真實。"""
    if f.get("severity") == "minor":
        return "minor", ""
    base = f.get("base")
    b = _proof(base)
    if b and base.get("reproduces") is True and not _in_pr(b[2], pr_shas):
        return "pre_existing", f"base {b[2][:7]} 重現：{b[0]}"
    p = _proof(f.get("repro"))
    if not p:
        return "suggestion", "缺重現證據（指令、輸出摘要、7 位以上的 commit SHA）"
    if not _in_pr(p[2], pr_shas):
        return "suggestion", f"證據 SHA {p[2][:7]} 不屬於本 PR"
    return "blocking", ""


def review_outcome(results, pr_shas=(), need_rerun=True):
    """review_result 加上重現證據分流（#306）：回傳 {ok, feedback, suggestions, pre_existing}。
    降級的建議與既有問題不擋；退回時建議附在回饋後面，既有問題由 lead 列入最終交接留言。
    need_rerun（改到行為的 PR）時，Spec 的 evidence_verified 須附重跑產物，缺則視為未通過（#315）。"""
    by = {r["axis"]: r for r in results if r}
    lines, sugg, pre = [], [], []
    for axis in ("spec", "standards"):
        if axis not in by:
            lines.append(f"缺少 {axis} 面向的 review 結果")
    for axis, r in by.items():
        ids = [c["id"] for c in r.get("checks", [])]
        for need in REQUIRED_CHECKS.get(axis, ()):
            if need not in ids:
                lines.append(f"{axis} review 缺必填檢查項 {need}")
        for c in r.get("checks", []):
            if not c["pass"]:
                lines.append(f"[major] ({axis}:{c['id']}) 未通過：{c['reason']}")
            elif need_rerun and axis == "spec" and c["id"] == "evidence_verified" and rerun_gaps(c):
                lines.append(f"[major] (spec:evidence_verified) 重跑產物不齊，不算通過：{'；'.join(rerun_gaps(c))}")
        for f in r.get("findings", []):
            kind, why = classify_finding(f, pr_shas)
            if kind == "blocking":
                lines.append(f"[{f['severity']}] {f['file']}: {f['issue']} → {f['fix']}")
            elif kind == "suggestion":
                sugg.append(f"[{axis}] {f['file']}: {f['issue']} → {f['fix']}（降為建議：{why}）")
            elif kind == "pre_existing":
                pre.append(f"[{axis}] {f['file']}: {f['issue']}（{why}）")
    fb = "\n".join(f"{i}. {x}" for i, x in enumerate(lines, 1))
    if lines and sugg:
        fb += "\n\n建議（不擋，可選擇處理）：\n" + "\n".join(f"- {x}" for x in sugg)
    return {"ok": not lines, "feedback": fb, "suggestions": sugg, "pre_existing": pre}


def review_result(results, pr_shas=(), need_rerun=True):
    """兩個面向分開檢查、不合併排序（#119）：未通過的檢查項轉成 major；缺必填檢查項或缺面向視為 review 不完整。
    必須修正的發現要附屬於本 PR 的重現證據才擋（#306，pr_shas 為本 PR 的 commit SHA，空的就沒有發現能擋）。
    need_rerun（改到行為的 PR）時，Spec 的 evidence_verified 須附重跑產物（#315）。
    回傳 (通過, 回饋文字)。"""
    o = review_outcome(results, pr_shas, need_rerun)
    return o["ok"], o["feedback"]


def fetch_snapshot(io, repo, pr):
    """以 io.gh 唯讀組出 pr_gates 需要的 PR 快照（每個 commit 的檔案另查）。"""
    info = json.loads(io.gh("pr", "view", str(pr), "-R", repo, "--json", "title,body,files,comments,commits"))
    commits = []
    for c in info.get("commits", []):
        detail = json.loads(io.gh("api", f"repos/{repo}/commits/{c['oid']}"))
        # gh pr view 的 messageHeadline／messageBody 會在 72 字元截斷（加省略號），一律不用；
        # 只認 REST 的完整 commit.message 切主旨與本文，取不到就報錯，不退回截斷值（#226、#235）
        msg = ((detail.get("commit") or {}).get("message") or "")
        if not msg.strip():
            raise RuntimeError(f"取不到 commit {c['oid']} 的完整訊息（repos/{repo}/commits 回應沒有 commit.message），不使用被截斷的 messageHeadline")
        subject, _, body = msg.partition("\n")
        author = (detail.get("commit") or {}).get("author") or {}
        commits.append({"sha": c["oid"], "subject": subject.strip(), "body": body.strip("\n"),
                        "author_email": str(author.get("email") or ""),
                        "files": [{"path": f["filename"], "additions": f.get("additions", 0), "deletions": f.get("deletions", 0)}
                                  for f in detail.get("files", [])]})
    diff = io.gh("pr", "diff", str(pr), "-R", repo)
    head = commits[-1]["sha"] if commits else ""
    sources = {}
    for path in no_comment_lint.added_lines(diff):
        if head and no_comment_lint.needs_source(path):
            try:
                sources[path] = io.gh("api", "-H", "Accept: application/vnd.github.raw",
                                      f"repos/{repo}/contents/{urllib.parse.quote(path)}?ref={head}")
            except lead_io.GhError:
                continue
    return {"title": info.get("title", ""), "body": info.get("body", ""), "commits": commits, "diff": diff, "sources": sources,
            "files": [{"path": f["path"], "additions": f.get("additions", 0), "deletions": f.get("deletions", 0)}
                      for f in info.get("files", [])],
            "comments": [{"body": c.get("body", ""), "author": (c.get("author") or {}).get("login")}
                         for c in info.get("comments", [])]}


def _default_drive(argv):
    """回傳 (結束碼, stdout 最後一行, stderr)；stderr 在輸出不是 JSON 時附進上報（#361）。"""
    p = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace")
    return p.returncode, p.stdout.strip().splitlines()[-1] if p.stdout.strip() else "", p.stderr or ""


STDERR_TAIL_LINES = 8
_SECRET_KV = re.compile(r"(?i)\b([A-Z0-9_]*(?:TOKEN|SECRET|PASSWORD|PASSWD|API_KEY))(\s*[=:]\s*)\S+")


def stderr_tail(err, n=STDERR_TAIL_LINES):
    """stderr 最後 n 行，遮蔽 token 與 TOKEN=… 類的值。"""
    lines = [ln for ln in (err or "").strip().splitlines() if ln.strip()][-n:]
    return _SECRET_KV.sub(r"\1\2<REDACTED>", herdr_drive.redact("\n".join(lines)))


def _default_sh(argv, timeout=300):
    try:
        p = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           stdin=subprocess.DEVNULL, timeout=timeout)
    except subprocess.TimeoutExpired:
        return 124, f"逾時（{timeout} 秒）"
    return p.returncode, (p.stdout + p.stderr).strip()


class Runner:
    def __init__(self, io, drive, sh, snapshot, resolved, issue, slug, repo, ws, cwd, box, driver, workspace,
                 base="main", prune=None, add=None, no_behavior=False, branch_type="feat", config=None,
                 ignore_prs=(), issue_lint_since=None, skip_issue_lint=False, herdr_run=None, clock=None, policy_file=None,
                 patch_id_fn=None):
        self.io, self.drive, self.sh, self.snapshot = io, drive, sh, snapshot
        self.herdr_run = herdr_run or team_layout.subprocess_run   # 每輪重啟（#247）呼叫 herdr 用；測試注入假的
        self.clock = clock or time.time
        self.patch_id_fn = patch_id_fn   # 審查結果綁定 patch-id（#307）：測試注入；預設在 worktree 計算
        self.R, self.n, self.repo = resolved, issue, repo
        self.ws, self.cwd, self.box, self.driver, self.workspace = ws, cwd, box, driver, workspace
        self.base, self.prune, self.add, self.no_behavior = base, prune, add, no_behavior
        self.config = config   # 設定檔路徑（#174）：只傳路徑給 worktree-add.sh 與 cleanup.py，不傳 token
        self.policy_file = policy_file   # 設定檔 [policy] file 的絕對路徑（#311）；None＝預設政策
        self.branch = f"{branch_type}/{issue}-{slug}"
        self.issue_lint_since, self.skip_issue_lint = issue_lint_since, skip_issue_lint   # 既有 issue 豁免與明確略過
        self.ignore_prs = {int(x) for x in ignore_prs}   # --ignore-pr：明確放棄的舊 PR（#216）
        self.wt_path = wtlayout.locate(ws, self.branch, issue)   # <ws>/worktree/<issue>/<slug>；過渡期舊位置已存在就沿用（#238）
        self.roles, self.acct = resolved["roles"], resolved["accounts"]
        self.settings = resolved.get("agent_settings") or {}
        self.ctx = {"pr": None, "built": False, "round": 0, "pending_feedback": None, "blocker": None, "blocker_reason": None}
        self.audit_file = os.path.join(box, f"approvals-{issue}.jsonl")   # 核准稽核紀錄（#205）
        self.closed_unmerged, self.agents_closed = False, False   # 整組關閉的模式（#243）：PR 已關閉未合併或放棄 issue

    # ---- 名稱 ----
    def builder_name(self):
        return f"i{self.n}-{self.roles['coding']}-builder"

    def reviewer_name(self, axis, rnd=1):
        """reviewer／tester 每輪是全新 agent（#247）：第 1 輪 i<n>-<cli>-review-spec，第 2 輪起加 -r<輪次>；builder 名稱不隨輪次變。"""
        return round_restart.agent_name(self.n, self.kind_of(axis), axis, rnd)

    def kind_of(self, axis):
        if axis == "tester" and self.chain_on() and (self.R.get("chain") or {}).get("acceptance"):
            return self.R["chain"]["acceptance"]
        if axis == round_restart.FINAL:
            return self.R["chain"]["final_review"]
        if axis in ("spec", "standards") and self.two_stage() and (self.R.get("chain") or {}).get("code_review"):
            return self.R["chain"]["code_review"]
        return self.roles["review"]

    def two_stage(self):
        return bool(self.acct.get("final_reviewer") and (self.R.get("chain") or {}).get("final_review"))

    def account_of(self, axis):
        if axis == round_restart.FINAL:
            return self.acct.get("final_reviewer")
        if axis != "tester":
            return self.acct.get("reviewer")
        if self.chain_on() and self.acct.get("acceptance"):
            return self.acct["acceptance"]
        return self.acct.get("tester")

    def chain_on(self):
        return bool(self.acct.get("test_writer") and (self.R.get("chain") or {}).get("test_writers"))

    def writer_steps(self, cycle=1):
        if not self.chain_on():
            return []
        writers = list(self.R["chain"]["test_writers"])
        out = []
        for k, cli in enumerate(writers, 1):
            seq = (cycle - 1) * len(writers) + k
            out.append({"name": f"i{self.n}-{cli}-test-writer" + ("" if seq == 1 else f"-r{seq}"), "kind": cli,
                        "gh_user": self.acct["test_writer"], "role": "test_writer", "axis": None, "instance": seq + 1,
                        "order": k})
        return out

    def steps(self, rnd=1):
        out = self.writer_steps() + [{"name": self.builder_name(), "kind": self.roles["coding"],
                                      "gh_user": self.acct.get("builder"), "role": "coding", "axis": None}]
        for axis in round_restart.AXES:
            if axis == "tester" and not self.account_of(axis):
                continue
            user = self.account_of(axis)
            out.append({"name": self.reviewer_name(axis, rnd), "kind": self.kind_of(axis), "gh_user": user,
                        "role": "tester" if axis == "tester" else "review", "axis": axis})
        if self.two_stage():
            fin = round_restart.FINAL
            out.append({"name": self.reviewer_name(fin, rnd), "kind": self.kind_of(fin), "gh_user": self.account_of(fin),
                        "role": "final_review", "axis": fin})
        return out

    # ---- 驅動 ----
    def _step(self, name, kind, gh_user, role, task, schema, poll_s=480, instance=None):
        os.makedirs(self.box, exist_ok=True)
        task_f, schema_f = os.path.join(self.box, f"{name}.task.md"), os.path.join(self.box, f"{name}.schema.json")
        with open(task_f, "w", encoding="utf-8") as f:
            f.write(task)
        with open(schema_f, "w", encoding="utf-8") as f:
            json.dump(schema, f, ensure_ascii=False)
        writes = role in ("coding", "test_writer")
        cwd = self.wt_path if writes else self.cwd
        argv = ["python3", "-I", self.driver, "--name", name, "--task-file", task_f, "--schema-file", schema_f,
                "--tab", f"i{self.n}", "--workspace", self.workspace, "--kind", kind, "--gh-user", gh_user,
                "--cwd", cwd, "--box", self.box, "--poll-s", str(poll_s)]
        role_slot = team_layout.role_of_agent(name)   # issue team 版面位置（#271）：由 team_layout 決定，不在這裡 split
        if role == "test_writer":
            role_slot = "tester"
        if role_slot:
            argv += ["--role", role_slot]
        if instance:
            argv += ["--instance", str(instance)]
        if role == "test_writer" and kind == "claude":
            argv += ["--edit-guard", self.edit_guard_cmd(name), "--shell-guard", self.edit_guard_cmd(name)]
        if writes:
            # builder 在 worktree 內 commit 會寫共用的 .git 目錄（在 worktree 之外）：預先授權，避免逐次核准（#205）
            argv += ["--add-dir", os.path.join(self.ws, "src", ".git")]
            # commit 訊息檔與測試記錄寫在 <ws>/.box（commit_tdd.py 只認這裡）：預先授權，apply_patch 寫入不再逐次核准（#303）
            argv += ["--add-dir", os.path.join(self.ws, ".box")]
            # 結果檔寫在實際的 --box（不一定是 <ws>/.box）：一併預先授權，讓 builder 直接寫自己的結果檔（#348）
            if os.path.realpath(self.box) != os.path.realpath(os.path.join(self.ws, ".box")):
                argv += ["--add-dir", self.box]
            # builder 預設 noreply commit 身分（pane 環境變數，#222）；commit_tdd.py 固定使用這組身分提交（#303）
            login = self.acct.get("test_writer") if role == "test_writer" else self.acct.get("builder")
            gname, gemail = self.identity_for(login)
            argv += ["--git-name", gname, "--git-email", gemail]
            # codex 互動模式的指令可能看不到 pane 的環境變數（#408）：另寫 builder 不能寫的身分記錄，commit_tdd.py 以它為準
            if self.config:
                rec_role = ("test_writer" if role == "test_writer" else "builder") if self.chain_on() else None
                commit_tdd.write_record(self.ws, self.n, login, gname, gemail, self.config, role=rec_role,
                                       base=self.base if rec_role else None)
        st = self.settings.get(role) or {}
        if st.get("kind") not in (None, kind):
            st = {}
        if st.get("model"):
            argv += ["--model", st["model"]]
        if st.get("effort"):
            argv += ["--effort", st["effort"]]
        rc, data = self.parse_drive(*self.drive(argv))
        if rc != 3:
            self._screen_seen(name, None)
        if rc == 0:
            return data["result"]   # 階段結束只寫交接，不關 agent；整組在 PR 合併或關閉後由收尾一次關閉（#233）。
            # 例外：每輪 review 開始前，lead 先關閉上一輪的 reviewer 與 tester 再啟動全新的（#247，round_restart.start_round）
        if rc == 3:
            scr = data.get("screen", "")
            # approve_cmd 只給 approvals 認得的畫面（同一個 parse_prompt，#346）；認不得的（信任、登入…）不交給使用者，以 needs-coordinator 上報（#380）
            if approvals.parse_prompt(scr) is not None:
                raise Waiting("blocked", scr, self.approve_cmd(name, kind, role))
            reason, hint = data.get("reason") or "unknown", data.get("hint", "")
            since = self._screen_seen(name, scr)
            if reason in HUMAN_SCREEN_REASONS or since >= UNRECOGNISED_GRACE_S:
                raise WorkerNeedsHuman(f"{name} 停在需要人介入的畫面（{reason}"
                                       f"{'' if reason in HUMAN_SCREEN_REASONS else f'，同一畫面已持續 {int(since)} 秒'}）；"
                                       f"下層需要人介入屬規則或工具缺陷，不請使用者操作下層 pane（#380）。補法：{hint}\n{scr[-800:]}")
            raise Waiting("blocked", f"{reason}：{hint}（畫面暫時無法辨識：稍候以相同指令重跑；同一畫面持續 {UNRECOGNISED_GRACE_S} 秒"
                                     f"以上就以 needs-coordinator 上報，#380）\n{scr}")
        if rc == 5:
            raise Waiting("running", data.get("agent_status") or "")
        raise DriveFailed(data.get("error") or f"herdr_drive 結束碼 {rc}")

    def _screen_seen(self, name, screen):
        """記錄 name 目前停住的畫面（狀態檔 blocked_screens，跨多次 lead_run 輪詢）；回傳同一畫面已持續的秒數（新畫面為 0）。
        screen 為 None 表示不再停住，清掉記錄。"""
        st = round_restart.read_state(self.box, self.n)
        seen = st.get("blocked_screens") if isinstance(st.get("blocked_screens"), dict) else {}
        if screen is None:
            if name in seen:
                round_restart.update_state(self.box, self.n, blocked_screens={k: v for k, v in seen.items() if k != name})
            return 0
        now, key, rec = self.clock(), screen_key(screen), seen.get(name)
        if isinstance(rec, dict) and rec.get("key") == key and isinstance(rec.get("since"), (int, float)):
            return max(0, now - rec["since"])
        round_restart.update_state(self.box, self.n, blocked_screens={**seen, name: {"key": key, "since": now}})
        return 0

    @staticmethod
    def parse_drive(rc, out, err=""):
        """herdr_drive 的輸出轉成 (rc, data)；不是 JSON 就附 stderr 尾端（已遮蔽）上報（#361）。drive 可只回 (rc, out)。"""
        try:
            return rc, json.loads(out)
        except ValueError:
            tail = stderr_tail(err)
            raise DriveFailed(f"herdr_drive 輸出不是 JSON（結束碼 {rc}）" + (f"；stderr 尾端：\n{tail}" if tail else ""))

    def builder_identity(self):
        return self.identity_for(self.acct.get("builder"))

    def identity_for(self, login):
        """builder 帳號的 (名稱, noreply 信箱)；io 查得到帳號 id 就用 <id>+<login>@…，查不到退回 <login>@…（不含任何真實個資）。"""
        look = getattr(self.io, "git_identity", None)
        if look:
            try:
                got = look(login)
                if isinstance(got, tuple) and len(got) == 2 and all(isinstance(x, str) and x for x in got):
                    return got
            except Exception:  # noqa: BLE001
                pass
        return login, f"{login}@users.noreply.github.com"

    def approve_cmd(self, name, kind, role):
        """給 lead 處理核准提示的指令（#205）：依政策判定後才回應，並留稽核紀錄；不含 token。"""
        argrole = {"coding": "builder", "tester": "tester", "test_writer": "test_writer"}.get(role, "reviewer")
        parts = ["python3", "-I", os.path.join(HERE, "approvals.py"), "handle", "--agent", name, "--kind", kind,
                 "--role", argrole, "--worktree", self.wt_path, "--ws", self.ws, "--box", self.box,
                 "--cwd", self.wt_path if role in ("coding", "test_writer") else self.cwd, "--repo", self.repo,
                 "--audit-file", self.audit_file]
        if self.policy_file:   # 與預檢讀同一份政策（#311）；沒帶時 approvals.py 用預設政策
            parts += ["--policy", self.policy_file]
        return " ".join(shlex.quote(x) if x == "" or re.search(r"[^\w@%+=:,./-]", x) else x for x in parts)

    def edit_guard_cmd(self, name):
        parts = ["python3", "-I", os.path.normpath(os.path.join(HERE, "..", "hooks", "edit_scope_guard.py")),
                 "--role", "test_writer", "--worktree", self.wt_path, "--box", self.box, "--ws", self.ws, "--agent", name]
        if self.policy_file:
            parts += ["--policy", self.policy_file]
        return " ".join(shlex.quote(x) for x in parts)

    # ---- 任務文字 ----
    def _rules(self):
        lang = self.R.get("language", "zh-TW")
        parts = ["python3", "-I", os.path.join(HERE, "push_branch.py"), "--config", self.config or "<設定檔>", "--worktree", self.wt_path]
        push = " ".join(x if x == "<設定檔>" or not re.search(r"[^\w@%+=:,./-]", x) else shlex.quote(x) for x in parts)
        box = os.path.join(self.ws, ".box")
        msg = os.path.join(box, f"i{self.n}-commit-msg.txt")
        commit = " ".join(shlex.quote(x) if re.search(r"[^\w@%+=:,./-]", x) else x for x in
                          ("python3", "-I", os.path.join(HERE, "commit_tdd.py"), "--worktree", self.wt_path, "--message-file", msg))
        return f"""【共同規則】
- 所有 GitHub 文字用 {lang}；進度記錄在對應 issue／PR。
- 帳號：每個 gh 指令都以 GH_TOKEN=$(gh auth token --user <帳號>) 在行程內指定；絕不 gh auth switch/login、不把 token 寫進檔案或貼到任何地方。立場相對的角色絕不共用帳號。
- 不合併 PR、不排 merge queue、不開 issue、不 push 到 {self.base}；一個 issue 一個 PR（Closes #{self.n}）。
- builder 推送自己的 feature 分支一律用（固定參數；帳號取自設定檔的 builder，只推 {self.branch} 這類 feature 分支、不 force）：{push}
  不得自己拼 credential helper（git -c credential.*、GIT_ASKPASS 等），也不得直接 git push，政策會拒絕（#295）。
- 跑測試照原樣執行全套：python3 -I -m unittest discover -s <測試目錄> [-q]（可接 2>&1 | tail -n <行數>）；不得加 -W 或 PYTHONWARNINGS 隱藏警告（政策拒絕）。
- 指令被政策拒絕或未涵蓋時：不要請人手動核准單一指令。未涵蓋的指令由程式分類（#305）：只影響本 worktree 或 <ws>/.box、可還原、無對外寫入的會自動放行；違反 contract 或非重大（無法判定、對外連線、工作區外讀取…）的會被拒絕（esc），照拒絕理由改用政策允許的寫法；只有重大清單（推送到預設分支、刪除遠端資源、repo 設定、對其他 repo 留言、花費或憑證、系統權限、寫入工作區外）才上報。確實需要時在 blocked 回報引用理由，並指出政策檔（預設 herdr-tracks/policy.default.toml，或設定檔 [policy] file）要補哪一條規則。
{self._tdd_line()}
- commit 單一職責、訊息中文、結尾引用 issue；不署名。builder 不直接 git commit（多行 -m 在核准畫面會被截斷，政策拒絕）：先 git add <paths>，用 CLI 內建的編輯功能把訊息寫進 {msg}（範本 templates/commit-*.txt），再執行（固定參數；先過 commit_lint，身分固定為該帳號的 noreply 信箱，不帶 --amend／--no-verify／-a）：{commit}
  不得用 git -c user.*，也不得用 .box 下自製腳本批次建 commit（#303）。
- 程式內不寫功能說明註解（含 docstring），說明寫在 commit 訊息；只允許 shebang、編碼宣告與 noqa、type: ignore、pragma、shellcheck、env: 等標記（#415）。新增或修改的程式行由 PR 閘門 no_functional_comments 檢查，push 前可先跑 python3 -I herdr-tracks/gates/no_comment_lint.py --range origin/{self.base}..HEAD --repo .。
- 改檔一律用 CLI 內建的編輯功能（codex 為 apply_patch，claude 為 Edit）；不得用 sed -i、perl -i，或以 >、>>、tee 改寫 worktree 內的檔案（政策拒絕）。測試記錄等輸出只寫到 {box}/，不寫 /tmp 等其他位置；只看結果就接 2>&1 | tail -n <行數>（#303）。
- 結果檔：交派訊息指定的 <box>/<agent>.<hash>.result.json 是唯一合法路徑，用 CLI 內建的編輯功能直接寫入；不得先寫到 worktree 或其他位置再複製（cp、mv、重新導向），也不得寫別的 agent 或其他輪次的結果檔與 <box> 的其他控制檔（政策拒絕，#348）。
- 隱私：issue、PR、留言、commit、檔案中不放個資（姓名、信箱、主機名、內網 IP、登入名稱與家目錄路徑、token），一律用 <user>、<host>、<workdir>。
- 留言完整但聚焦、不寫客套與重貼；階段結束留交接留言，結尾附機器可讀 JSON 區塊（格式見 references/handoff.md）。
- 受操作邊界約束（references/boundaries.md）：只寫入自己的 worktree 與任務暫存目錄；政策未涵蓋的指令視為禁止，遇到就停下並回報。
- 不使用 fork：分支一律在本 repo（origin），不 fork、不從 fork 開 PR。
- 溝通層級（#380）：你只透過自己的 lead 溝通（交接留言與結果檔）；不得傳 session message（SendMessage）或以 herdr 傳訊給 coordinator、其他 issue 的 lead 或使用者，也不得請使用者操作你的 pane。需要人介入（信任、登入、核准以外的提示）就在結果檔回報 blocked，由 lead 以 needs-coordinator 上報。
- 決策記錄：影響結果的決定（批准、拒絕、退回、跳過、範圍或 seam 變更）都要留決策留言（寫決定、理由、依據），並列入交接留言的 decisions；只在 pane 或對話裡做的決定視為沒發生；builder、tester、reviewer 只能提出，不能自行放行（格式見 references/decisions.md）。"""

    def _tdd_line(self):
        if self.chain_on():
            return ("- TDD（新鏈路，#426）：紅燈由寫測試的 tester 以 test_writer 帳號提交（只改測試檔），builder 從綠燈開始；"
                    "證據寫在 commit 訊息，PR 描述只放對照表。整理程式碼另成 commit，主旨含「（REFACTOR）」，不改測試斷言；大型整理另開 issue，不混在本 PR。")
        return ("- TDD：每個行為先寫會失敗的測試並 commit（test(<scope>): red — ...）、看到它失敗，再寫最小實作並 commit；"
                "證據寫在 commit 訊息，PR 描述只放對照表。整理程式碼另成 commit，主旨含「（REFACTOR）」，不改測試斷言；大型整理另開 issue，不混在本 PR。")

    def _chain_evidence(self):
        return """【新鏈路：builder 從綠燈開始（#426）】
- 紅燈 commit 已由寫測試的 tester 提交在本分支（git log 可見，作者為 test_writer 帳號）；不得修改紅燈 commit 的測試檔，也不得自己提交紅燈 commit（commit_tdd 與 PR 閘門都會拒絕）。
- 對每個紅燈寫最小實作讓測試通過，提交綠燈 commit：主旨 feat|fix(<範圍>): <行為>（#n）；本文必填：同一指令的通過輸出，以及 Red: <對應紅燈 commit SHA>。
- 綠燈後可整理：主旨 refactor(<範圍>): （REFACTOR）<整理>（#n）；本文必填：整理前後測試皆綠的指令與結果、確認未改行為與未動測試檔，以及 Green: <綠 commit SHA>。
- 認為測試有誤（預期值錯、超出 seam、與 issue 不符）或需要新的測試時：不自行修改，結果檔 status 填 tests_wrong，在 summary 與 blockers 寫明哪個測試、為什麼；lead 會退回給寫測試的 tester。
- PR 描述在建立時一次寫好：Closes #n，加上 ## 事件、## Commit 對照表（每個行為的紅／綠／整理 SHA）、## Test seams、## 未涵蓋、## 檢查結果；描述建立後不得編輯。先以 commit_lint 與 body_lint 檢查。
- 宣告完成前，必須在本機實際跑過全部相關測試；結果檔的 evidence 欄位要如實填寫（red、pairs 指本 PR 的紅綠 commit 對）。"""

    def _evidence(self):
        return """【TDD 證據記錄在 commit 訊息，PR 描述只放對照表】
- 證據一律寫在 commit 訊息本文（範本 .agents/skills/tdd-workflow/templates/commit-red.txt、commit-green.txt、commit-refactor.txt；格式檢查 gates/commit_lint.py）。
- 紅 commit：主旨 test(<範圍>): red — <行為>（#n）；本文必填：指令、失敗輸出摘要（已遮蔽）、為何因預期的原因失敗、對應 seam。
- 綠 commit：主旨 feat|fix(<範圍>): <行為>（#n）；本文必填：同一指令的通過輸出，以及 Red: <紅 commit SHA>。
- 整理（可選）：主旨 refactor(<範圍>): （REFACTOR）<整理>（#n）；本文必填：整理前後測試皆綠的指令與結果、確認未改行為與未動測試檔，以及 Green: <綠 commit SHA>。
- 紅燈若是靠修改程式或 fixture 才製造出來的，在紅 commit 本文附 diff 證明該修改確實生效。輸出先遮蔽 secret 與個資（<REDACTED>、<user>、<host>）。
- 一個行為對應一組紅綠 commit：先寫一個會失敗的測試、看它失敗、再寫最小實作；不先寫完所有測試再寫實作。
- PR 描述在建立時一次寫好：Closes #n，加上 ## 事件（單一事件說明）、## Commit 對照表（每個行為的紅／綠／整理 SHA 與連結）、## Test seams、## 未涵蓋、## 檢查結果（一行：隱私掃描與全部測試的結論）。不重貼測試輸出；描述建立後不得編輯（不用 gh pr edit）。
- 之後的補充、退回修正新增的 commit 對照，一律用留言；修正以新增 commit 完成，各自先紅後綠。
- 格式檢查（建立前）：commit 訊息可用 python3 -I herdr-tracks/gates/commit_lint.py --repo . --range <base>..HEAD 檢查；PR 描述先寫成檔，跑 python3 -I herdr-tracks/gates/body_lint.py pr <描述檔>，通過後才 gh pr create --body-file；沒通過就依輸出的範例修正（描述建立後不得編輯，所以建立前一次寫對）。
- 宣告完成前，必須在本機實際跑過全部相關測試；沒在本機跑過的測試不算數。只改文件或註解、沒有行為變更時不需要紅綠，但仍要在本機跑相關檢查並回報。
- 結果檔的 evidence 欄位要如實填寫（local_tests、behavior_change、red、green、red_reason、pairs）。"""

    def issue_text(self, issue):
        """issue 內文加上 lead、admin 追加留言補充的段落（#312）；內文建立後不編輯，閘門與 builder 任務都讀這份。
        讀不到留言就只用內文（維持閘門，不放寬）。"""
        body = self.io.issue_body(issue)
        fn = getattr(self.io, "issue_comment_records", None)
        try:
            records = list(fn(issue)) if fn else []
        except Exception:  # noqa: BLE001
            records = []
        trusted = self.trusted_authors()
        extra = [str(r.get("body") or "") for r in records if isinstance(r, dict) and r.get("author") in trusted]
        return body_lint.with_supplements(body, extra) if extra else body

    def _seam_text(self):
        sm, errs = seams.parse_seams(self.issue_text(self.n))
        if errs:
            return ""
        lines = "\n".join(f"- {s['interface']}｜抓得到：{s['catches']}｜抓不到：{s['misses']}" for s in sm)
        return (f"Test seams（issue 約定的 seam，測試只能經由這些介面）：\n{lines}\n"
                "只測約定的 seam；認為 seam 不合適時不自行更改，在 issue 留言請 owner 同意後再改。")

    # ---- 上報後的決定（#296）----
    def trusted_authors(self):
        """能記錄決定的帳號：只有 lead 與 admin；builder、reviewer、tester 的留言不算（不能自己解除上報）。"""
        return {a for a in (self.acct.get("lead"), self.acct.get("admin")) if a}

    def _comment_records(self):
        fn = getattr(self.io, "issue_comment_records", None)
        try:
            return list(fn(self.n)) if fn else []
        except Exception:  # noqa: BLE001 - 讀不到作者就當作沒有決定（維持上報，不放寬）
            return []

    def owner_decisions(self):
        return decisions.trusted_decisions(self._comment_records(), self.trusted_authors())

    def resume_decision(self):
        """重跑時有比最新上報更新的信任決定：由程式移除 issue 上的上報標籤（含舊標籤），之後照常派工；
        決定已在 build_task 納入任務，herdr_drive 會因 task hash 改變而重新交派。沒有新決定就什麼都不動。
        標籤讀取或移除失敗只警告，不擋重新派工。回傳移除的標籤。"""
        if not decisions.resume_due(self._comment_records(), self.trusted_authors()):
            return []
        removed = []
        try:
            held = list(self.io.labels(self.n))
        except Exception as e:  # noqa: BLE001
            print(f"警告：讀不到 #{self.n} 的標籤，未移除上報標籤：{type(e).__name__}", file=sys.stderr)
            return removed
        for name in held:
            if name in report.ESCALATION_LABELS or name in report.LEGACY_LABELS:
                try:
                    self.io.remove_label(self.n, name)
                    removed.append(name)
                except Exception as e:  # noqa: BLE001
                    print(f"警告：移除 #{self.n} 的標籤 {name} 失敗：{type(e).__name__}", file=sys.stderr)
        return removed

    def _decision_text(self, found):
        if not found:
            return ""
        items = "\n".join("- " + body.replace("\n", "\n  ") for _, _, body in found)
        return ("【已記錄的決定（owner 或 coordinator 的決定，記錄於 issue，依時間由舊到新）】\n"
                "先前的上報已有決定；依下列決定繼續，不再就同一件事回報 blocked_real：\n" + items)

    def _review_context(self, found, snap, keep=5, limit=1500):
        """有信任決定時附給 reviewer 與 tester 的內容（#358）：決定全文與 PR 最新幾則留言，讓 reviewer 判斷只改 PR 說明的修正。
        沒有決定回空字串（任務不變）。"""
        if not found:
            return ""
        notes = [c for c in (snap or {}).get("comments") or [] if isinstance(c, dict) and str(c.get("body") or "").strip()][-keep:]
        lines = [self._decision_text(found), "", "依決定審查：決定不要求改程式碼時，不要求新的 commit，以 PR 最新留言判斷是否已照決定處理。"]
        if notes:
            lines += ["【PR 最新留言（由舊到新）】"]
            lines += [f"- {c.get('author') or '?'}：" + str(c["body"]).strip()[:limit].replace("\n", "\n  ") for c in notes]
        return "\n".join(lines)

    def _with_handoff(self, task, phase, role, pr, head="", identity=None):
        """任務文字結尾附交接區塊骨架（#364）：欄位與本任務 task_hash 的實際值寫死，識別只寫在留言內文。
        task_hash 由骨架之前的任務文字算出（固定值），同一份任務重組結果相同，herdr_drive 依任務 hash 續跑不受影響。"""
        th = hashlib.sha256(task.encode("utf-8")).hexdigest()[:16]
        who = f"本輪識別 {identity} 寫在留言內文（例如標題），不寫進區塊；" if identity else ""
        sha = "head_sha 填本任務指定的審查對象；" if head else "head_sha 填 push 後的 HEAD SHA（7 到 40 位十六進位）；"
        return (f"{task}\n\n【交接 JSON 區塊（照抄骨架，只改值）】\n"
                f"交接留言結尾的 JSON 區塊只能有下列 {len(handoff.KEYS)} 個欄位（{'、'.join(handoff.KEYS)}），不得新增或刪除欄位；"
                f"多一個欄位（如 id、axis）或少一個（如 task_hash），PR 閘門 handoff_schema 一律判定不合格。{who}"
                f"task_hash 固定填本任務的值 {th}，不要改；{sha}"
                f"status 只能是 {'、'.join(handoff.STATUSES)}；decisions、blockers 是字串陣列，next 是字串。\n"
                + handoff.skeleton(phase, role, self.n, pr, head, th))

    def build_task(self, feedback=None):
        found = self.owner_decisions()   # 決定納入任務文字：有新決定 → task hash 改變 → herdr_drive 重新派工；沒有 → 沿用結果
        self.ctx["decision_ids"] = [d for _, d, _ in found]
        head =(f"你是 issue #{self.n}（repo {self.repo}）的 builder。需求與驗收標準在 issue 內文與 lead、admin 的補充留言，先用 gh issue view --comments 讀完。\n"
                f"worktree：{self.wt_path}（已建立；分支 {self.branch}；只在這裡修改與 commit，不動 src）。\n"
                f"開一個 PR 到 {self.base}，描述含 Closes #{self.n}。")
        # 修正次序（#355）＝已計的 fix_rounds：每次計數的退回都不同，任務 hash 隨之改變，herdr_drive 不會回傳上一次修正的結果；
        # 重跑接續同一次修正時不變，仍接到同一個任務
        body = (f"\n\n第 {self.fix_rounds()} 次退回修正。本輪要處理的回饋（逐條修正，同樣 TDD、單一職責 commit；不同意就在 PR 留言回覆理由；修正完 push 新 commit）：\n{feedback}\n"
                "修正一律以新增 commit 完成：不得改寫、重排、刪除或合併既有 commit（含既有的紅綠 commit 對），不 force push；"
                "新的行為仍各自先紅後綠；新增的 commit 對照以留言補充，不編輯 PR 描述。"
                if feedback else "")
        evidence = self._chain_evidence() if self.chain_on() else self._evidence()
        cycle = self.ctx.get("writer_cycle", 1)
        if self.chain_on() and cycle > 1:
            body += (f"\n\n你先前回報測試有誤；寫測試的 tester 已處理（第 {cycle} 輪測試，結論見 issue 的交接留言）。"
                     "重新讀取分支上的紅燈 commit 後繼續；仍認為有誤就再回報 tests_wrong，lead 會上報。")
        task = "\n\n".join(x for x in (self._rules(), head + body, self._decision_text(found), self._seam_text(), evidence) if x)
        return self._with_handoff(task, "fix" if feedback else "build", "builder", self.ctx.get("pr") or None)

    def review_task(self, axis, pr):
        acct = self.account_of(axis)
        common = (f"{self._rules()}\n\n你是 PR #{pr}（issue #{self.n}，repo {self.repo}）的 "
                  f"{'tester' if axis == 'tester' else 'reviewer'}，帳號 {acct}（不是 builder 的帳號）。不要改任何檔案、不要操作 builder。"
                  f"第 {self.ctx['round']} 輪審查。你是本輪新啟動的 agent（識別 {round_restart.identity(axis, self.ctx['round'])}），"
                  f"用全新的 context 審查，不沿用也看不到上一輪的對話，不參考其他 reviewer 的結論；結果只回報本面向。"
                  f"交接留言內文引用上面的識別（不寫進 JSON 區塊），不要寫 agent 或模型名稱。"
                  "findings 中 severity 為 blocker 或 major 的每一項都要附 repro：實際跑過、能重現問題的 command、output（輸出摘要，個資用佔位）、"
                  "sha（執行時的 commit SHA，git rev-parse HEAD，須是本 PR 的 commit）；缺任一項或 SHA 不屬於本 PR 的，程式一律降為建議、不擋 PR。"
                  f"懷疑問題原本就存在時，在 {self.base or 'base'} 上重跑同一指令，重現就填 base（reproduces=true、command、output、sha 為 base 的 commit），"
                  "這類既有問題不擋本 PR，由 lead 列入交接留言待開後續 issue。\n")
        if self.ctx.get("head"):   # 審查對象綁 head（#355）：head 或 patch-id 一變，任務 hash 就變，herdr_drive 不會回傳舊結果
            common += (f"審查對象：PR head {self.ctx['head']}（patch-id {self.ctx.get('patch_id') or '未知'}）；只審這個 head，"
                       "交接留言的 head_sha 填它；PR head 已不是它就停止並回報，不沿用先前的結果。\n")
        if self.ctx.get("review_context"):
            common += self.ctx["review_context"] + "\n"
        if axis == "spec":
            duty = ("面向「Spec」：實作是否符合 issue 的需求與驗收標準。逐項在 checks 回答（pass、reason 一句話）："
                    "requirements_met、evidence_verified（從 commit 訊息的 Red: 找到紅綠 SHA，自己重跑紅 commit 的測試確認它在實作前確實失敗、綠 commit 後通過；"
                    "改到行為的 PR 在此項附 rerun：red 與 green 各填 command（實際跑的指令）、exit_code（退出碼，紅非 0、綠為 0）、"
                    "output（輸出摘要），缺則不算通過）、"
                    "single_event（PR 只處理這個 issue，沒夾帶無關修改或個資）。axis 填 spec。完成後以 gh pr review --comment 或留言送出 review。")
        elif axis == "standards":
            duty = ("面向「Standards」：是否符合 repo 規範與慣例，以及測試與程式碼品質。逐項在 checks 回答："
                    "seam_only、no_internal_mock、independent_expected、red_reason_match、slice_pairs；"
                    "另檢查 commit 訊息是否含必填證據（指令、輸出、Red:／Green: SHA）、commit 單一職責與個資，結論以留言記錄。"
                    f"若含（REFACTOR）commit，以 python3 -I herdr-tracks/use/refactor_check.py --repo . origin/{self.base}..HEAD 驗證它沒有修改測試檔。"
                    f"以 python3 -I herdr-tracks/gates/no_comment_lint.py --range origin/{self.base}..HEAD --repo . 確認新增或修改的程式行沒有功能說明註解或 docstring，並檢查允許的標記沒有夾帶說明（#415）。"
                    "axis 填 standards。完成後以 gh pr review --comment 送出 review。")
            if self.chain_on():
                duty += ("新鏈路（#426）：紅燈 commit 由寫測試的 tester 集中在前、綠燈在後，不要求逐一交錯；"
                         "slice_pairs 檢查每個行為恰有一個紅燈 commit 與一個 Red: 指向它的綠燈 commit。")
        else:
            duty = (f"獨立驗證，不信任 builder 的自述：在拋棄式 worktree（在 {self.ws}/worktree/{self.n}/ 底下另開一個乾淨的 worktree，第二層 slug 用 verify，不要用 builder 的）檢出紅 commit 的 SHA，確認它的測試確實失敗；再檢出綠 commit 的 SHA，確認同一指令通過；SHA 取自 commit 訊息的 Red: 與對照表。結果、指令與輸出（個資用佔位）以留言記錄在 PR，不編輯任何既有留言或描述。"
                    "另試至少三個 builder 沒涵蓋的邊界或反例；只讀不改。axis 填 tester，checks 填空陣列。")
        tester = axis == "tester"
        return self._with_handoff(common + duty, "test" if tester else "review", "tester" if tester else "reviewer", pr,
                                  self.ctx.get("head") or "", round_restart.identity(axis, self.ctx["round"]))

    def writer_task(self, step, prev, feedback=None):
        msg = os.path.join(self.ws, ".box", f"i{self.n}-commit-msg.txt")
        commit = " ".join(shlex.quote(x) if re.search(r"[^\w@%+=:,./-]", x) else x for x in
                          ("python3", "-I", os.path.join(HERE, "commit_tdd.py"), "--worktree", self.wt_path, "--message-file", msg))
        head = (f"你是 issue #{self.n}（repo {self.repo}）寫測試的 tester（第 {step['order']} 位），帳號 {step['gh_user']}"
                f"（不是 builder 的帳號）。需求與驗收標準在 issue 內文與 lead、admin 的補充留言，先用 gh issue view --comments 讀完。\n"
                f"worktree：{self.wt_path}（分支 {self.branch}；只在這裡修改與 commit，不動 src）。\n"
                "只寫測試、不寫實作：只能修改測試檔與自己的結果檔，改到測試檔以外的檔案會被 commit_tdd 與 PR 閘門拒絕。"
                "每個行為各一個紅燈 commit（test(<範圍>): red — <行為>（#n），本文寫指令、失敗輸出摘要、為何因預期原因失敗、對應 seam），"
                "實際跑過、確認因預期行為缺失而失敗；不 push、不開 PR（builder 綠燈後推送）。\n"
                f"提交一律：先 git add <測試檔>，訊息寫進 {msg}，再執行 {commit}"
                "（身分固定為 test_writer 帳號的 noreply 信箱；只接受紅燈主旨與測試檔）。")
        if prev:
            head += (f"\n你是全新的 agent，負責確認前一位（{prev}）的測試：逐一檢查是否只經 Test seams、預期值是否獨立、"
                     "是否涵蓋驗收標準；不足就補寫並以紅燈 commit 提交，不修改或刪除前一位的測試。"
                     "確認結果（通過或補了哪些）寫在交接留言。")
        else:
            head += "\n依 issue 的 Test seams 寫測試。"
        if feedback:
            head += f"\n\nbuilder 回報測試有誤，請判斷並處理（同意就以新的紅燈 commit 修正，不同意就在交接留言說明理由）：\n{feedback}"
        head += "\n結果檔 red_commits 填本次提交的紅燈 commit SHA。"
        task = "\n\n".join(x for x in (self._rules(), head, self._seam_text()) if x)
        return self._with_handoff(task, "test", "tester", None)

    def _writers(self, cycle=1, feedback=None):
        prev = None
        for st in self.writer_steps(cycle):
            r = self._step(st["name"], st["kind"], st["gh_user"], "test_writer",
                           self.writer_task(st, prev, feedback if prev is None else None), TESTW_SCHEMA, instance=st["instance"])
            if r["status"] != "done":
                self._hold(f"寫測試的 tester {st['name']} 無法完成：" + ("；".join(r["blockers"]) or r["summary"] or r["status"]),
                           "unrecoverable")
                return
            prev = st["name"]
        self.ctx["tests_written"] = True
        round_restart.update_state(self.box, self.n, writers_done=cycle)

    def restore_writers(self):
        if "writer_cycle" in self.ctx:
            return
        st = round_restart.read_state(self.box, self.n)
        cycle = st.get("writer_cycle") if isinstance(st.get("writer_cycle"), int) else 1
        self.ctx["writer_cycle"] = cycle
        if st.get("writers_done") == cycle:
            self.ctx["tests_written"] = True

    # ---- worktree ----
    def ensure_worktree(self):
        if os.path.exists(self.wt_path):
            return
        if not self.add:
            raise DriveFailed("沒有 worktree-add 腳本可用（--add）")
        argv = [self.add, self.ws, self.branch]
        envs = []
        if self.base:
            envs.append(f"WT_BASE={self.base}")   # 解析後的預設分支（#185）
        if self.config:
            envs.append(f"HERDR_TRACKS_CONFIG={self.config}")
        if envs:
            argv = ["env"] + envs + argv
        rc, out = self.sh(argv, timeout=120)
        if rc != 0:
            raise DriveFailed(f"建立 worktree 失敗：{out[:300]}")

    # ---- lead.run_issue 需要的三個動作 ----
    def _builder(self, feedback=None):
        self.ensure_worktree()
        r = self._step(self.builder_name(), self.roles["coding"], self.acct["builder"], "coding",
                       self.build_task(feedback), BUILD_SCHEMA)
        if r["status"] == "tests_wrong" and self.chain_on():
            self._tests_wrong(r, feedback)
            return
        if r["status"] != "done":
            ids = self.ctx.get("decision_ids") or []
            # 依決定重新派工後仍受阻：問題文字帶決定 id，上報去重（#218）才會留新的上報留言，而不是沿用決定之前的那則
            pre = f"builder 依決定 {'、'.join(ids)} 重新派工後仍無法完成：" if ids else "builder 無法完成："
            # builder 自己回報的阻礙可能是登入或外部權限：交給人（#367）
            self._hold(pre + ("；".join(r["blockers"]) or r["summary"] or r["status"]), "unrecoverable")
            return
        self.ctx["built"] = True
        pr = pr_number(r["pr"])
        if pr:
            self.ctx["pr"] = pr
        gaps = evidence_gaps(r["evidence"])
        self.ctx["pending_feedback"] = ("builder 證據不齊：" + "；".join(gaps)) if gaps else None

    def _tests_wrong(self, r, feedback):
        cycle = self.ctx.get("writer_cycle", 1)
        why = "；".join(r["blockers"]) or r["summary"] or "未說明"
        if cycle >= 2:
            self._hold(f"builder 第 {cycle} 次回報測試有誤（寫測試的 tester 已依回報處理過），不再自動往返：{why}",
                       "coordinator_decision")
            return
        self.ctx["writer_cycle"] = cycle + 1
        round_restart.update_state(self.box, self.n, writer_cycle=cycle + 1)
        self._writers(cycle + 1, why)
        if not self.ctx["blocker"]:
            self._builder(feedback)

    def lint_applies(self):
        """issue 格式閘門是否套用：既有 issue 豁免（body_lint.is_exempt）或 --skip-issue-lint 都不套用。"""
        return not self.exempt() and not self.skip_issue_lint

    def exempt(self):
        """既有 issue 豁免 Test seams 與格式檢查；與 body_lint 共用同一個判斷函式（#242），缺設定（None）不豁免。"""
        return body_lint.is_exempt(self.n, self.issue_lint_since)

    def _is_research(self, issue):
        """issue 是否掛了 research 標籤；查不到標籤時視為否（維持閘門，不放寬）。"""
        has = getattr(self.io, "has_label", None)
        try:
            return bool(has and has(issue, "research"))
        except Exception:  # noqa: BLE001
            return False

    def gate_config(self):
        cfg = {"trusted_authors": self.handoff_authors()}
        if self.chain_on():
            cfg.update(test_writer_accounts=[self.acct["test_writer"]], builder_account=self.acct.get("builder"))
        return cfg

    def handoff_authors(self):
        """PR gate 的受信任留言作者（#316）：設定檔 [forge.accounts] 的所有帳號；其他人的交接區塊不算數。"""
        return sorted({a for a in self.acct.values() if isinstance(a, str) and a.strip()})

    @staticmethod
    def _stop(text, reason):
        """停止點（#367）：每個 blocker 都要指定上報原因（report.STOP_REASONS）。內建停止點（驅動失敗、重啟失敗、
        head 未變、交接留言補不齊…）用 coordinator_decision（needs-coordinator），只有可能需要人的才用 unrecoverable。
        test_needs_coordinator 掃描本檔：沒有原因的 blocker 字面值、在 _hold 以外指定 ctx["blocker"] 都會失敗。"""
        if reason not in report.STOP_REASONS:
            raise ValueError(f"停止點的原因不合法：{reason!r}（可用：{', '.join(report.STOP_REASONS)}）")
        return {"blocker": text, "reason": reason}

    def _hold(self, text, reason):
        """把停止點記在 ctx，下一次 verify 回傳（原因一併保留）。"""
        self._stop(text, reason)
        self.ctx["blocker"], self.ctx["blocker_reason"] = text, reason

    def _held(self):
        return self._stop(self.ctx["blocker"], self.ctx["blocker_reason"])

    def verify(self, issue):
        try:
            if self.ctx["blocker"]:
                return self._held()
            if not self.no_behavior and not self.exempt():
                research = self._is_research(issue)   # research 類不改行為：Test seams 免填（#228 追加）
                text = self.issue_text(issue)
                _, errs = ([], []) if research else seams.parse_seams(text)
                if errs:
                    return {"decision": {"kind": "seam_change", "question": f"#{issue} 的 Test seams 缺漏或不完整：{'；'.join(errs)}。"
                                         "不能進入 builder 階段。issue 內文建立後不編輯：請 owner 在 issue 追加留言提供「## Test seams」段落（lead 重跑時會讀取），"
                                         "或關閉本 issue 後另開。" + SEAM_FORMAT_HINT,
                                         "options": None, "recommendation": None}}
                errs = [] if not self.lint_applies() else body_lint.check_issue(text, "research" if research else "bug" if self.branch.startswith("fix/") else "feature")
                if errs:
                    return {"decision": {"kind": "scope_change", "question": f"#{issue} 的內文缺必填段落或格式不符：{'；'.join(errs)}。"
                                         "不能進入 builder 階段。issue 內文建立後不編輯：請 owner 在 issue 追加留言，"
                                         "以範本 .agents/skills/tdd-workflow/templates/issue.md 的段落標題提供缺漏段落（lead 重跑時會讀取），"
                                         "或關閉本 issue 後另開（另開前用 python3 -I herdr-tracks/gates/body_lint.py issue <內文檔> 檢查）。",
                                         "options": None, "recommendation": None}}
            if self.chain_on():
                self.restore_writers()
            if self.chain_on() and not self.ctx["built"] and not self.ctx.get("tests_written"):
                self.ensure_worktree()
                self._writers()
                if self.ctx["blocker"]:
                    return self._held()
            if not self.ctx["built"]:
                self._builder()
                if self.ctx["blocker"]:
                    return self._held()
            if self._resume_fix():   # 上一輪的退回已交給 builder 但還沒修完（重跑）：先等它修完，不重審也不重建（#355）
                return self._held()
            if self.ctx["pending_feedback"]:
                fb, self.ctx["pending_feedback"] = self.ctx["pending_feedback"], None
                return {"gates_ok": False, "review": "return", "feedback": fb}
            if not self.ctx["pr"]:
                return self._stop("builder 沒有回報可辨識的 PR", "coordinator_decision")
            try:
                binding, bad = self._binding()   # 先記下驗收對象再跑閘門與審查（#313）：合併時逐項比對
            except lead_io.GhError as e:
                return self._stop(f"讀取驗收對象失敗：{e}", "unrecoverable")   # gh 失敗可能是權限或登入
            if bad:
                return {"gates_ok": False, "review": "return", "feedback": bad}
            snap = self.snapshot(self.ctx["pr"])
            gates = pr_gates.evaluate(snap, self.gate_config())
            if pr_gates.exit_code(gates) != 0:
                failed = [g for g in gates if g["level"] == "gate" and g["status"] == "fail"]
                bad = [f"閘門未通過：{g['name']} {g['detail']}".strip() for g in failed]
                if all(g["name"] == "handoff_schema" for g in failed):
                    key = self._handoff_fail_key(snap, binding)
                    seen = self.ctx.setdefault("handoff_seen", set())
                    if key in seen:   # 本行程已依同一則不合格留言退回過，閘門仍不合格：停下上報，不再退回、不無限重跑（#364）
                        return self._stop(f"已退回補交接留言，但同一個 head 上同一則交接留言仍不合格（{bad[0]}）", "coordinator_decision")
                    targets, unknown = self._handoff_targets(snap)
                    if unknown:   # 判定不出是哪一位 reviewer 寫的：上報，不退給 builder（#364）
                        return self._stop("交接區塊不合格，但判定不出寫出留言的角色（內文沒有 spec-r<n>／standards-r<n>／tester-r<n> 識別）："
                                          + "；".join(unknown), "coordinator_decision")
                    seen.add(key)
                    self.ctx["gate_key"] = key
                    self.ctx["gate_redo"] = [dict(t, head=self._snap_head(snap, binding)) for t in targets]
                return {"gates_ok": False, "review": "return", "feedback": "\n".join(f"{i}. {x}" for i, x in enumerate(bad, 1))}
            self.ctx["round"] += 1
            self.ctx["verdict_round"] = None
            head = self.ctx["head"] = (binding or {}).get("head_sha") or None
            pid = self.ctx["patch_id"] = self.patch_id()
            found = self.owner_decisions()   # 決定綁進輪次（#358）：決定內容一變，同一個 head 也開新一輪審查
            self.ctx["decision"] = round_restart.decision_key(found)
            self.ctx["review_context"] = self._review_context(found, snap) if self.ctx["decision"] else ""   # 只隨 owner 決定附上，開輪時記下
            repeat = self._pick_round(head, pid, binding)   # 輪次綁 head（#355）：head 或 patch-id 變了就開新一輪，不看行程內的計數
            if repeat:
                return repeat
            reused = self.reuse_round(self.ctx["round"], binding, pid)   # patch-id 與上一輪相同就沿用結果，不重開 reviewer 與 tester（#307）
            if reused:
                return reused
            vendor = self.final_vendor_problem()
            if vendor:
                return self._stop(vendor, "coordinator_decision")
            rnd, steps = self.start_round(self.ctx["round"])
            final = next((s for s in steps if s["axis"] == round_restart.FINAL), None)
            steps = [s for s in steps if s["axis"] != round_restart.FINAL]
            # 同時派出（#317）：先逐一交派（poll 0，只交派不等），三位都在跑之後才逐一等結果；交派仍依序，避免同時改版面
            tasks = {s["name"]: self.review_task(s["axis"], self.ctx["pr"]) for s in steps}
            done, blocked = {}, []
            for s in steps:
                try:
                    done[s["name"]] = self._step(s["name"], s["kind"], s["gh_user"], s["role"], tasks[s["name"]], FIND_SCHEMA,
                                                 poll_s=0)
                except Waiting as w:
                    if w.reason != "running":
                        blocked.append(w)
            if blocked:
                cmds = [c for w in blocked for c in w.approve_cmds]
                raise Waiting("blocked", "\n\n".join(w.detail for w in blocked), cmds[0] if cmds else None, approve_cmds=cmds)
            results = []
            for s in steps:
                results.append(done[s["name"]] if s["name"] in done else
                               self._step(s["name"], s["kind"], s["gh_user"], s["role"], tasks[s["name"]], FIND_SCHEMA))
                round_restart.confirm_fresh(self.n, f"i{self.n}", self.box, rnd, s["axis"], s["name"], self.herdr_run,
                                            workspace=self.workspace)
            o = review_outcome(results, [c.get("sha", "") for c in snap.get("commits", [])],
                               need_rerun=pr_gates.is_behavior_change(snap))
            if final:
                round_restart.record_stage(self.box, self.n, rnd, "code_review", "pass" if o["ok"] else "return")
            if o["ok"] and final:
                o = self._final_review(final, rnd, results, o)
            round_restart.record_verdict(self.box, self.n, rnd, self.ctx["pr"], self.ctx.get("patch_id"), o["ok"], o["feedback"],
                                         suggestions=o["suggestions"], pre_existing=o["pre_existing"], head=head,
                                         decision=self.ctx.get("decision"))
            self.ctx["verdict_round"] = rnd
            return self._verdict_result(o["ok"], o["feedback"], o["suggestions"], o["pre_existing"], binding)
        except DriveFailed as e:   # 工具缺陷：coordinator 依 contract 決定（needs-coordinator，#367）
            return self._stop(f"驅動 agent 失敗：{e}", "coordinator_decision")
        except RestartFailed as e:   # 舊 agent 關不掉或偵測到沿用上一輪：不派工，judge 上報 coordinator_decision（needs-coordinator，#367）
            return self._stop(f"每輪重啟失敗：{e}", "coordinator_decision")

    def _final_review(self, step, rnd, results, o):
        r = self._step(step["name"], step["kind"], step["gh_user"], step["role"], self.final_task(rnd, results, o),
                       FINAL_SCHEMA)
        round_restart.confirm_fresh(self.n, f"i{self.n}", self.box, rnd, round_restart.FINAL, step["name"], self.herdr_run,
                                    workspace=self.workspace)
        round_restart.confirm_distinct(self.box, self.n, rnd, round_restart.FINAL, round_restart.AXES)
        round_restart.record_stage(self.box, self.n, rnd, "final", r["verdict"])
        if r["verdict"] == "pass":
            return o
        items = [x for x in r.get("fixes") or [] if str(x).strip()] or [r.get("summary") or "最後把關未通過"]
        fb = "最後把關退回（修正後從第一段審查重跑）：\n" + "\n".join(f"{i}. {x}" for i, x in enumerate(items, 1))
        return dict(o, ok=False, feedback=fb)

    def merge_guard(self, issue, binding=None):
        if not self.two_stage():
            return None
        return round_restart.two_stage_problem(round_restart.read_state(self.box, self.n), (binding or {}).get("head_sha"))

    def final_vendor_problem(self):
        if not self.two_stage() or self.R.get("same_vendor_override") is not None:
            return None
        kind, builder = self.kind_of(round_restart.FINAL), self.roles["coding"]
        if roles.VENDOR[kind] != roles.VENDOR[builder]:
            return None
        return (f"final_review（{kind}）與 builder（{builder}）同廠牌，且沒有使用者經 init 確認的同廠牌記錄；"
                f"不派最後把關、不合併。請在設定檔 [roles] final_review 改成不同廠牌，或請使用者在終端機執行 {roles.INIT_COMMAND}")

    def final_task(self, rnd, results, o):
        pr, acct = self.ctx["pr"], self.account_of(round_restart.FINAL)
        ident = round_restart.identity(round_restart.FINAL, rnd)
        task = (f"{self._rules()}\n\n你是 PR #{pr}（issue #{self.n}，repo {self.repo}）的最後把關，帳號 {acct}（不是 builder 的帳號）。"
                f"第 {rnd} 輪審查的第二段：第一段審查（Spec、Standards）與驗收 tester 都已通過，你是本輪新啟動的 agent（識別 {ident}），"
                "沒有參與第一段，用全新的 context 看整個 PR：diff、紅綠 commit 鏈、驗收 tester 的結果與第一段審查的結果。"
                "不要改任何檔案、不要操作 builder。結果檔 verdict 填 pass（可合併）或 fixes（要修正），"
                "fixes 逐條寫要修正的問題與位置，summary 一句話總結；完成後以 gh pr review --comment 送出，"
                "交接留言內文引用上面的識別（不寫進 JSON 區塊），不要寫 agent 或模型名稱。\n")
        if self.ctx.get("head"):
            task += (f"審查對象：PR head {self.ctx['head']}（patch-id {self.ctx.get('patch_id') or '未知'}）；只審這個 head，"
                     "PR head 已不是它就停止並回報。\n")
        if self.ctx.get("review_context"):
            task += self.ctx["review_context"] + "\n"
        task += ("【第一段審查與驗收 tester 的結果】\n"
                 + "\n".join(json.dumps(x, ensure_ascii=False, sort_keys=True) for x in results))
        if o.get("suggestions"):
            task += "\n【第一段降為建議的發現】\n" + "\n".join(f"- {x}" for x in o["suggestions"])
        return self._with_handoff(task, "review", "reviewer", pr, self.ctx.get("head") or "", ident)

    @staticmethod
    def _snap_head(snap, binding=None):
        commits = snap.get("commits") or []
        return (binding or {}).get("head_sha") or (commits[-1].get("sha") if commits else "") or ""

    def _handoff_fail_key(self, snap, binding=None):
        """只因交接區塊不合格而退回時的計數鍵（#364）：head 加上不合格區塊（作者與原文）的 hash；同一則留言在同一個 head 上鍵相同。"""
        head = self._snap_head(snap, binding)
        fails = pr_gates.handoff_failures(snap, dict(pr_gates.DEFAULTS, trusted_authors=self.handoff_authors()))
        ids = sorted(f"{(f['author'] or '').strip().lower()}\n{f['raw']}" for f in fails)
        return f"{head}:" + hashlib.sha256("\n\n".join(ids).encode("utf-8")).hexdigest()[:16]

    def _handoff_targets(self, snap):
        """不合格交接留言要退回的對象（#364）：回傳 (targets, 判定不出的說明)。builder 的區塊照舊退給 builder（axis 為 None）；
        tester／reviewer 依留言內文與角色一致的識別（如 tester-r3、spec-r2）找該輪 agent；tester 沒有識別用最近一輪；
        reviewer 沒有識別（或角色不明）判定不出是哪一位。"""
        last, _ = round_restart.last_round(round_restart.read_state(self.box, self.n))
        rnd_now = last or self.ctx.get("round") or 1
        targets, unknown = [], []
        for f in pr_gates.handoff_failures(snap, dict(pr_gates.DEFAULTS, trusted_authors=self.handoff_authors())):
            axes = ("tester",) if f["role"] == "tester" else ("spec", "standards", "final") if f["role"] == "reviewer" else ()
            m = next((x for x in _IDENTITY.finditer(_BLOCK_RE.sub("", f["body"] or "")) if x.group(1) in axes), None)
            if f["role"] == "builder":
                t = {"axis": None, "round": None}
            elif m:   # 識別須與區塊角色一致：內文順帶提到其他角色的識別不算
                t = {"axis": m.group(1), "round": int(m.group(2))}
            elif f["role"] == "tester":
                t = {"axis": "tester", "round": rnd_now}
            else:
                unknown.append(f"{f['author'] or '?'} 的 {f['role'] or '未知角色'} 區塊")
                continue
            t["errors"] = f["errors"]
            if t not in targets:
                targets.append(t)
        return targets, unknown

    def redo_handoff_task(self, axis, rnd, errors, head=""):
        """請寫出不合格交接留言的 reviewer／tester 補一則合格留言的任務（#364）：不重做審查，只補交接；文字固定，重跑接到同一個任務。"""
        tester = axis == "tester"
        ident = round_restart.identity(axis, rnd)
        acct = self.account_of(axis)
        fill = ("結果檔 verdict、fixes、summary 沿用原本的結論（pass 或 fixes）。" if axis == round_restart.FINAL
                else "結果檔 axis 填 " + axis + "，findings 填原本的結論（沒有就空陣列），checks 填空陣列。")
        task = (f"{self._rules()}\n\n你是 PR #{self.ctx['pr']}（issue #{self.n}，repo {self.repo}）第 {rnd} 輪的 "
                f"{'tester' if tester else 'reviewer'}（識別 {ident}），帳號 {acct}。不要改任何檔案、不要操作 builder。\n"
                f"你在本 PR 留的交接留言，結尾的 JSON 區塊沒通過 PR 閘門 handoff_schema：{'；'.join(errors)}。\n"
                "不重做審查：在 PR 補一則新的交接留言（不編輯、不刪除舊留言），內文引用識別並沿用原本的結論與 findings，"
                "結尾區塊照下面骨架填寫。" + fill)
        return self._with_handoff(task, "test" if tester else "review", "tester" if tester else "reviewer", self.ctx["pr"],
                                  head, ident)

    def _redo_handoff(self, t):
        axis, rnd = t["axis"], t["round"]
        rec = round_restart.round_record(round_restart.read_state(self.box, self.n), rnd).get("agents") or {}
        name = (rec.get(axis) or {}).get("name") if isinstance(rec.get(axis), dict) else None
        tester = axis == "tester"
        final = axis == round_restart.FINAL
        self._step(name or self.reviewer_name(axis, rnd), self.kind_of(axis),
                   self.account_of(axis), "tester" if tester else "final_review" if final else "review",
                   self.redo_handoff_task(axis, rnd, t["errors"], t.get("head") or ""), FINAL_SCHEMA if final else FIND_SCHEMA)

    # ---- 審查結果綁定 patch-id（#307）----
    def patch_id(self):
        """本輪 PR diff 的 patch-id：在 worktree 以 origin/<base> 與 HEAD 的 merge-base 計算（只計算，不 rebase、不 fetch）。"""
        if self.patch_id_fn:
            return self.patch_id_fn()
        return round_restart.patch_id(self.wt_path, f"origin/{self.base}" if self.base else None)

    def _pick_round(self, head, pid, binding=None):
        """依狀態檔決定本輪輪次（#355）。讀不到 head 時維持原本的行程內計數。
        最近一輪的審查對象（PR、head、patch-id）與目前相同：還沒有結果就接續該輪；已有結果就是「沒有新 commit 的重跑」——
        回傳該輪結果但不開新一輪、也不再計失敗（fix 依輪次只計一次）；builder 在本行程已依該輪回饋修完卻沒有新 commit，回傳 blocker。
        對象不同（含沒有 head 的舊記錄）：開新一輪＝最近一輪 + 1，舊結果一律不沿用。"""
        if not head:
            return None
        state = round_restart.read_state(self.box, self.n)
        last, rec = round_restart.last_round(state)
        if not last:
            return None
        stale = isinstance(rec.get("verdict"), dict) and not round_restart.verdict_trusted(state, last)   # 結果沿用自缺 head 的輪次（#358）
        if stale or not round_restart.same_target(rec, self.ctx["pr"], head, pid, self.ctx.get("decision")):
            self.ctx["round"] = last + 1
            return None
        self.ctx["round"] = last
        v = rec.get("verdict")
        if not isinstance(v, dict):
            return None
        if last in self.ctx.setdefault("refixed", set()):
            return self._stop(f"builder 已依第 {last} 輪的回饋修正並回報完成，但 PR #{self.ctx['pr']} 的 head 仍是 {head[:12]}"
                              f"（內容沒有改變）；第 {last} 輪的結果只對這個 head 有效，不重開審查、不再累加失敗次數",
                              "coordinator_decision")
        self.ctx["verdict_round"] = last
        return self._reused_result(v, binding)

    def _resume_fix(self):
        """最近一輪的退回已交給 builder（mark_fix）但沒有記錄完成：以同一份回饋再驅動 builder（herdr_drive 依任務 hash 接續，
        還在跑就丟 Waiting）。回傳是否有 blocker。"""
        last, rec = round_restart.last_round(round_restart.read_state(self.box, self.n))
        fx = rec.get("fix")
        if not isinstance(fx, dict) or fx.get("done") or last in self.ctx.setdefault("refixed", set()):
            return False
        self._fix_builder(last, fx.get("feedback", ""))
        return bool(self.ctx["blocker"])

    def _fix_builder(self, rnd, feedback):
        self._builder(feedback)
        if rnd and not self.ctx["blocker"]:
            round_restart.mark_fix(self.box, self.n, rnd, feedback, done=True)
            self.ctx.setdefault("refixed", set()).add(rnd)

    def reuse_round(self, rnd, binding=None, pid=None):
        """patch-id 與最近一輪有結果的審查相同（同一個 PR）就沿用該輪結果：不關閉、不啟動任何 reviewer 或 tester，
        記入狀態檔並在 issue 留沿用的交接留言；回傳 verify 的結果。不同或算不出來回傳 None，照每輪重啟（#247）。
        重跑同一輪：已沿用過就回傳同一個結果、不重貼留言；本輪已重啟過就不沿用。"""
        state = round_restart.read_state(self.box, self.n)
        cur = round_restart.round_record(state, rnd)
        if cur.get("reused_from") is not None and isinstance(cur.get("verdict"), dict):
            self.ctx["verdict_round"] = rnd
            return self._reused_result(cur["verdict"], binding)
        if cur.get("restarted"):
            return None
        found = round_restart.reusable_verdict(state, rnd, self.ctx["pr"], pid, self.ctx.get("decision"))
        if not found:
            return None
        prev, v = found
        round_restart.record_verdict(self.box, self.n, rnd, self.ctx["pr"], pid, v["review"] == "pass", v.get("feedback", ""),
                                     reused_from=prev, suggestions=v.get("suggestions") or [],
                                     pre_existing=v.get("pre_existing") or [], head=self.ctx.get("head"),
                                     decision=self.ctx.get("decision"))
        self.ctx["verdict_round"] = rnd
        try:
            self.io.comment(self.n, round_restart.reuse_comment(self.n, rnd, prev, pid, v, self.ctx["pr"],
                                                                head=self.ctx.get("head") or ""))
        except Exception as e:  # noqa: BLE001 - 留言失敗不擋；沿用已記在狀態檔
            print(f"警告：第 {rnd} 輪的沿用留言失敗：{type(e).__name__}", file=sys.stderr)
        return self._reused_result(v, binding)

    def _reused_result(self, v, binding=None):
        return self._verdict_result(v.get("review") == "pass", v.get("feedback", ""), v.get("suggestions") or [],
                                    v.get("pre_existing") or [], binding)

    def _verdict_result(self, ok, feedback, suggestions, pre_existing, binding=None):
        """verify 的審查結果；既有問題跨輪累積（去重），合併後列入最終交接留言（#306），沿用的結果（#307）同樣併入。"""
        pre = self.ctx.setdefault("pre_existing", [])
        pre += [x for x in pre_existing if x not in pre]
        res = {"gates_ok": True, "review": "pass" if ok else "return", "feedback": feedback,
               "suggestions": list(suggestions), "pre_existing": list(pre)}
        if binding:   # 驗收對象（#313）綁本輪讀到的 head：沿用結果時也一樣，合併時逐項比對
            res["binding"] = binding
        return res

    def _binding(self):
        """驗收對象（#313）：回傳 (repo、PR 編號、base、完整 head SHA, 退回理由)。base 須為本次設定的 base、
        head 分支須為本 issue 的分支，否則退回 builder。io 沒有 pr_binding 時回 (None, "")，真實 io 合併時會因缺綁定而拒絕。"""
        fn = getattr(self.io, "pr_binding", None)
        if not fn:
            return None, ""
        b, pr = fn(self.ctx["pr"]), self.ctx["pr"]
        bad = []
        if b.get("base") != self.base:
            bad.append(f"PR #{pr} 的 base 是 {b.get('base') or '未知'}，應為 {self.base}")
        if b.get("head_ref") != self.branch:
            bad.append(f"PR #{pr} 的 head 分支是 {b.get('head_ref') or '未知'}，應為 {self.branch}")
        return {k: b[k] for k in lead_io.BINDING_KEYS}, "\n".join(f"{i}. {x}" for i, x in enumerate(bad, 1))

    # ---- 每輪重啟（#247）----
    def _issue_comments(self):
        fn = getattr(self.io, "issue_comments", None)
        try:
            return list(fn(self.n)) if fn else []
        except Exception:  # noqa: BLE001 - 取不到留言時以狀態檔為準
            return []

    def start_round(self, rnd):
        """每輪派工前的重啟檢查，回傳 (實際輪次, 本輪 steps)：先確認 issue 上同一個 PR 的輪次標記沒有倒退或重複，再關舊的、驗證無殘留，
        最後在 issue 留該輪交接留言。任何一步不通過都丟 RestartFailed，不派工。本輪已重啟過（重跑）就不再動任何 agent，也不重貼留言。
        輪次以 GitHub 為準（#210）：狀態檔遺失時，同一個 PR 的標記已到第 N 輪，就不低於第 N 輪（換 PR 重做時舊 PR 的標記不算）。"""
        pr = self.ctx["pr"]
        comments = self._issue_comments()
        markers = round_restart.parse_markers(comments)
        floor = round_restart.latest_round(markers, pr)
        if floor > rnd:
            rnd = self.ctx["round"] = floor
        steps = [s for s in self.steps(rnd) if s["axis"]]
        names = {s["axis"]: s["name"] for s in steps}
        problems = round_restart.marker_problems(markers + [(rnd, {a: round_restart.identity(a, rnd) for a in names}, pr)], pr)
        if problems:
            raise RestartFailed("；".join(problems))
        target = {"pr": pr, "head": self.ctx["head"], "patch_id": self.ctx.get("patch_id")} if self.ctx.get("head") else None
        if target and self.ctx.get("decision"):   # 決定與附給 reviewer 的內容一併記入本輪（#358）；重跑接續本輪時用記下的那份，任務不變
            target.update(decision=self.ctx["decision"], review_context=self.ctx.get("review_context") or "")
        info = round_restart.start_round(self.n, f"i{self.n}", self.box, rnd, names, self.herdr_run, self.clock,
                                         workspace=self.workspace, target=target)
        state = round_restart.read_state(self.box, self.n)
        problems = round_restart.sequence_problems(state)
        if problems:
            raise RestartFailed("；".join(problems))
        frozen = round_restart.round_record(state, rnd).get("review_context")
        if isinstance(frozen, str):
            self.ctx["review_context"] = frozen
        if info["resumed"] or floor >= rnd:
            return rnd, steps
        try:
            self.io.comment(self.n, round_restart.round_comment(self.n, rnd, names, info["retired"], pr, head=self.ctx.get("head") or ""))
        except Exception as e:  # noqa: BLE001 - 留言失敗不擋審查；識別已記在狀態檔
            print(f"警告：第 {rnd} 輪的識別留言失敗：{type(e).__name__}", file=sys.stderr)
        return rnd, steps

    # ---- 續跑（#210）：從 GitHub 的既有狀態判定階段，不依賴本機記憶 ----
    def _state_path(self):
        return os.path.join(self.box, f"lead-{self.n}.state.json")

    def fix_rounds(self, issue=None):
        """先前已啟動過的退回修正輪數（存在 <box>/lead-<n>.state.json）；讀不到或壞掉視為 0。"""
        try:
            with open(self._state_path(), encoding="utf-8") as f:
                return max(0, int(json.load(f).get("fix_rounds", 0)))
        except (OSError, ValueError, AttributeError, TypeError):
            return 0

    def _save_rounds(self, n):
        round_restart.update_state(self.box, self.n, fix_rounds=n)   # 合併寫入：不抹掉每輪的 agent 識別記錄（#247）

    def _load_ignores(self):
        """讀 issue 留言；先前以 --ignore-pr 放棄的舊 PR 記錄在留言，重跑不必再帶參數（#216）。回傳留言內文清單。"""
        comments = self.io.issue_comments(self.n)
        self.io.ignore_prs = set(getattr(self.io, "ignore_prs", ())) | self.ignore_prs | lead_io.ignored_prs(comments)
        return comments

    @staticmethod
    def _blocks(comments):
        return [b for b in (handoff.parse(c) for c in comments) if b and not handoff.validate(b)]

    def already_reported(self, issue):
        """最終交接留言（phase=report、status=ok）是否已存在；存在就不重貼（#210、#243）。"""
        return any(handoff.is_final(b) for b in self._blocks(self.io.issue_comments(issue)))

    def abandon_state(self, issue):
        """放棄 issue（--abandon，#243）前的判定：只允許「PR 已關閉未合併」或「尚無 PR」，回傳 (PR 編號或 None, head sha)；
        PR 開著或已合併、或無法判定（同時有多個未關閉的 PR）就丟 GhError 說明原因，什麼都不動。"""
        self._load_ignores()
        try:
            pr = self.io.pr_state(issue)
        except lead_io.MergeError as e:
            raise lead_io.GhError(f"無法判定要放棄的對象：{e}")
        if not pr:
            return None, ""
        n, state = pr["number"], pr.get("state")
        if state == "CLOSED":
            return n, (pr.get("headRefOid") or "")[:12]
        if state == "MERGED":
            raise lead_io.GhError(f"PR #{n} 已合併，不能放棄；已合併的 issue 走一般收尾（重跑 lead_run 不帶 --abandon）")
        raise lead_io.GhError(f"PR #{n} 還開著（{state}），不能放棄；請先由 admin 關閉該 PR，或讓它走合併")

    def resume_state(self, issue):
        """依 PR 與交接留言判定從哪裡接：start／verify／wrapup／blocked。
        builder 已完成 = 有 builder 角色、狀態 ok 的 build 或 fix 交接，且對應 PR 仍開著；此時不得再啟動 builder。
        PR 已合併 = 只補收尾；PR 已關閉但未合併 = 無法續跑，上報。"""
        self.resume_decision()   # 上報後使用者已決定（#296）：先移除上報標籤，再依決定接續
        comments = self._load_ignores()
        pr = self.io.pr_state(issue)
        if not pr:
            return {"stage": "start"}
        blocks = self._blocks(comments)
        n = pr["number"]
        reported = any(handoff.is_final(b) for b in blocks)
        if pr.get("state") == "CLOSED":   # PR 已關閉未合併（#243）：不再 blocked，由 lead 整組關閉；要重做需先 --ignore-pr
            self.ctx.update(pr=n)
            self.closed_unmerged = True
            return {"stage": "closed", "pr": n, "head_sha": (pr.get("headRefOid") or "")[:12], "reported": reported}
        built = any(b["role"] == "builder" and b["phase"] in ("build", "fix") and b["status"] == "ok" for b in blocks)
        # builder 的交接可能留在 PR 上（#355）：狀態檔已有同一個 PR 的審查輪次，表示 builder 早已交付
        rounds = round_restart.read_state(self.box, self.n).get("rounds")
        built = built or any(isinstance(rec, dict) and rec.get("pr") == n
                             for rec in (rounds.values() if isinstance(rounds, dict) else ()))
        if pr.get("state") == "MERGED":
            self.ctx.update(pr=n, built=True)
            return {"stage": "wrapup", "pr": n, "head_sha": (pr.get("headRefOid") or "")[:12], "reported": reported}
        if not built:
            return {"stage": "start"}
        self.ctx.update(pr=n, built=True, round=self.fix_rounds())
        return {"stage": "verify"}

    def fix(self, issue, feedback):
        """退回修正。失敗次數（fix_rounds）每一輪審查結果只計一次（#355）：同一輪的結果再退回（沒有新 commit 的重跑）不累加；
        閘門或證據不齊的退回沒有輪次，照舊每次計一次；只因交接區塊不合格的退回，同一個 head 上同一則留言只計一次（#364）。"""
        vr = self.ctx.pop("verdict_round", None)
        gk = self.ctx.pop("gate_key", None)
        state = round_restart.read_state(self.box, self.n)
        rec = round_restart.round_record(state, vr) if vr else {}
        if gk:   # 同一個 head 上同一則不合格交接留言只計一次（#364）：計過的鍵記在狀態檔，重跑不再累加
            counted = state.get("handoff_failures") if isinstance(state.get("handoff_failures"), list) else []
            if gk not in counted:
                round_restart.update_state(self.box, self.n, handoff_failures=counted + [gk])
                self._save_rounds(self.fix_rounds() + 1)
        elif not isinstance(rec.get("fix"), dict):
            self._save_rounds(self.fix_rounds() + 1)
        redo = self.ctx.pop("gate_redo", None)
        if redo:   # 只因交接區塊不合格：退回寫出該留言的角色補一則合格留言，不重做審查、不記輪次（#364）
            try:
                for t in redo:
                    if t["axis"] is None:
                        self._builder(feedback)
                    else:
                        self._redo_handoff(t)
            except DriveFailed as e:
                self._hold(f"驅動補交接留言的 agent 失敗：{e}", "coordinator_decision")
            return
        if vr:
            round_restart.mark_fix(self.box, self.n, vr, feedback, done=False)
        try:
            self._fix_builder(vr, feedback)
        except DriveFailed as e:
            self._hold(f"驅動 builder 失敗：{e}", "coordinator_decision")

    def begin_close(self, outcome, pr):
        """整組關閉開始（#243）：outcome 為 closed／abandoned 時之後的清理都帶 --closed-unmerged（PR 可能是 0＝尚無 PR）。"""
        self.closed_unmerged = outcome in ("closed", "abandoned")
        if pr:
            self.ctx["pr"] = pr

    def _agents_result(self):
        return os.path.join(self.box, f"cleanup-{self.n}.agents.json")

    def _run_cleanup(self, phase, comment_out=None):
        if not self.ctx["pr"] and not self.closed_unmerged:
            raise lead_io.GhError("沒有 PR 編號，無法清理")
        os.makedirs(self.box, exist_ok=True)
        argv = lead_io.cleanup_argv(self.n, self.ctx["pr"] or 0, self.repo, self.acct["lead"], self.ws, self.branch,
                                    self.prune, HERE, box=self.box, comment_out=comment_out,
                                    closed_unmerged=self.closed_unmerged, phase=phase,
                                    agents_result=self._agents_result() if phase != "all" else None)
        if self.config:   # 清理時一併移除該 worktree 的信任記錄（#168、#174）
            argv += ["--trust-script", TRUST_PY]
        return self.sh(argv, timeout=600)

    def close_agents(self, issue):
        """整組關閉的第一步（#233、#243）：關閉本 issue 非 lead 的 agent 與 pane，並驗證 agent list 無殘留。
        有殘留或失敗重試一次；安全條件拒絕（例如有未提交內容）不重試。仍失敗就丟 GhError（含殘留名稱），由 lead 記錄並上報。"""
        detail = ""
        for _ in range(2):
            rc, msg = self._run_cleanup("agents")
            if rc == 0:
                self.agents_closed = True
                return
            try:
                info = json.loads(msg)
            except ValueError:
                info = {}
            if info.get("allowed") is False:
                raise lead_io.GhError(f"整組關閉被安全條件拒絕，沒有關閉任何 agent：{info.get('reason', '')}"[:300])
            residual = info.get("residual")
            detail = "、".join(residual) if residual else msg[:200]
        raise lead_io.GhError(f"關閉後仍有 agent 殘留或關閉失敗（已重試一次）：{detail}")

    def cleanup(self, issue):
        tmp = herdr_drive.tmp_dir(self.box)   # 工作區內（<ws>/.box/tmp），不用系統暫存區；殘留由 cleanup.py 清除（#390）
        os.makedirs(tmp, exist_ok=True)
        fd, out = tempfile.mkstemp(dir=tmp, prefix=f"i{issue}-cleanup-", suffix=".md")
        os.close(fd)
        try:
            # 已先關閉 agent（close_agents）就只做其餘項目，並把先前關閉的結果併入同一則清理留言；否則維持一次做完
            rc, msg = self._run_cleanup("rest" if self.agents_closed else "all", comment_out=out)
            text = open(out, encoding="utf-8").read() if os.path.getsize(out) else ""
            if text:
                self.io.comment(issue, text)
            if rc != 0:
                raise lead_io.GhError(f"清理有失敗項目（結束碼 {rc}）：{msg[:200]}")
            if os.path.exists(self._agents_result()):
                os.remove(self._agents_result())
        finally:
            if os.path.exists(out):
                os.remove(out)

    def bind(self, io):
        io.branch, io.ignore_prs = self.branch, set(self.ignore_prs)   # 只認同分支名的 PR（#216）
        io._verifier, io._fixer, io._cleaner = self.verify, self.fix, self.cleanup
        io.resume_state, io.fix_rounds = self.resume_state, self.fix_rounds   # 續跑掛鉤（#210）
        io.begin_close, io.close_agents = self.begin_close, self.close_agents   # 整組關閉掛鉤（#243）
        io.audit_section = lambda issue: approvals.audit_section(self.audit_file)   # 核准紀錄附在最終交接（#205）
        io.decision_authors = sorted(self.trusted_authors())   # 上報去重只算最新決定之後的上報（#296）
        io.merge_guard = self.merge_guard
        return io


def plan(runner, lead_acct):
    return {"dry_run": True, "issue": runner.n, "branch": runner.branch, "worktree": runner.wt_path, "base": runner.base,
            "lead": lead_acct, "red_by_test_writer": runner.chain_on(), "two_stage_review": runner.two_stage(), "ignore_prs": sorted(runner.ignore_prs), "steps": [{k: s[k] for k in ("name", "kind", "gh_user")} for s in runner.steps()]}


DEFAULT_SKIP_REASON = "既有 issue 的內文早於新格式，明確略過 issue 格式檢查"


def apply_skip_issue_lint(io, issue, reason):
    """--skip-issue-lint：在 issue 留言記錄原因（同一原因不重複）；gh 失敗回傳錯誤訊息，成功回 None。"""
    try:
        io.record_skip_issue_lint(issue, reason)
    except lead_io.GhError as e:
        return str(e)
    return None


def apply_lint_exempt(io, issue, since):
    """既有 issue 豁免（#242）：只在編號小於門檻時於 issue 留言記錄（同一門檻不重複）；gh 失敗回傳錯誤訊息，成功或不需記錄回 None。"""
    if not body_lint.is_exempt(issue, since):
        return None
    try:
        io.record_lint_exempt(issue, since)
    except lead_io.GhError as e:
        return str(e)
    return None


def apply_same_vendor_warning(io, issue, resolved):
    if resolved.get("same_vendor_override") is None or not resolved.get("vendor_warnings"):
        return None
    try:
        io.record_same_vendor(issue, resolved["same_vendor_override"], resolved["vendor_warnings"])
    except lead_io.GhError as e:
        return str(e)
    return None


def apply_decision(io, issue, text, by="coordinator"):
    """--decision（#296）：記錄 coordinator 轉述的決定；標題與標記寫實際決定者（#377）：預設 coordinator，
    只有明確 --decided-by owner 才記成 owner 決定。lead 帳號已留過同一個標記（含 coordinator.py decide 記下的）就不重貼。
    失敗或內容被拒回傳錯誤訊息，成功回 None。"""
    try:
        text = (text or "").strip()
        if not text:
            raise ValueError("--decision 需要決定內容")
        if by not in decisions.DECIDERS:
            raise ValueError(f"--decided-by 只能是 {'、'.join(decisions.DECIDERS)}：{by!r}")
        errs = report._scan(text)
        if errs:
            raise ValueError("決定內容未通過檢查：" + "；".join(sorted(set(errs))))
        mark = decisions.marker(decisions.decision_id(by, text))
        if any(r.get("author") == io.gh_user and mark in str(r.get("body") or "") for r in io.issue_comment_records(issue)):
            return None
        io.comment(issue, decisions.forwarded_comment(by, text, time.strftime("%Y-%m-%d")))
    except (lead_io.GhError, ValueError) as e:
        return str(e)
    return None


def apply_ignores(io, issue, prs):
    """--ignore-pr：逐一記錄放棄的舊 PR；被拒絕（不是已關閉未合併）回傳錯誤訊息，成功回 None（#216）。"""
    for n in prs:
        try:
            io.record_ignore_pr(issue, n)
        except lead_io.GhError as e:
            return str(e)
    return None


def run_abandon(runner, io, a, box):
    """--abandon（#243）：先確認只放棄「PR 已關閉未合併」或「尚無 PR」，再在 issue 記錄，最後與自動路徑共用 lead.close_team。"""
    reason = (a.abandon or "").strip()
    if not reason:
        print(json.dumps({"error": "--abandon 需要原因（會記錄在 issue）"}, ensure_ascii=False))
        return 1
    try:
        pr, sha = runner.abandon_state(a.issue)
        reported = runner.already_reported(a.issue)
        io.record_abandon(a.issue, reason, pr)
    except lead_io.GhError as e:
        print(json.dumps({"error": f"--abandon 被拒絕：{e}"}, ensure_ascii=False))
        return 1
    res = lead.abandon_issue(a.issue, io, reason, pr, sha, reported)
    emit_result(res)
    return exit_code(res["status"])


def resolve_base(explicit, cfg, run=None):
    """PR 的目標分支（#176）：--base 明確指定優先；否則取 repo 預設分支（#165 的 resolve_default_branch：
    設定檔 [workspace] default_branch 優先，其次以 admin 帳號查 gh）。查不到回 None，由呼叫端報錯，不猜。"""
    if explicit:
        return explicit
    return preflight.resolve_default_branch(cfg, run or preflight.run)


def src_trust_block(resolved, ws, home):
    """lead 在 <ws>/src 工作（#180）：src 沒有被 init 信任時，agent 會卡在信任提示。回傳要印出的 blocked 結果，已信任或無法判定回 None。
    只有 owner 的 init 能信任 src（lead 只管 worktree），所以這裡只回報補法，不寫任何設定檔。"""
    kind = (resolved.get("roles") or {}).get("supervise") or "claude"
    if kind not in trust.KINDS:
        return None
    src = os.path.join(ws, "src")
    if trust.state(kind, home, src, strict=True) != "untrusted":
        return None
    return {"status": "blocked", "reason": "trust_folder",
            "detail": f"{kind} 尚未信任 {src}（lead 的工作目錄）",
            "hint": f"請 owner 執行：python3 {TRUST_PY} --role init --ws {ws} --path {src} --kinds {kind}"
                    "（先看 dry-run，確認後加 --apply；寫前備份）"}


def sandbox_blocked(sbx, a, repo, cfg):
    """沙箱預檢失敗（#280）：印出原因與修正方式，blocked 回報行只在輸出的 report 欄位（連結指向 issue 本身，這裡不碰 GitHub；不寫檔，#371），
    回傳固定結束碼 7；不啟動任何 agent，也不降級為無沙箱。"""
    host = (cfg.get("forge") or {}).get("host") or "github.com"
    line = f"blocked #{a.issue} https://{host}/{repo}/issues/{a.issue}"
    print(json.dumps(dict(sandbox.blocked_payload(sbx, a.issue), report=line), ensure_ascii=False))
    return sandbox.SANDBOX_BLOCKED_EXIT


def main(argv=None, run=None, home=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", required=True)
    ap.add_argument("--issue", type=int, required=True)
    ap.add_argument("--slug", required=True)
    ap.add_argument("--ws", required=True, help="<name>_ws 目錄")
    ap.add_argument("--cwd", required=True, help="agent 的工作目錄（reviewer、tester 使用）")
    ap.add_argument("--branch-type", default="feat", choices=BRANCH_TYPES)
    ap.add_argument("--base", default=None, help="PR 的目標分支；沒給就取 repo 預設分支（設定檔 [workspace] default_branch 優先，其次查 gh）")
    ap.add_argument("--box", help="任務檔與結果檔目錄（預設 <ws>/.box；絕不放在 src 或 worktree 內，#211、#214）")
    ap.add_argument("--driver", default=os.path.join(HERE, "herdr_drive.py"))
    ap.add_argument("--prune", default=os.path.join(HERE, "..", "..", "worktree-tools", "scripts", "worktree-prune.sh"))
    ap.add_argument("--add", default=os.path.join(HERE, "..", "..", "worktree-tools", "scripts", "worktree-add.sh"))
    ap.add_argument("--workspace", default=os.environ.get("HERDR_WORKSPACE_ID", "w1"))
    ap.add_argument("--coordinator", dest="ignored_coordinator_name", metavar="NAME",
                    help="已不使用：coordinator 的 session 名稱改由設定檔 [coordinator] name 提供（#380）；保留旗標只為相容舊指令（給了只警告）")
    ap.add_argument("--report-file", dest="ignored_report_file", metavar="PATH",
                    help="已不使用（#371）：不再寫回報檔（狀態以 forge 為準）；保留旗標只為相容舊指令（給了只警告）")
    ap.add_argument("--ignore-pr", type=int, action="append", default=[], metavar="N",
                    help="明確放棄已關閉未合併的舊 PR（可重複）；會在 issue 留言記錄，之後續跑偵測與合併都不再看它（#216）")
    ap.add_argument("--abandon", metavar="REASON", default=None,
                    help="放棄這個 issue（#243）：只允許 PR 已關閉未合併或尚無 PR；在 issue 記錄原因（同一原因不重複），"
                         "再走與「PR 關閉後」相同的整組關閉（agent 與 pane、worktree、信任記錄、位置表），完成回報 done；PR 開著或已合併時拒絕")
    ap.add_argument("--decision", metavar="TEXT", default=None,
                    help="上報後使用者的決定（由 coordinator 轉述，#296）：記錄成 issue 決策留言（同一決定不重複），"
                         "重跑時由程式移除上報標籤，並把決定納入 builder 任務而重新派工；沒有新決定的重跑維持上報")
    ap.add_argument("--decided-by", choices=tuple(decisions.DECIDERS), default="coordinator",
                    help="--decision 的實際決定者（#377）：預設 coordinator；只有使用者親自決定時才給 owner")
    ap.add_argument("--no-behavior", action="store_true", help="只改文件、沒有行為變更：略過 Test seams 檢查")
    ap.add_argument("--skip-issue-lint", nargs="?", const="", default=None, metavar="REASON",
                    help="明確略過 issue 格式檢查（body_lint issue）；REASON 會留言記錄在 issue（同一原因不重複），沒給用預設原因。Test seams 檢查不受影響（既有 issue 的豁免才同時免 Test seams，由 init 設定的 issue_lint_since 決定）")
    ap.add_argument("--max-failures", type=int, default=lead.MAX_FAILURES)
    ap.add_argument("--dry-run", action="store_true", help="只印出計畫，不啟動任何 agent、不碰 GitHub")
    a = ap.parse_args(argv)
    if a.ignored_coordinator_name is not None:   # 舊指令相容（#371）：不再通知，只警告
        print("警告：--coordinator 已不使用：coordinator 的 session 名稱改由設定檔 [coordinator] name 提供（#380），"
              "這個旗標的值不生效", file=sys.stderr)
    if a.ignored_report_file is not None:   # 舊指令相容（#371）：不再寫回報檔，只警告
        print("警告：--report-file 已不使用（#371）：不再寫回報檔，狀態以 forge 為準", file=sys.stderr)

    if not _SLUG.match(a.slug):
        print(json.dumps({"error": f"slug 只能是小寫英數與 -：{a.slug!r}"}, ensure_ascii=False))
        return 1
    try:
        with open(a.config, "rb") as f:
            cfg = tomllib.load(f)
        resolved = roles.resolve_all(cfg, a.ws)
    except (OSError, ValueError, tomllib.TOMLDecodeError) as e:
        print(json.dumps({"error": f"設定檔有誤：{e}"}, ensure_ascii=False))
        return 1
    if resolved["separation_violations"]:
        v = "、".join(f"{x[0]}≠{x[1]}（共用 {x[2]}）" for x in resolved["separation_violations"])
        print(json.dumps({"error": f"相對角色共用同一個帳號：{v}"}, ensure_ascii=False))
        return 1
    waived = resolved["same_vendor_override"] is not None
    if resolved["chain_vendor_violations"] and not waived:
        v = "、".join(f"{x[0]}≠{x[1]}（都是 {x[2]}）" for x in resolved["chain_vendor_violations"])
        print(json.dumps({"error": f"鏈路角色與 builder 同廠牌（#414）：{v}；最後把關須與 coding 不同廠牌，test_writers 至少一位"
                                   "與 coding 不同廠牌，請在設定檔 [roles] 修正"}, ensure_ascii=False))
        return 1
    if not resolved["accounts"].get("test_writer"):
        print(json.dumps({"error": "設定檔缺 [forge.accounts] test_writer（#428）：紅燈一律由寫測試的 tester 以這個帳號提交，"
                                   "不再退回 builder 自寫紅燈的舊流程；請設定與 builder 不同的帳號"}, ensure_ascii=False))
        return 1
    if not resolved["accounts"].get("final_reviewer"):
        print(json.dumps({"error": "設定檔缺 [forge.accounts] final_reviewer（#432）：審查一律分兩段，最後把關以這個帳號執行，"
                                   "不再退回單段審查；請設定與 builder、lead 都不同的帳號"}, ensure_ascii=False))
        return 1
    try:
        legacy = body_lint.legacy_config_problem(cfg)
        if legacy:
            raise ValueError(legacy)
        lint_since = body_lint.issue_lint_since(a.ws)
        sandbox.load_config(cfg)      # [sandbox] 有誤（未知鍵、型別、enabled 缺 base_image）就是設定錯誤（#280）
    except ValueError as e:
        print(json.dumps({"error": f"設定有誤：{e}"}, ensure_ascii=False))
        return 1
    lint_warning = body_lint.MISSING_WARNING if lint_since is None else None
    for w in resolved["vendor_warnings"]:
        print("警告：" + w, file=sys.stderr)
    skip_reason = None if a.skip_issue_lint is None else (a.skip_issue_lint or DEFAULT_SKIP_REASON)
    acct = resolved["accounts"]
    missing = [r for r in ("lead", "builder", "reviewer") if not acct.get(r)]
    repo = (cfg.get("forge") or {}).get("repo")
    if missing or not repo:
        print(json.dumps({"error": f"設定缺少：{', '.join(missing + ([] if repo else ['forge.repo']))}"}, ensure_ascii=False))
        return 1

    try:    # use 預檢（#251）：與 coordinator dispatch 共用同一個 gate；--dry-run 也不例外，沒有略過旗標
        rc, pre = use_check.gate(a.ws, cfg, logged_in=None if a.dry_run else use_check.gh_logged_in, config=a.config)
    except ValueError as e:
        print(json.dumps({"error": f"設定檔有誤：{e}"}, ensure_ascii=False))
        return 1
    if rc:
        print(json.dumps(use_check.blocked_payload(pre), ensure_ascii=False))
        return rc

    if a.abandon is None:      # 沙箱預檢（#280）：失敗一律停止並回報 blocked，不降級為無沙箱；放棄不啟動任何 agent，不需要
        rc, sbx = sandbox.gate(cfg, a.ws)
        if rc:
            return sandbox_blocked(sbx, a, repo, cfg)

    if not a.dry_run and a.abandon is None:   # 放棄不啟動任何 agent，不需要 src 的信任檢查
        blocked = src_trust_block(resolved, a.ws, home or os.path.expanduser("~"))
        if blocked:
            print(json.dumps(blocked, ensure_ascii=False))
            return exit_code("blocked")

    base = resolve_base(a.base, cfg, run)
    if not base:
        print(json.dumps({"error": "查不到 repo 的預設分支：請在設定檔 [workspace] default_branch 填入，或以 --base 指定"}, ensure_ascii=False))
        return 1

    box = a.box or herdr_drive.default_box(a.ws)
    io = lead_io.LeadIO(repo, acct["lead"], box=box)
    runner = Runner(io, _default_drive, _default_sh, lambda pr: fetch_snapshot(io, repo, pr), resolved, a.issue, a.slug, repo,
                    a.ws, a.cwd, box, a.driver, a.workspace, base=base, prune=a.prune, add=a.add,
                    no_behavior=a.no_behavior, branch_type=a.branch_type, config=a.config,
                    ignore_prs=a.ignore_pr, issue_lint_since=lint_since, skip_issue_lint=skip_reason is not None,
                    policy_file=policy.config_file(cfg))
    if a.dry_run:
        out = plan(runner, acct["lead"])
        exempt = body_lint.is_exempt(a.issue, lint_since)
        out["issue_lint"] = {"since": lint_since, "applies": not exempt, "exempt": exempt, "skipped": skip_reason is not None,
                             "warning": lint_warning}
        if resolved["vendor_warnings"]:
            out["same_vendor"] = {"reason": resolved["same_vendor_override"], "warnings": resolved["vendor_warnings"]}
        if a.abandon is not None:
            out["abandon"] = a.abandon
        if a.decision is not None:
            out["decision"] = a.decision
            out["decided_by"] = a.decided_by
        print(json.dumps(out, ensure_ascii=False))
        return 0
    runner.bind(io)
    err = apply_ignores(io, a.issue, a.ignore_pr)
    if err:
        print(json.dumps({"error": f"--ignore-pr 被拒絕：{err}"}, ensure_ascii=False))
        return 1
    if lint_warning:
        print("警告：" + lint_warning, file=sys.stderr)
    err = apply_same_vendor_warning(io, a.issue, resolved)
    if err:
        print(json.dumps({"error": f"同廠牌警告留言失敗：{err}"}, ensure_ascii=False))
        return 1
    err = apply_lint_exempt(io, a.issue, lint_since)
    if err:
        print(json.dumps({"error": f"既有 issue 豁免記錄留言失敗：{err}"}, ensure_ascii=False))
        return 1
    if skip_reason is not None:
        err = apply_skip_issue_lint(io, a.issue, skip_reason)
        if err:
            print(json.dumps({"error": f"--skip-issue-lint 留言失敗：{err}"}, ensure_ascii=False))
            return 1
    if a.decision is not None:
        err = apply_decision(io, a.issue, a.decision, by=a.decided_by)
        if err:
            print(json.dumps({"error": f"--decision 記錄失敗：{err}"}, ensure_ascii=False))
            return 1
    if a.abandon is not None:
        return run_abandon(runner, io, a, box)
    try:
        res = lead.run_issue_safe(a.issue, io, a.max_failures, passthrough=(Waiting,))
    except Waiting as w:
        out = {"status": "waiting", "reason": w.reason, "detail": w.detail}
        if w.approve_cmd:
            out["approve_cmd"] = w.approve_cmd
        if w.approve_cmds:
            out["approve_cmds"] = w.approve_cmds
        print(json.dumps(out, ensure_ascii=False))
        return 4
    emit_result(res)
    return exit_code(res["status"])


if __name__ == "__main__":
    sys.exit(main())
