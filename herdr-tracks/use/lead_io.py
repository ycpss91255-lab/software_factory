"""issue lead 的真實 io（#151）：把 lead.run_issue 需要的動作接到真實的 gh 與 herdr。

原則：
- gh 一律以指定角色帳號執行：`gh auth token --user <帳號>` 取 token，只放進子行程的環境變數 GH_TOKEN；
  不用 `gh auth switch`（會影響其他 agent）、token 不進 argv、不寫檔、不出現在例外訊息。
- 所有外部呼叫經注入的 run(cmd, env)->(rc, out) 與 herdr(*args)，測試用假的；不連 GitHub 與 herdr。
- 合併只用 `--merge`（走 merge queue），輪詢到 MERGED；逾時、被移出 queue 都明確丟 MergeError，由 lead 上報。
- 合併綁定驗收對象（#313）：repo、PR 編號、base、完整 head SHA 全部比對並帶 `--match-head-commit`；不符丟 StaleVerificationError，lead 回到驗收。
- verify／fix 由 workflow 驅動 builder、tester、reviewer 完成，這裡只接注入的 callable，不自己判斷內容。
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # python -I 不含腳本目錄
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shared"))  # 共用程式（#287）
import decisions  # noqa: E402
import handoff  # noqa: E402
import report  # noqa: E402

LEAD_DECIDES = ("approve", "reject", "return", "merge")   # 與 lead.LEAD_DECIDES 相同（#124）
LABEL_COLOR = "d93f0b"
IGNORE_MARKER = "<!-- herdr-tracks:ignore-pr:{n} -->"   # lead 明確放棄的舊 PR（#216）；續跑時讀回
_IGNORE_RE = re.compile(r"<!-- herdr-tracks:ignore-pr:(\d+) -->")


class GhError(RuntimeError):
    pass


class AccountError(GhError):
    pass


class MergeError(GhError):
    pass


class ClosedUnmergedError(MergeError):
    """合併時發現 PR 已關閉未合併（例如被移出 merge queue，#243）：不是無法恢復的阻礙，lead 改走整組關閉。"""

    def __init__(self, pr, message):
        super().__init__(message)
        self.pr = pr


class StaleVerificationError(MergeError):
    """合併前發現 PR 與驗收時記下的對象（repo、PR 編號、base、完整 head SHA）不符（#313）：不合併，lead 回到驗收。"""


BINDING_KEYS = ("repo", "pr", "base", "head_sha")
_FULL_SHA = re.compile(r"[0-9a-f]{40}")


def _default_run(cmd, env=None, stdin=None):
    p = subprocess.run(cmd, input=stdin, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       env={**os.environ, **(env or {})})
    # 成功時只回 stdout：gh 會在 stderr 印 hint（gh event listen…），混進去會讓 json.loads 失敗（#204）。
    # 失敗時才合併 stderr，供錯誤訊息使用。
    if p.returncode == 0:
        return 0, p.stdout.strip()
    return p.returncode, (p.stdout + p.stderr).strip()


def skip_lint_marker(reason):
    """--skip-issue-lint 留言的機器標記；以原因的雜湊去重（同一原因不重複留言）。"""
    return f"<!-- herdr-tracks:skip-issue-lint:{hashlib.sha256(reason.encode('utf-8')).hexdigest()[:10]} -->"


def abandon_marker(reason):
    """--abandon 記錄留言的機器標記（#243）；以原因的雜湊去重（同一原因不重複留言）。"""
    return f"<!-- herdr-tracks:abandon:{hashlib.sha256(reason.encode('utf-8')).hexdigest()[:12]} -->"


def lint_exempt_marker(since):
    """既有 issue 豁免留言的機器標記；以門檻去重（同一門檻不重複留言，#242）。"""
    return f"<!-- herdr-tracks:lint-exempt:{int(since)} -->"


def same_vendor_marker(reason):
    return f"<!-- herdr-tracks:same-vendor:{hashlib.sha256(reason.encode('utf-8')).hexdigest()[:12]} -->"


def ignored_prs(comments):
    """issue 留言中記錄過的「已放棄的舊 PR」編號集合（#216）。"""
    return {int(m.group(1)) for c in comments for m in _IGNORE_RE.finditer(str(c))}


def _parse_json(text, what):
    """解析 gh 的 JSON 輸出；容忍前後混入的非 JSON 文字（防禦），仍失敗就丟清楚的 GhError。"""
    text = (text or "").strip()
    try:
        return json.loads(text)
    except ValueError:
        pass
    dec = json.JSONDecoder()
    for m in re.finditer(r"[\[{]", text):
        try:
            return dec.raw_decode(text[m.start():])[0]
        except ValueError:
            continue
    raise GhError(f"{what} 的輸出不是有效的 JSON：{text[:120]!r}")


def _is_escalation(body, task_hash):
    """留言是否為同一個 task_hash 的上報交接（status=blocked，#218）。"""
    b = handoff.parse(body)
    return bool(b and not handoff.validate(b) and b["status"] == "blocked" and b["task_hash"] == task_hash)


class LeadIO:
    def __init__(self, repo, gh_user, run=None, sleep=None, clock=None, merge_timeout=900, poll_s=10,
                 verifier=None, fixer=None, cleaner=None, box=None):
        self.repo, self.gh_user = repo, gh_user
        self._run = run or _default_run
        self._sleep = sleep or time.sleep
        self._clock = clock or time.monotonic
        self.merge_timeout, self.poll_s = merge_timeout, poll_s
        self._verifier, self._fixer, self._cleaner = verifier, fixer, cleaner
        self.box = box   # 只留給呼叫端參考；lead 不回傳 coordinator（#371），完成與上報只寫到 forge
        self._env = None
        # 同一次工作（#216）：設了 branch 就只認 head 分支名等於它的 PR；ignore_prs 是已明確放棄的舊 PR 編號。
        # 沒設 branch 時維持舊行為（只看 Closes #n）。
        self.branch, self.ignore_prs = None, set()

    # ---- 帳號 ----
    def _auth_env(self):
        if self._env is None:
            rc, tok = self._run(["gh", "auth", "token", "--user", self.gh_user], None)
            if rc != 0 or not tok.strip():
                raise AccountError(f"取不到帳號 {self.gh_user} 的 token；請先以該帳號 gh auth login")
            env = {"GH_TOKEN": tok.strip()}
            rc, login = self._run(["gh", "api", "user", "--jq", ".login"], {"GH_TOKEN": env["GH_TOKEN"]})
            if rc != 0 or login.strip() != self.gh_user:
                raise AccountError(f"token 對應的登入帳號與設定的 {self.gh_user} 不符，拒絕執行")
            self._env = env
        return self._env

    def _gh(self, *args, check=True, stdin=None):
        kw = {"stdin": stdin} if stdin is not None else {}   # 只有送內文時才多傳 stdin（#390）
        rc, out = self._run(["gh", *args], {"GH_TOKEN": self._auth_env()["GH_TOKEN"]}, **kw)
        if check and rc != 0:
            raise GhError(f"gh {' '.join(args[:2])} 失敗：{self._scrub(out)[:300]}")
        return rc, out

    def git_identity(self, login):
        """帳號的 (名稱, noreply 信箱)：<id>+<login>@users.noreply.github.com（#222）；查詢以該 io 的帳號執行。"""
        uid = self._gh("api", f"users/{login}", "--jq", ".id")[1].strip()
        if not uid.isdigit():
            raise GhError("取不到帳號 id")
        return login, f"{uid}+{login}@users.noreply.github.com"

    def gh(self, *args):
        """唯讀查詢用的公開入口：以指定角色帳號執行 gh，回傳輸出文字；失敗丟 GhError（#164）。"""
        return self._gh(*args)[1]

    def _scrub(self, text):
        tok = (self._env or {}).get("GH_TOKEN")
        return text.replace(tok, "<REDACTED>") if tok else text

    # ---- issue 資訊 ----
    def issue_url(self, issue):
        return f"https://github.com/{self.repo}/issues/{issue}"

    def issue_body(self, issue):
        return self._gh("issue", "view", str(issue), "-R", self.repo, "--json", "body", "--jq", ".body")[1]

    # ---- 留言與 label ----
    def comment(self, issue, body):
        return self._comment("issue", issue, body)

    def pr_comment(self, pr, body):
        """PR 留言（#377：coordinator.py decide --pr）。"""
        return self._comment("pr", pr, body)

    def _comment(self, kind, n, body):
        # 內文經 stdin（--body-file -）傳給 gh，不落地成暫存檔（#390：不用系統暫存區），也不放進參數列
        _, out = self._gh(kind, "comment", str(n), "-R", self.repo, "--body-file", "-", stdin=body)
        return out.strip().splitlines()[-1] if out.strip() else ""

    def add_label(self, issue, label):
        """加標籤。狀態標籤（report.STATUS_LABELS）同一 issue 只留一個（#237）：套用上報標籤時，同一個 edit 一併移除
        現有的其他狀態標籤（含 needs-triage 與舊標籤）；回傳說明移除了什麼與原因的文字（沒有就空字串）。
        needs-triage 不得套在已有決定狀態的 issue 上、舊標籤不得再套用：丟 ValueError 並附原因。"""
        if label not in report.STATUS_LABELS:
            self._add(issue, label, ())
            return ""
        if label in report.LEGACY_LABELS:
            raise ValueError(f"{label} 已移除，不得再套用；請改用 {'／'.join(report.ESCALATION_LABELS)}")
        present = [n for n in self.labels(issue) if n in report.STATUS_LABELS]
        held = {report.canonical_label(n) for n in present}
        if label == report.TRIAGE_LABEL and held - {report.TRIAGE_LABEL}:
            raise ValueError(f"issue #{issue} 已是 {'、'.join(sorted(held - {report.TRIAGE_LABEL}))}，不得再套 {label}（同一 issue 只留一個狀態標籤）")
        holds = any(report.canonical_label(n) == label for n in present)
        drop = [n for n in present if report.canonical_label(n) != label]
        if holds and not drop:
            return ""
        if holds:
            self._gh(*self._edit(issue, (), drop))
        else:
            self._add(issue, label, drop)
        return self._why(label, drop)

    @staticmethod
    def _why(label, drop):
        return f"套用 {label}，移除 {'、'.join(drop)}：同一 issue 只留一個狀態標籤" if drop else ""

    def _edit(self, issue, add, remove):
        args = ["issue", "edit", str(issue), "-R", self.repo]
        for n in add:
            args += ["--add-label", n]
        for n in remove:
            args += ["--remove-label", n]
        return args

    def _add(self, issue, label, remove):
        args = tuple(self._edit(issue, (label,), remove))
        rc, out = self._gh(*args, check=False)
        if rc == 0:
            return
        if "not found" not in out.lower():
            raise GhError(f"gh issue edit 失敗：{self._scrub(out)[:300]}")
        rc, out = self._gh("label", "create", label, "-R", self.repo, "--color", LABEL_COLOR, check=False)
        if rc != 0 and "already exists" not in out.lower():
            raise GhError(f"gh label create 失敗：{self._scrub(out)[:300]}")
        self._gh(*args)

    def labels(self, issue):
        """issue 目前的標籤名稱；只讀。讀不到丟 GhError。"""
        out = self._gh("issue", "view", str(issue), "-R", self.repo, "--json", "labels",
                       "--jq", "[.labels[].name]")[1]
        data = _parse_json(out or "[]", "gh issue view")
        return [str(n) for n in data] if isinstance(data, list) else []

    def has_label(self, issue, label):
        """issue 目前是否已有該標籤（#218，上報去重用）；只讀。舊標籤視為 needs-decision（#237）。"""
        names = self.labels(issue)
        return label in names or (label == "needs-decision" and any(n in report.LEGACY_LABELS for n in names))

    def has_comment(self, issue, task_hash):
        """issue 是否已有同一個 task_hash 的上報交接留言（status=blocked，#218）；只讀。
        設了 decision_authors（#296，lead_run 綁定為 lead 與 admin 帳號）時，只算最新一則信任決策留言之後的上報：
        決定之後仍是同一個問題就留新的上報，否則決定永遠比最新上報新，每次重跑都會移除再加回標籤。"""
        trusted = set(getattr(self, "decision_authors", None) or ())
        if trusted:
            recs = self.issue_comment_records(issue)
            after = (decisions.trusted_decisions(recs, trusted) or [(-1,)])[-1][0]
            return any(_is_escalation(r["body"], task_hash) for r in recs[after + 1:])
        return any(_is_escalation(c, task_hash) for c in self.issue_comments(issue))

    def escalation_comment_url(self, issue, task_hash):
        """同一個 task_hash 的上報留言連結（#380：重跑沒有重貼時，session message 仍要帶留言連結）；只讀。
        範圍與 has_comment 相同（設了 decision_authors 時只看最新信任決策之後）；取最新一則，沒有回空字串。"""
        out = self._gh("issue", "view", str(issue), "-R", self.repo, "--json", "comments",
                       "--jq", "[.comments[] | {author: .author.login, body: .body, url: .url}]")[1]
        data = _parse_json(out or "[]", "gh issue view")
        recs = [{"author": str(c.get("author") or ""), "body": str(c.get("body") or ""), "url": str(c.get("url") or "")}
                for c in data if isinstance(c, dict)] if isinstance(data, list) else []
        trusted = set(getattr(self, "decision_authors", None) or ())
        after = (decisions.trusted_decisions(recs, trusted) or [(-1,)])[-1][0] if trusted else -1
        hits = [r["url"] for r in recs[after + 1:] if _is_escalation(r["body"], task_hash)]
        return hits[-1] if hits else ""

    def remove_label(self, issue, label):
        self._gh("issue", "edit", str(issue), "-R", self.repo, "--remove-label", label)

    # ---- 決策 ----
    def record_decision(self, issue, decision):
        """lead 可自己決定並記錄的類別（#124）；其餘一律拒絕，必須上報。"""
        kind = decision.get("kind")
        if kind not in LEAD_DECIDES:
            raise ValueError(f"lead 無權做 {kind!r} 類決定，必須上報")
        summary = decision.get("summary", "")
        did = decision.get("id") or f"i{issue}-{kind}-" + hashlib.sha256(summary.encode("utf-8")).hexdigest()[:6]
        body = f"lead 決定（{time.strftime('%Y-%m-%d')}）\n\n決定：{summary}\n\n{decisions.marker(did)}\n"
        return self.comment(issue, body)

    def record_owner_decision(self, issue, text):
        """lead_run.py --decision（#296）：把 coordinator 轉述的使用者決定記錄成 issue 留言（標記 [decision:owner-<hash>]）。
        lead 帳號已留過同一個標記就不重貼（別的作者留下的同一標記不算）；空白或含個資丟 ValueError。回傳是否新貼了留言。"""
        text = (text or "").strip()
        if not text:
            raise ValueError("--decision 需要決定內容")
        errs = report._scan(text)
        if errs:
            raise ValueError("決定內容未通過檢查：" + "；".join(sorted(set(errs))))
        did = "owner-" + hashlib.sha256(text.encode("utf-8")).hexdigest()[:10]
        mark = decisions.marker(did)
        if any(r["author"] == self.gh_user and mark in r["body"] for r in self.issue_comment_records(issue)):
            return False
        self.comment(issue, f"owner 決定（{time.strftime('%Y-%m-%d')}）\n\n決定：{text}\n\n"
                            "記錄：lead 依 coordinator 轉述的使用者決定記錄；重跑 lead_run 時會移除上報標籤，並依此決定重新派工。\n\n"
                            f"{mark}\n")
        return True

    # ---- 續跑偵測（#210）：只讀 ----
    def issue_comments(self, issue):
        """issue 的留言內文，依時間由舊到新；只取 stdout 解析。"""
        out = self._gh("issue", "view", str(issue), "-R", self.repo, "--json", "comments",
                       "--jq", "[.comments[].body]")[1]
        data = _parse_json(out or "[]", "gh issue view")
        return [str(c) for c in data] if isinstance(data, list) else []

    def issue_comment_records(self, issue):
        """issue 的留言（作者與內文），依時間由舊到新（#296：判定決策留言是否來自信任作者）；只讀。"""
        out = self._gh("issue", "view", str(issue), "-R", self.repo, "--json", "comments",
                       "--jq", "[.comments[] | {author: .author.login, body: .body}]")[1]
        data = _parse_json(out or "[]", "gh issue view")
        return [{"author": str(c.get("author") or ""), "body": str(c.get("body") or "")}
                for c in data if isinstance(c, dict)] if isinstance(data, list) else []

    def _issue_prs(self, issue):
        """對應本次工作的 PR 清單：內文有 Closes／Fixes／Resolves／Refs #n；設了 branch 時另要求 head 分支名相同，
        並排除已放棄的 PR（#216）。分支名不同的舊 PR（含已關閉未合併者）不算同一次工作。"""
        _, out = self._gh("pr", "list", "-R", self.repo, "--state", "all", "--limit", "100",
                          "--json", "number,state,body,headRefOid,headRefName")
        pat = re.compile(rf"(?:Closes|Fixes|Resolves|Refs)\s+#{issue}\b", re.I)
        hits = [p for p in _parse_json(out or "[]", "gh pr list") if pat.search(p.get("body") or "")]
        if self.branch:
            hits = [p for p in hits if p.get("headRefName") == self.branch]
        return [p for p in hits if p.get("number") not in self.ignore_prs]

    def pr_state(self, issue):
        """對應 issue 的 PR（含已合併與已關閉）：沒有回 None；有未關閉的唯一一個就回它，只有已關閉的回編號最大者；
        同時有多個未關閉的 PR 無法判定，丟 MergeError（不猜）。"""
        hits = self._issue_prs(issue)
        if not hits:
            return None
        live = [p for p in hits if p.get("state") != "CLOSED"]
        if len(live) > 1:
            raise MergeError(f"issue #{issue} 同時有 {len(live)} 個未關閉的 PR，無法判定續跑位置")
        return live[0] if live else max(hits, key=lambda p: p["number"])

    def record_ignore_pr(self, issue, n):
        """明確放棄舊 PR（#216）：只允許已關閉未合併的 PR；在 issue 留言記錄（含機器標記），已記錄過不重複貼。"""
        _, out = self._gh("pr", "view", str(n), "-R", self.repo, "--json", "state")
        state = _parse_json(out, "gh pr view").get("state")
        if state != "CLOSED":
            raise GhError(f"PR #{n} 狀態為 {state}，只能放棄已關閉未合併的 PR")
        if n in ignored_prs(self.issue_comments(issue)):
            return
        body = (f"lead 放棄舊 PR #{n}（已關閉未合併）：續跑偵測與合併不再把它當成本次工作，改以目前的分支重做。\n\n"
                + IGNORE_MARKER.format(n=n) + "\n")
        self.comment(issue, body)

    def record_abandon(self, issue, reason, pr):
        """放棄 issue（#243，lead_run.py --abandon）：在 issue 留一則記錄（含機器標記）；同一原因已記錄過不重複貼。回傳是否新貼了留言。"""
        marker = abandon_marker(reason)
        if any(marker in c for c in self.issue_comments(issue)):
            return False
        what = f"對應的 PR #{pr} 已關閉未合併" if pr else "尚無 PR"
        self.comment(issue, f"lead 放棄 issue #{issue}（{what}）\n\n原因：{reason}\n\n"
                            "接著整組關閉 issue team：關閉非 lead 的 agent 與 pane、清理 worktree、信任記錄與位置表；遠端分支與舊 PR 不動。\n\n"
                            + marker + "\n")
        return True

    def record_skip_issue_lint(self, issue, reason):
        """--skip-issue-lint：在 issue 留言記錄略過格式檢查的原因；同一原因已記錄過就不重複貼。回傳是否新貼了留言。"""
        marker = skip_lint_marker(reason)
        if any(marker in c for c in self.issue_comments(issue)):
            return False
        self.comment(issue, f"lead 略過本 issue 的格式檢查（--skip-issue-lint）\n\n原因：{reason}\n\n"
                            "只略過 body_lint 的 issue 格式檢查；Test seams 檢查（research 類除外）仍適用。\n\n" + marker + "\n")
        return True

    def record_lint_exempt(self, issue, since):
        """既有 issue（編號小於 issue_lint_since）豁免 Test seams 與格式檢查：在 issue 留言記錄；同一門檻已記錄過就不重複貼。回傳是否新貼了留言。"""
        marker = lint_exempt_marker(since)
        if any(marker in c for c in self.issue_comments(issue)):
            return False
        self.comment(issue, f"lead 對本 issue 豁免 Test seams 與格式檢查：編號 #{issue} 小於 issue_lint_since（{since}，由 init 設定），視為既有 issue。\n\n"
                            "新 issue（編號大於或等於門檻）照常檢查；門檻只能由 init 寫入，agent 不得修改。\n\n" + marker + "\n")
        return True

    def record_same_vendor(self, issue, reason, warnings):
        marker = same_vendor_marker(reason)
        if any(marker in c for c in self.issue_comments(issue)):
            return False
        lines = "\n".join(f"- {w}" for w in warnings)
        self.comment(issue, "⚠ 警告：本 issue 的角色未依預設分離廠牌（[roles] allow_same_vendor，使用者經 init 於終端機確認）。\n\n"
                            f"原因：{reason}\n\n{lines}\n\n盲點可能重疊；廠牌分離是預設，agent 不得自行設定此例外。\n\n"
                            + marker + "\n")
        return True

    # ---- 合併 ----
    def _find_pr(self, issue):
        hits = [p for p in self._issue_prs(issue) if p.get("state") != "CLOSED"]   # 已關閉的同分支 PR 不是合併對象
        if len(hits) != 1:
            raise MergeError(f"找不到唯一對應 issue #{issue} 的 PR（符合 {len(hits)} 個）")
        return hits[0]

    def pr_binding(self, pr):
        """驗收對象（#313）：repo、PR 編號、base、完整 head SHA，以及 head 分支名（供驗收比對用）。"""
        info = self._pr_view(pr)
        sha = str(info.get("headRefOid") or "")
        if not _FULL_SHA.fullmatch(sha):
            raise GhError(f"PR #{pr} 取不到完整的 head SHA")
        return {"repo": self.repo, "pr": int(info.get("number") or pr), "base": str(info.get("baseRefName") or ""),
                "head_sha": sha, "head_ref": str(info.get("headRefName") or "")}

    def _pr_view(self, n, check=True):
        rc, out = self._gh("pr", "view", str(n), "-R", self.repo, "--json",
                           "number,state,baseRefName,headRefOid,headRefName", check=check)
        return _parse_json(out, "gh pr view") if rc == 0 and "{" in out else {}

    @staticmethod
    def _drift(binding, info):
        """PR 現況與驗收對象不同的欄位（#313）；空清單代表一致。"""
        out = []
        if info.get("baseRefName") != binding["base"]:
            out.append(f"base {binding['base']} → {info.get('baseRefName') or '未知'}")
        if info.get("headRefOid") != binding["head_sha"]:
            out.append(f"head {binding['head_sha'][:12]} → {str(info.get('headRefOid') or '未知')[:12]}")
        return out

    def merge(self, issue, binding=None):
        """只合併驗收過的那一版（#313）：binding 是 verify 記下的 repo、PR 編號、base、完整 head SHA；
        缺綁定或格式不對就拒絕；與現況任一不符丟 StaleVerificationError（回到驗收）；milestone → main 須人類核准，不由 agent 合併。
        merge queue 下 gh pr merge 只是排入佇列：輪詢到 MERGED，期間 head 或 base 變動同樣回到驗收。"""
        if not isinstance(binding, dict) or any(not binding.get(k) for k in BINDING_KEYS) \
                or not _FULL_SHA.fullmatch(str(binding["head_sha"])):
            raise MergeError(f"issue #{issue} 沒有綁定驗收對象（repo、PR 編號、base、完整 head SHA），拒絕合併")
        if binding["repo"] != self.repo:
            raise StaleVerificationError(f"驗收的 repo {binding['repo']} 與合併目標 {self.repo} 不同")
        n = self._find_pr(issue)["number"]
        if n != binding["pr"]:
            raise StaleVerificationError(f"驗收的是 PR #{binding['pr']}，目前對應的是 PR #{n}")
        info = self._pr_view(n)
        if info.get("state") == "CLOSED":
            raise ClosedUnmergedError(n, f"PR #{n} 已關閉但未合併")
        if info.get("state") == "MERGED" and not self._drift(binding, info):   # 已由先前的排隊合併：同一版，不重下指令
            return {"pr": n, "head_sha": binding["head_sha"][:12]}
        if info.get("state") != "OPEN":
            raise MergeError(f"PR #{n} 狀態為 {info.get('state') or '未知'}，不是可合併的開啟狀態")
        if info.get("baseRefName") == "main" and str(info.get("headRefName") or "").startswith("milestone/"):
            raise MergeError(f"PR #{n} 是 milestone → main 的發布，須人類核准後由人合併，agent 不合併")
        drift = self._drift(binding, info)
        if drift:
            raise StaleVerificationError(f"PR #{n} 在驗收後變動（{'；'.join(drift)}）")
        sha = binding["head_sha"]
        rc, out = self._gh("pr", "merge", str(n), "-R", self.repo, "--merge", "--match-head-commit", sha, check=False)
        if rc != 0:
            drift = self._drift(binding, self._pr_view(n, check=False))
            if drift:
                raise StaleVerificationError(f"PR #{n} 在驗收後變動（{'；'.join(drift)}）")
            raise MergeError(f"PR #{n} 合併指令被拒：{self._scrub(out)[:300]}")
        deadline = self._clock() + self.merge_timeout
        while True:
            info = self._pr_view(n, check=False)
            state = info.get("state")
            if state == "MERGED":
                if info.get("headRefOid") != sha:
                    raise MergeError(f"PR #{n} 已合併，但合併的 head {str(info.get('headRefOid'))[:12]} 不是驗收的 {sha[:12]}；需要人工確認")
                return {"pr": n, "head_sha": sha[:12]}
            if state == "CLOSED":
                raise ClosedUnmergedError(n, f"PR #{n} 已關閉但未合併（可能被移出 merge queue）")
            drift = self._drift(binding, info) if state == "OPEN" else []
            if drift:   # 排隊中被 push 或改 base：GitHub 會移出佇列，回到驗收後重新排
                raise StaleVerificationError(f"PR #{n} 排入 merge queue 後變動（{'；'.join(drift)}）")
            if self._clock() >= deadline:
                raise MergeError(f"PR #{n} 等待合併逾時（{self.merge_timeout} 秒仍為 {state or '未知'}）")
            self._sleep(self.poll_s)

    # ---- 委派給 workflow 的動作 ----
    def verify(self, issue):
        if not self._verifier:
            raise NotImplementedError("未注入 verifier（由 workflow 驅動 builder、tester、reviewer 後回傳結果）")
        return self._verifier(issue)

    def fix(self, issue, feedback):
        if not self._fixer:
            raise NotImplementedError("未注入 fixer")
        return self._fixer(issue, feedback)

    def cleanup(self, issue):
        if not self._cleaner:
            raise NotImplementedError("未注入 cleaner（可用 cleanup_argv 組出 cleanup.py 指令）")
        return self._cleaner(issue)


def cleanup_argv(issue, pr, repo, admin_user, ws, branch, prune, tools_dir, machine=None, ssh_target=None,
                 ssh_key=None, remote_box=None, remote_worktree=None, box=None, comment_out=None,
                 closed_unmerged=False, phase=None, agents_result=None):
    """組出 cleanup.py --execute 的指令（不含 token；cleanup.py 自己以 --gh-user 取 token）。
    整組關閉（#243）：closed_unmerged 帶 --closed-unmerged（PR 已關閉未合併或放棄尚無 PR 的 issue，此時 pr 為 0）；
    phase 為 agents／rest 時分兩階段執行，agents_result 是兩階段共用的結果檔。"""
    argv = ["python3", "-I", os.path.join(tools_dir, "cleanup.py"), "--issue", str(issue), "--pr", str(pr or 0),
            "--repo", repo, "--gh-user", admin_user, "--ws", ws, "--branch", branch, "--prune", prune, "--execute"]
    if closed_unmerged:
        argv.append("--closed-unmerged")
    for flag, val in (("--phase", phase), ("--agents-result", agents_result), ("--machine", machine), ("--ssh-target", ssh_target), ("--ssh-key", ssh_key),
                      ("--remote-box", remote_box), ("--remote-worktree", remote_worktree),
                      ("--box", box), ("--comment-out", comment_out)):
        if val:
            argv += [flag, val]
    return argv
