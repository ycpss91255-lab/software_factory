import contextlib
import fcntl
import hashlib
from pathlib import Path
import uuid
import json
import os
import re
import subprocess
import sys
import time
import tomllib
from datetime import datetime
from urllib.parse import quote

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "gates"))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shared"))
import body_lint  # noqa: E402
import bounded_run  # noqa: E402
import decisions  # noqa: E402
import evidence  # noqa: E402
import handoff  # noqa: E402
import herdr_drive  # noqa: E402
import report  # noqa: E402
import resources  # noqa: E402
import round_restart  # noqa: E402
import target  # noqa: E402

LEAD_DECIDES = ("approve", "reject", "return", "merge")
LABEL_COLOR = "d93f0b"
IGNORE_MARKER = "<!-- herdr-tracks:ignore-pr:{n} -->"
_IGNORE_RE = re.compile(r"<!-- herdr-tracks:ignore-pr:(\d+) -->")


def transient(exc):
    return isinstance(exc, TemporaryGhError)


def invalidate_issue_if_cached(io, issue):
    if hasattr(io, "invalidate_issue"):
        io.invalidate_issue(issue)


def recorded_comments(io, issue, *, bodies=False):
    invalidate_issue_if_cached(io, issue)
    read = io.issue_comments if bodies else io.issue_comment_records
    pending = list(io._pending_comments(issue)) if hasattr(io, "_pending_comments") else []
    records = list(read(issue))
    return records + ([r["body"] for r in pending] if bodies else pending)


def _diagnostic(text):
    text = re.sub(r"https?://[^\s\"'<>]+", "", text, flags=re.I)
    text = re.sub(r"(?m)^\s*gh\s+(?:api|pr|issue|repo|auth)\b.*?(?:失敗：|$)", "", text)
    return re.sub(r"(?<!\S)--?[\w-]+(?:[= ](?:\"[^\"]*\"|'[^']*'|\S+))?", "", text)


def temporary_http_status(code):
    return code == "429" or code.startswith("5")


def _temporary(detail):
    if re.search(r"遭限流|rate limit|rate_limit", detail, re.I):
        return True
    status = re.search(r"\bHTTP\s+(\d{3})\b", detail, re.I)
    if status:
        return temporary_http_status(status[1])
    return bool(re.search(r"error connecting to |connection|network|timed? ?out|timeout|resolve host|"
                          r"temporary failure|dial tcp|\bEOF[ \t]*\r?$|unavailable", detail, re.I | re.M))


class GhError(RuntimeError):
    def __new__(cls, *args):
        if cls is GhError and args and _temporary(_diagnostic(str(args[0]))):
            cls = TemporaryGhError
        return super().__new__(cls, *args)


class TemporaryGhError(GhError):
    pass


class RequestError(GhError):
    pass


def raise_converted(io, exc, fallback):
    if getattr(io, "wait_for_github", None) and isinstance(exc, GhError) and transient(exc):
        raise exc
    raise fallback from exc


def resume_call(io, fn, *args):
    wait = getattr(io, "wait_for_github", None)
    while True:
        try:
            return fn(*args)
        except GhError as exc:
            if not wait or not transient(exc) or not wait(str(exc)):
                raise


class AccountError(GhError):
    pass


class MergeError(GhError):
    pass


class ClosedUnmergedError(MergeError):
    def __init__(self, pr, message):
        super().__init__(message)
        self.pr = pr


class StaleVerificationError(MergeError):
    pass


class ChecksPendingError(MergeError):
    pass


class MergeConflictError(MergeError):
    def __init__(self, pr, base, message):
        super().__init__(message)
        self.pr, self.base = pr, base


class StaleBaseError(MergeConflictError):
    pass


BINDING_KEYS = ("repo", "pr", "base", "head_sha")
_FULL_SHA = re.compile(r"[0-9a-f]{40}")
_STATUS_QUERY = ("query($owner:String!,$name:String!,$number:Int!,$base:String!){repository(owner:$owner,name:$name){"
                 "mergeQueue(branch:$base){id} pullRequest(number:$number){id state headRefOid mergeable mergeStateStatus "
                 "timelineItems(last:1,itemTypes:[REMOVED_FROM_MERGE_QUEUE_EVENT]){nodes{"
                 "... on RemovedFromMergeQueueEvent{reason}}} mergeQueueEntry{state}}}}")
_ENQUEUE_MUTATION = ("mutation($id:ID!,$sha:GitObjectID!){enqueuePullRequest(input:{pullRequestId:$id,expectedHeadOid:$sha})"
                     "{mergeQueueEntry{state}}}")
_QUEUE_MSG = re.compile(r"merge strategy for .* is set by the merge queue", re.I)
NEEDS_UPDATE_MERGEABLE = ("CONFLICTING",)
NEEDS_UPDATE_STATES = ("DIRTY", "BEHIND")
UNKNOWN_REREADS = 3
RATE_LIMIT_TIMEOUT = 3660
RATE_LIMIT_RETRIES = 10
_NO_CHECKS = re.compile(r"^no (?:required )?checks reported on the .* branch$", re.I | re.M)


def _default_run(cmd, env=None, stdin=None):
    try:
        p = bounded_run.run(cmd, input=stdin, env={**os.environ, **(env or {})},
                            capture_output=True, text=True, encoding="utf-8", errors="replace")
    except bounded_run.CommandTimeout as e:
        raise TemporaryGhError(str(e)) from e
    if p.returncode == 0:
        return 0, p.stdout.strip()
    return p.returncode, (p.stdout + p.stderr).strip()


def skip_lint_marker(reason):
    return f"<!-- herdr-tracks:skip-issue-lint:{hashlib.sha256(reason.encode('utf-8')).hexdigest()[:10]} -->"


def abandon_marker(reason):
    return f"<!-- herdr-tracks:abandon:{hashlib.sha256(reason.encode('utf-8')).hexdigest()[:12]} -->"


def lint_exempt_marker(since):
    return f"<!-- herdr-tracks:lint-exempt:{int(since)} -->"


def same_vendor_marker(reason):
    return f"<!-- herdr-tracks:same-vendor:{hashlib.sha256(reason.encode('utf-8')).hexdigest()[:12]} -->"


def role_switch_marker(stamp):
    return f"<!-- herdr-tracks:role-switch:{hashlib.sha256(stamp.encode('utf-8')).hexdigest()[:12]} -->"


def ignored_prs(comments):
    return {int(m.group(1)) for c in comments for m in _IGNORE_RE.finditer(str(c))}


def target_merge(repo, base, sha, query):
    rc, out = query(f"repos/{repo}/compare/{sha}...{quote(base, safe='')}")
    if rc:
        raise TemporaryGhError(f"無法查詢 {base} 是否包含 {sha[:12]}（結束碼 {rc}）")
    data = _parse_json(out, "gh api compare")
    if isinstance(data, dict) and type(data.get("behind_by")) is int:
        if data.get("status") in ("behind", "diverged") and data["behind_by"] > 0:
            return None
        if data.get("status") == "ahead" and data["behind_by"] == 0 and isinstance(data.get("commits"), list):
            for commit in data["commits"]:
                parents = commit.get("parents") if isinstance(commit, dict) else None
                if (isinstance(parents, list) and len(parents) >= 2 and isinstance(parents[1], dict)
                        and parents[1].get("sha") == sha and _FULL_SHA.fullmatch(str(commit.get("sha")))):
                    return commit["sha"]
    raise TemporaryGhError(f"無法從 {base} 的比較結果確認 {sha[:12]} 的合併提交")


def _parse_json(text, what):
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
    raise RequestError(f"{what} 的輸出不是有效的 JSON：{text[:120]!r}")


def item_errors(item, field, source):
    errors = body_lint.check_comment(f"結論：{source}\n- {item}", "handoff")
    if field in ("decisions", "blockers"):
        errors.extend(evidence.check_item(item, field, decision=field == "decisions", required=True))
    return errors


def list_supplement(text, title):
    span = body_lint._sections(text, (title,)).get(title)
    if not span:
        return None
    begin, content, end = span
    original = text[begin:end]
    if any(token in original for token in ("<!--", "-->", "```", "~~~")):
        return None
    checklist = title == "驗收標準"
    edits = []
    offset = content - begin
    for raw in text[content:end].splitlines(keepends=True):
        start = offset
        offset += len(raw)
        line = raw.rstrip("\r\n")
        if not line.strip() or (checklist and edits and line.startswith("  ")):
            continue
        if not line.startswith("- "):
            return None
        if checklist:
            item = line[2:].lstrip()
            if not item or item.startswith("["):
                return None
            edits.append((start + 2, "", "[ ] "))
        elif "上層" in line:
            match = re.fullmatch(r"- 上層( ?)#[0-9]+(?:｜關聯(?:[：:]| )?#[0-9]+(?:、#[0-9]+)*)?", line)
            if edits or not match:
                return None
            edits.append((start + match.start(1), match[1], "："))
    if not edits:
        return None
    result = original
    for pos, before, after in reversed(edits):
        result = result[:pos] + after + result[pos + len(before):]
    restored = result
    for pos, before, after in edits:
        if not restored.startswith(after, pos):
            return None
        restored = restored[:pos] + before + restored[pos + len(after):]
    return result if restored.encode() == original.encode() else None


def research_wording(title, body):
    errors = []
    for _, _, _, item, numbers in evidence._comment_items(body, errors, title):
        for number, line in zip(numbers, item.split("\n")):
            line = line.replace("**", "").replace("__", "")
            words = [word for word in body_lint.FILLERS if word in line]
            if "未驗證" not in item:
                words.extend(evidence.GUESS.findall(line))
            if words:
                errors.append(f"{title} 內文第 {number} 行含「{'、'.join(words)}」")
    return errors


def _supplement_errors(body, kind, source):
    original, titles = source
    opening, separator, rest = body.partition("\n\n")
    if not separator or "\n" in opening:
        return ["補件引用格式不符"]
    for title in titles:
        quote = list_supplement(original, title) if title in ("驗收標準", "相關") else None
        if not quote or not (rest == quote or rest.startswith(quote + "\n\n")):
            return ["補件引用與來源原文不符"]
        rest = rest[len(quote) + 2:]
    if rest and not rest.startswith(("## Root cause\n", "## 最小範例\n", "## Test seams\n")):
        return ["補件引用後的研究段落格式不符"]
    errors = body_lint._privacy(body) + body_lint.check_comment(opening, kind)
    headings = []
    for start, end, line, code in evidence.markdown_blocks(rest, errors):
        if not code and evidence.HEADING.match(line):
            title = line.strip().lstrip("#").strip()
            if title not in ("Root cause", "最小範例", "Test seams"):
                return ["補件研究段落標題不符"]
            headings.append((start, end, title))
    for i, (_, start, title) in enumerate(headings):
        end = headings[i + 1][0] if i + 1 < len(headings) else len(rest)
        content = rest[start:end].strip()
        errors.extend(research_wording(title, content))
        errors.extend(evidence.check_comment(content, research_title=title))
    return errors


def send_generated(io, issue, body, kind="decision", *, pr=False, recover=None, source=None, narrative=None):
    if narrative is not None:
        errors = body_lint.check_comment(narrative, kind) + body_lint._privacy(body)
    else:
        errors = body_lint.check_comment(body, kind) if source is None else _supplement_errors(body, kind, source)
    if errors and recover:
        body = recover("；".join(errors))
        errors = body_lint.check_comment(body, kind)
    if errors:
        raise ValueError("；".join(errors))
    return io.pr_comment(issue, body) if pr else io.comment(issue, body)


def _is_escalation(body, task_hash):
    b = handoff.parse(body)
    return bool(b and not handoff.validate(b) and b["status"] == "blocked" and b["task_hash"] == task_hash)


def _current_round(io, issue, recs, decision_authors=None):
    trusted = set(getattr(io, "decision_authors", None) or decision_authors or ())
    after = (decisions.trusted_decisions(recs, trusted) or [(-1,)])[-1][0] if trusted else -1
    for i in range(len(recs) - 1, after, -1):
        if recs[i]["author"] != getattr(io, "gh_user", None):
            continue
        block = handoff.parse(recs[i]["body"])
        if (block and not handoff.validate(block) and block["issue"] == issue
                and block["role"] == "supervisor" and block["phase"] == "review" and block["status"] == "ok"):
            return recs[i + 1:]
    return recs[after + 1:]


class LeadIO:
    def __init__(self, repo, gh_user, run=None, sleep=None, clock=None, merge_timeout=900, poll_s=10,
                 verifier=None, fixer=None, cleaner=None, box=None):
        self.repo, self.gh_user = repo, gh_user
        self._run = run or _default_run
        self._requires_config = self._run is _default_run
        self._sleep = sleep or time.sleep
        self.set_quota_until = None
        self._clock = clock or time.monotonic
        self.merge_timeout, self.poll_s = merge_timeout, poll_s
        self._verifier, self._fixer, self._cleaner = verifier, fixer, cleaner
        self.box = box
        self.privacy_config = None
        self.stale = False
        self.github_waits = {}
        self.failed_operation = None
        self.wait_for_github = None
        self.require_delivery = False
        self._defer_retry = False
        self._issues = {}
        self._env = None
        self.branch, self.ignore_prs = None, set()

    def _auth_env(self):
        if self._env is None:
            rc, tok = self._run(["gh", "auth", "token", "--user", self.gh_user], None)
            if rc != 0 or not tok.strip():
                raise AccountError(f"取不到帳號 {self.gh_user} 的 token；請先以該帳號 gh auth login")
            env = {"GH_TOKEN": tok.strip()}
            rc, login, _ = self._request(["gh", "api", "user", "--jq", ".login"], env=env, check=False)
            if rc != 0 or login.strip() != self.gh_user:
                raise AccountError(f"token 對應的登入帳號與設定的 {self.gh_user} 不符，拒絕執行")
            self._env = env
        return self._env

    def _quota_reset(self, env):
        def fetch(cmd, *, env):
            try:
                return self._run(cmd, env)[1]
            except GhError:
                return None

        quota = resources.read_quota(fetch, env={"GH_TOKEN": env["GH_TOKEN"]})
        if quota["remaining"] == 0:
            return datetime.fromisoformat(quota["reset_at"].replace("Z", "+00:00")).timestamp()
        return None

    def _request(self, cmd, env, role="lead", check=True, **kw):
        deadline = self._clock() + RATE_LIMIT_TIMEOUT
        retried_expired = False
        for attempt in range(RATE_LIMIT_RETRIES + 1):
            rc, out = self._run(cmd, env, **kw)
            if rc == 0:
                return rc, out, True
            if cmd[1:3] == ["pr", "checks"] and "--json" in cmd:
                if rc == 1 and _NO_CHECKS.fullmatch(out.strip()):
                    return rc, "[]", True
                try:
                    checks = json.loads(out)
                except ValueError:
                    checks = None
                if isinstance(checks, list) and all(isinstance(c, dict) for c in checks):
                    return rc, out, True
            diagnostic = _diagnostic(out)
            if re.search(r"\bHTTP\s+401\b", diagnostic, re.I):
                self._env = None
                raise AccountError("GitHub 帳號憑證失效（HTTP 401）")
            retry = re.search(r"\bRetry-After:\s*(\d+)\b", diagnostic, re.I)
            if not (re.search(r"\brate limit\b", diagnostic, re.I)
                    or (retry and re.search(r"\bHTTP (403|429)\b", diagnostic, re.I))):
                temporary = _temporary(diagnostic)
                if check or (temporary and (self.wait_for_github or self._defer_retry or cmd[1:3] == ["api", "user"])):
                    detail = self._brief(out.replace(env["GH_TOKEN"], "<REDACTED>"))
                    error = TemporaryGhError if temporary else RequestError
                    raise error(f"gh {' '.join(cmd[1:3])} 失敗：{detail}")
                return rc, out, False
            if self._defer_retry:
                raise TemporaryGhError(f"gh {' '.join(cmd[1:3])} 遭限流")
            if attempt == RATE_LIMIT_RETRIES or self._clock() >= deadline:
                break
            reset = None if retry else self._quota_reset(env)
            now = time.time()
            if retry:
                delay = max(1, int(retry[1]))
            elif reset is None:
                delay = 60 * 2 ** attempt
            elif reset > now:
                delay = reset - now
            else:
                delay = 60 if retried_expired else 0
                retried_expired = True
            if self._clock() + delay > deadline:
                break
            if not delay:
                continue
            until = now + delay
            print(f"{role} 等待 GitHub 額度恢復，預計重試時間 {int(until)}", file=sys.stderr, flush=True)
            if self.set_quota_until:
                self.set_quota_until(until)
            try:
                self._sleep(delay)
            finally:
                if self.set_quota_until:
                    self.set_quota_until(None)
        raise TemporaryGhError(f"gh {' '.join(cmd[1:3])} 遭限流，已達重試上限")

    def _gh(self, *args, check=True, stdin=None, author=None):
        operation = (author, args)
        try:
            rc, out, valid = self._authenticated(*args, check=check, stdin=stdin, author=author)
        except TemporaryGhError:
            self.failed_operation = operation
            raise
        if valid:
            self.github_waits.pop(operation, None)
        return rc, out

    def _authenticated(self, *args, check=True, stdin=None, author=None):
        kw = {"stdin": stdin} if stdin is not None else {}
        if author and author != self.gh_user:
            rc, token = self._run(["gh", "auth", "token", "--user", author], None)
            if rc or not token.strip():
                raise AccountError("取不到交接角色的 GitHub 憑證")
            token = token.strip()
        else:
            token = self._auth_env()["GH_TOKEN"]
        if args[:2] in (("issue", "edit"), ("issue", "comment"), ("issue", "close"), ("pr", "comment")):
            self.invalidate_issue(args[2])
        role = getattr(self, "account_roles", {}).get(author, "交接角色") if author else "lead"
        return self._request(["gh", *args], {"GH_TOKEN": token}, role=role, check=check, **kw)

    def git_identity(self, login):
        uid = self._gh("api", f"users/{login}", "--jq", ".id")[1].strip()
        if not uid.isdigit():
            raise RequestError("取不到帳號 id")
        return login, f"{uid}+{login}@users.noreply.github.com"

    def gh(self, *args):
        return self._gh(*args)[1]

    def _scrub(self, text):
        tok = (self._env or {}).get("GH_TOKEN")
        return text.replace(tok, "<REDACTED>") if tok else text

    def _brief(self, text, head=100, tail=300):
        s = self._scrub(text or "")
        if len(s) <= head + tail:
            return s
        return f"{s[:head]} …（略 {len(s) - head - tail} 字）… {s[-tail:]}"

    def issue_url(self, issue):
        return f"https://github.com/{self.repo}/issues/{issue}"

    def _try_once(self, fn, *args):
        previous = self._defer_retry
        self._defer_retry = True
        try:
            return fn(*args)
        finally:
            self._defer_retry = previous

    def _cache_path(self, args):
        key = hashlib.sha256(json.dumps([self.repo, self.gh_user, *args]).encode()).hexdigest()
        return Path(self.box) / "forge-cache" / key

    def _save_cache(self, path, out):
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix("." + uuid.uuid4().hex)
        tmp.write_text(out, encoding="utf-8")
        tmp.replace(path)

    def _cached(self, *args, fallback, save=True):
        if not self.box:
            return self._gh(*args)[1], True
        path = self._cache_path(args)
        try:
            out = self._try_once(self._gh, *args)[1]
        except GhError as exc:
            if not transient(exc):
                raise
            self.stale = True
            print(f"GitHub 暫時無法讀取，快取可能過時：{exc}", file=sys.stderr)
            if path.exists():
                return path.read_text(encoding="utf-8"), False
            if fallback is None:
                raise
            return fallback, False
        if save:
            self._save_cache(path, out)
        return out, True

    def _issue_args(self, issue):
        return ("issue", "view", str(issue), "-R", self.repo, "--json", "body,labels,comments")

    def invalidate_issue(self, issue):
        self._issues.pop(str(issue), None)

    def _issue(self, issue, fresh=False):
        key = str(issue)
        if fresh:
            self.invalidate_issue(issue)
        if key in self._issues:
            return self._issues[key]
        args = self._issue_args(issue)
        if fresh or self._defer_retry:
            out, online = self._gh(*args)[1], True
        else:
            out, online = self._cached(*args, fallback=None, save=False)
        data = _parse_json(out, "gh issue view")
        if not (isinstance(data, dict) and isinstance(data.get("body"), str)
                and isinstance(data.get("comments"), list)):
            raise RequestError("gh issue view 回傳格式錯誤")
        for comment in data["comments"]:
            if not isinstance(comment, dict) or not isinstance(comment.get("body"), str):
                raise RequestError("gh issue view 留言格式錯誤")
            author = comment.get("author")
            if author is not None and not (isinstance(author, dict) and isinstance(author.get("login"), str)):
                raise RequestError("gh issue view 留言作者格式錯誤")
            if comment.get("url") is not None and not isinstance(comment["url"], str):
                raise RequestError("gh issue view 留言連結格式錯誤")
        if not isinstance(data.get("labels"), list):
            data["labels"] = []
            return data
        if any(not isinstance(label, dict) or not isinstance(label.get("name"), str) for label in data["labels"]):
            raise RequestError("gh issue view 標籤格式錯誤")
        if online:
            if self.box and not fresh and not self._defer_retry:
                self._save_cache(self._cache_path(args), out)
            self._issues[key] = data
        return data

    def issue_body(self, issue):
        return self._issue(issue)["body"]

    def comment(self, issue, body):
        return self._comment("issue", issue, body)

    def pr_comment(self, pr, body):
        return self._comment("pr", pr, body)

    def _comment(self, kind, n, body):
        return self._record(kind, n, body)

    @staticmethod
    def _worker_key(issue, pr, head, author, source):
        action = "review" if head else "pr" if pr else "issue"
        key = hashlib.sha256(json.dumps([issue, pr, action, author, source]).encode()).hexdigest() if source else None
        return action, key

    def worker_record(self, issue, pr, body, head, author=None, source=None):
        action, key = self._worker_key(issue, pr, head, author, source)
        return self._record(action, pr or issue, body, head, issue, author, key)

    def worker_published(self, issue, pr, head, author, source):
        action, key = self._worker_key(issue, pr, head, author, source)
        marker = f"<!-- outbox:{key} -->"
        target = pr or issue
        bodies = [self._review_bodies(target)] if action == "review" else self.issue_comments(target, fresh=True)
        return any(marker in body for body in bodies)

    def _review_bodies(self, pr):
        return self._gh("api", f"repos/{self.repo}/pulls/{pr}/reviews", "--paginate", "--jq", ".[].body")[1]

    def _record(self, action, n, body, head=None, issue=None, author=None, key=None):
        item = dict(action=action, target=n, issue=issue or n, body=body, head=head,
                    author=author, key=key or uuid.uuid4().hex)
        if issue is not None:
            item["worker"] = True
        if not self.box:
            return self._deliver(item, False)
        if action == "issue" and getattr(self, "decision_authors", None):
            item["decision_authors"] = sorted(self.decision_authors)
        return self.flush(item)

    def _outbox(self):
        scope = hashlib.sha256(f"{self.repo}:{self.gh_user}".encode()).hexdigest()[:16]
        return Path(self.box) / "outbox" / scope

    @staticmethod
    def _read_item(path):
        row = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(row, dict) or not row.keys() >= {"issue", "action", "target", "body", "key", "head"}:
            raise ValueError("欄位不完整")
        if row["action"] not in ("issue", "pr", "review", "add", "remove"):
            raise ValueError("未知的 outbox 動作")
        return row

    def _pending_comments(self, issue):
        if not self.box:
            return
        for path in sorted(self._outbox().glob("*.json")):
            try:
                row = self._read_item(path)
            except FileNotFoundError:
                continue
            except ValueError as exc:
                print(f"outbox/{path.name} 損毀：{exc}", file=sys.stderr)
                continue
            if row["action"] == "issue" and row["target"] == issue and isinstance(row["body"], str):
                yield {"author": row.get("author") or self.gh_user, "body": row["body"]}

    def _recorded_bodies(self, issue):
        return recorded_comments(self, issue, bodies=True)

    def flush(self, item=None):
        if not self.box:
            return ""
        root = Path(self.box)
        folder = self._outbox()
        scope = folder.name
        folder.mkdir(parents=True, exist_ok=True)
        with (root / f"outbox-{scope}.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            current = None
            if item:
                item["created"] = time.time_ns()
                current = folder / f"{item['created']:020}-{uuid.uuid4().hex}.json"
                herdr_drive.write_json_atomic(current, item)
            for path in sorted((root / "failed-outbox").glob("*")):
                if not path.is_file():
                    continue
                try:
                    self._read_item(path)
                except ValueError as exc:
                    print(f"failed-outbox/{path.name} 損毀：{exc}", file=sys.stderr)
            result, outdated = "", False
            for path in sorted(folder.iterdir()):
                if not path.is_file():
                    continue
                owner = "outbox"
                try:
                    if path.suffix != ".json":
                        raise ValueError("留言尚未完成換檔")
                    row = self._read_item(path)
                    owner = f"issue #{row['issue']}"
                    replay = path != current or row["action"] in ("issue", "pr", "review")
                    result = self._try_once(self._deliver, row, replay)
                except AccountError as exc:
                    print(f"outbox 暫停送出，保留待送項目：{exc}", file=sys.stderr)
                    if item:
                        return ""
                    raise
                except (GhError, ValueError) as exc:
                    if isinstance(exc, GhError) and transient(exc):
                        if not item or self.require_delivery:
                            raise
                        print(f"outbox 暫緩送出：{exc}", file=sys.stderr)
                        return ""
                    rejected = root / ("stale-reviews" if isinstance(exc, StaleVerificationError) else "failed-outbox")
                    rejected.mkdir(exist_ok=True)
                    path.replace(rejected / path.name)
                    print(f"{owner}：{exc}，原文保留於 {rejected.name}/{path.name}", file=sys.stderr)
                    result = ""
                    outdated |= path == current and isinstance(exc, StaleVerificationError)
                    continue
                path.unlink()
            return False if outdated else result

    def _check_public_body(self, body):
        if not self.privacy_config:
            if self._requires_config:
                raise ValueError("缺少工作區設定來源，停止送出留言")
            return
        with open(self.privacy_config, "rb") as f:
            privacy = tomllib.load(f).get("privacy", {})
        if not isinstance(privacy, dict) or not isinstance(privacy.get("blocked_words", []), list):
            raise ValueError("privacy.blocked_words 必須是字串陣列")
        folded = body.casefold()
        for index, word in enumerate(privacy.get("blocked_words", [])):
            if not isinstance(word, str) or not word:
                raise ValueError(f"privacy.blocked_words[{index}] 必須是非空字串")
            if word.casefold() in folded:
                raise ValueError(f"留言符合 privacy.blocked_words[{index}]，停止送出")

    def _deliver(self, row, replay):
        kind, n, body = row["action"], row["target"], row["body"]
        if kind == "add":
            if replay and body not in report.STATUS_LABELS and body in self.labels(n):
                return ""
            return self._add_label(n, body)
        if kind == "remove":
            if not replay or body in self.labels(n):
                self._gh("issue", "edit", str(n), "-R", self.repo, "--remove-label", body)
            return ""
        if kind not in ("issue", "pr", "review"):
            raise ValueError("未知的 outbox 動作")
        marker = f"<!-- outbox:{row['key']} -->"
        if replay:
            if kind == "review":
                existing = self._review_bodies(n)
            elif kind == "issue" and (block := handoff.parse(body)) and not handoff.validate(block) and (
                    block["phase"] == "report" and block["status"] == "blocked" and block["issue"] == n):
                records = self.issue_comment_records(n, fresh=True)
                current = _current_round(self, n, records, row.get("decision_authors"))
                for record in reversed(current):
                    if _is_escalation(record["body"], block["task_hash"]):
                        return record.get("url", "")
                existing = [record["body"] for record in records]
            else:
                existing = self.issue_comments(n, fresh=True)
            if isinstance(existing, str):
                existing = [existing]
            if any(marker in c for c in existing):
                return ""
        if self.box:
            first = re.search(r"\S[^\r\n]*", body)
            if not first or not first.group().startswith("結論："):
                body = marker + "\n" + body
            elif re.search(r"^[ \t]*```json[ \t]*\r?$", body, re.M):
                end = first.end()
                body = body[:end] + "\n\n" + marker + "\n\n" + body[end:].lstrip("\r\n")
            else:
                body = body.rstrip() + "\n\n" + marker + "\n"
        self._check_public_body(body)
        if row.get("worker") or row.get("author") or kind == "review":
            workspace = Path(self.box).resolve().parent if self.box else Path.cwd()
            repo = Path(target.path(workspace))
            with contextlib.chdir(repo) if (repo / ".git").exists() else contextlib.nullcontext():
                errors = body_lint.check_comment(body, "review" if kind == "review" else "handoff")
            if errors:
                raise ValueError("；".join(errors))
        if kind == "review":
            if self._pr_view(n).get("headRefOid") != row["head"]:
                raise StaleVerificationError(f"PR #{n} 審查對象已變更")
            return self._gh("pr", "review", str(n), "-R", self.repo, "--comment", "--body-file", "-",
                            stdin=body, author=row.get("author"))[1]
        _, out = self._gh(kind, "comment", str(n), "-R", self.repo, "--body-file", "-", stdin=body,
                          author=row.get("author"))
        url = out.strip().splitlines()[-1] if out.strip() else ""
        if self.box and kind == "issue":
            self._remember_comment(n, body, row.get("author") or self.gh_user, url)
        return url

    def add_label(self, issue, label):
        return self._record("add", issue, label)

    def _add_label(self, issue, label):
        if label not in report.STATUS_LABELS:
            self._add(issue, label, ())
            return ""
        if label in report.LEGACY_LABELS:
            raise ValueError(f"{label} 已移除，不得再套用；請改用 {'／'.join(report.ESCALATION_LABELS)}")
        self.invalidate_issue(issue)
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
            raise RequestError(f"gh issue edit 失敗：{self._brief(out)}")
        rc, out = self._gh("label", "create", label, "-R", self.repo, "--color", LABEL_COLOR, check=False)
        if rc != 0 and "already exists" not in out.lower():
            raise RequestError(f"gh label create 失敗：{self._brief(out)}")
        self._gh(*args)

    def labels(self, issue):
        return [label["name"] for label in self._issue(issue, fresh=self._defer_retry)["labels"]]

    def has_label(self, issue, label):
        names = self.labels(issue)
        return label in names or (label == "needs-decision" and any(n in report.LEGACY_LABELS for n in names))

    def has_comment(self, issue, task_hash):
        def matches(records):
            return any(_is_escalation(r["body"], task_hash) for r in _current_round(self, issue, records))

        try:
            records = recorded_comments(self, issue)
        except GhError as exc:
            if transient(exc) and matches(list(self._pending_comments(issue))):
                return True
            raise
        return matches(records)

    def escalation_comment_url(self, issue, task_hash):
        self.flush()
        out = self._gh("issue", "view", str(issue), "-R", self.repo, "--json", "comments",
                       "--jq", "[.comments[] | {author: .author.login, body: .body, url: .url}]")[1]
        data = _parse_json(out or "[]", "gh issue view")
        recs = [{"author": str(c.get("author") or ""), "body": str(c.get("body") or ""), "url": str(c.get("url") or "")}
                for c in data if isinstance(c, dict)] if isinstance(data, list) else []
        hits = [r["url"] for r in _current_round(self, issue, recs) if _is_escalation(r["body"], task_hash)]
        return hits[-1] if hits else ""

    def remove_label(self, issue, label):
        self._record("remove", issue, label)

    def record_decision(self, issue, decision):
        kind = decision.get("kind")
        if kind not in LEAD_DECIDES:
            raise ValueError(f"lead 無權做 {kind!r} 類決定，必須上報")
        summary = decision.get("summary", "")
        did = decision.get("id") or f"i{issue}-{kind}-" + hashlib.sha256(summary.encode("utf-8")).hexdigest()[:6]
        if self.box and any(r["author"] == self.gh_user and decisions.marker(did) in r["body"]
                            for r in recorded_comments(self, issue)):
            return ""
        body = (f"結論：{summary}\n\nlead 決定（{time.strftime('%Y-%m-%d')}）\n\n決定：{summary}\n"
                f"依據：{self.issue_url(issue)}\n\n{decisions.marker(did)}\n")
        return send_generated(self, issue, body)

    def record_owner_decision(self, issue, text):
        text = (text or "").strip()
        if not text:
            raise ValueError("--decision 需要決定內容")
        errs = report._scan(text)
        if errs:
            raise ValueError("決定內容未通過檢查：" + "；".join(sorted(set(errs))))
        did = "owner-" + hashlib.sha256(text.encode("utf-8")).hexdigest()[:10]
        mark = decisions.marker(did)
        if any(r["author"] == self.gh_user and mark in r["body"] for r in recorded_comments(self, issue)):
            return False
        body = decisions.forwarded_comment("owner", text, time.strftime("%Y-%m-%d"), self.issue_url(issue))
        send_generated(self, issue, body)
        return True

    def _remember_comment(self, issue, body, author, url):
        path = self._cache_path(self._issue_args(issue))
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except ValueError:
            print(f"issue #{issue} 留言快取損毀，無法更新", file=sys.stderr)
            return
        if isinstance(data, dict) and isinstance(data.get("comments"), list):
            data["comments"].append(dict(author=dict(login=author), body=body, url=url))
            self._save_cache(path, json.dumps(data, ensure_ascii=False))

    def issue_comments(self, issue, fresh=False):
        return [str(c.get("body") or "") for c in self._issue(issue, fresh)["comments"]]

    def issue_comment_records(self, issue, fresh=False):
        return [{"author": str((c.get("author") or {}).get("login") or ""), "body": str(c.get("body") or ""),
                 **{key: str(c[key]) for key in ("url", "createdAt") if c.get(key)}}
                for c in self._issue(issue, fresh)["comments"]]

    def _issue_prs(self, issue):
        return [p for p in self._branch_prs(issue) if p.get("number") not in self.ignore_prs]

    def ignored_on_branch(self, issue):
        return {p.get("number") for p in self._branch_prs(issue)} & set(self.ignore_prs)

    def completion_record(self, issue, lead):
        for record in self.issue_comment_records(issue, fresh=True):
            if record["author"] != lead:
                continue
            body = record["body"]
            block = handoff.parse(body)
            if (block and not handoff.validate(block) and block["issue"] == issue
                    and block["role"] == "supervisor" and block["phase"] == "report" and block["status"] == "ok"):
                return True
            notice = re.match(rf"結論：lead 放棄 issue #{issue}（[^\n]+）\n\n原因：(.+?)\n\n接著整組關閉 issue team：",
                              body, re.DOTALL)
            if notice and notice[1].strip() and abandon_marker(notice[1]) in body[notice.end():].splitlines():
                return True
        return False

    def first_dispatch_error(self, ws, issue, require_dispatch=False, ignore=()):
        state = round_restart.read_state(self.box, issue)
        created = state.get("created_branch") == self.branch
        comments = self.issue_comments(issue, fresh=True)
        known = set()
        for comment in comments:
            block = handoff.parse(comment)
            if block and not handoff.validate(block) and block.get("issue") == issue:
                known.add(block.get("pr"))
        prs = self._branch_prs(None)
        hint = f"分支 {self.branch} 已被使用，請更換 --slug"
        if prs:
            ignored = ignored_prs(comments) | set(ignore)
            prs = [p for p in prs if p["state"] != "CLOSED" or p["number"] not in ignored]
            if not prs:
                if known or created or not require_dispatch:
                    return
                for number in ignore:
                    self.record_ignore_pr(issue, number)
                return "請先使用 coordinator.py dispatch 派工"
            try:
                current = self._current_pr(issue, prs)
            except MergeError:
                current = None
            if (created and current and current["state"] == "OPEN"
                    and re.search(rf"(?i)\b(?:Closes|Fixes|Resolves)\s+#{issue}\b", current.get("body") or "")):
                return
            rounds = state.get("rounds")
            records = list(rounds.values()) if isinstance(rounds, dict) else []
            records.append(state.get("pending_sync"))
            if current and (current["number"] in known or any(
                    isinstance(record, dict) and record.get("pr") == current["number"] for record in records)):
                return
            return hint + "（PR " + "、".join(f"#{p['number']}" for p in prs) + "），已關閉未合併可先用 --ignore-pr"
        if created:
            return
        missing_dispatch = "請先使用 coordinator.py dispatch 派工" if require_dispatch else None
        if known:
            path = Path(ws) / "worktree" / str(issue) / self.branch.split("-", 1)[1]
            return None if (path / ".git").exists() else missing_dispatch
        src = target.path(ws)
        if not os.path.exists(os.path.join(src, ".git")):
            return missing_dispatch
        ref = f"refs/heads/{self.branch}"
        for args, missing in ((["show-ref", "--verify", "--quiet", ref], 1),
                              (["ls-remote", "--exit-code", "--heads", "origin", ref], 2)):
            try:
                result = subprocess.run(["git", *args], cwd=src, capture_output=True, timeout=30,
                                        env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
            except (OSError, subprocess.TimeoutExpired):
                return f"無法檢查分支 {self.branch}（git {args[0]}）"
            if result.returncode == 0:
                return hint
            if result.returncode != missing:
                return f"無法檢查分支 {self.branch}（git {args[0]} 結束碼 {result.returncode}）"
        return missing_dispatch

    def _branch_prs(self, issue, cached=False):
        head = ["--head", self.branch] if self.branch else []
        args = ("pr", "list", "-R", self.repo, "--state", "all", "--limit", "100", *head,
                "--json", "number,state,body,headRefOid,headRefName")
        out = self._cached(*args, fallback=None)[0] if cached else self._gh(*args)[1]
        pat = re.compile(rf"(?:Closes|Fixes|Resolves|Refs)\s+#{issue}\b", re.I)
        hits = [p for p in _parse_json(out or "[]", "gh pr list") if issue is None or pat.search(p.get("body") or "")]
        if self.branch:
            hits = [p for p in hits if p.get("headRefName") == self.branch]
        return hits

    def open_return_pr(self, issue):
        endpoint = f"repos/{self.repo}/pulls?state=open&per_page=100"
        out = self._gh("api", endpoint, "--paginate", "--slurp")[1]
        pages = json.loads(out)
        if not isinstance(pages, list) or not pages or not all(isinstance(page, list) for page in pages):
            raise RequestError("無法確認開啟中的 PR 分頁")
        match = None
        for page in pages:
            for row in page:
                if row["state"] in ("closed", "merged"):
                    continue
                number = row["number"]
                branch = row["head"]["ref"]
                sha = row["head"]["sha"]
                if (row["state"] != "open" or type(number) is not int or number <= 0
                        or not isinstance(branch, str) or not branch.strip()
                        or not isinstance(sha, str) or not _FULL_SHA.fullmatch(sha)):
                    raise RequestError("無法確認開啟中的 PR 編號、分支或 head")
                if not re.fullmatch(rf"[^/]+/{issue}-.+", branch):
                    continue
                if match:
                    raise MergeError(f"issue #{issue} 有多個開啟中的 PR，無法確認退回對象")
                match = {"number": number, "state": "OPEN", "headRefOid": sha}
        return match

    def pr_state(self, issue):
        hits = [p for p in self._branch_prs(issue, cached=True) if p.get("number") not in self.ignore_prs]
        return self._current_pr(issue, hits)

    @staticmethod
    def _current_pr(issue, hits):
        if not hits:
            return None
        live = [p for p in hits if p.get("state") != "CLOSED"]
        if len(live) > 1:
            raise MergeError(f"issue #{issue} 同時有 {len(live)} 個未關閉的 PR，無法判定續跑位置")
        return live[0] if live else max(hits, key=lambda p: p["number"])

    def record_ignore_pr(self, issue, n):
        _, out = self._gh("pr", "view", str(n), "-R", self.repo, "--json", "state")
        state = _parse_json(out, "gh pr view").get("state")
        if state != "CLOSED":
            raise RequestError(f"PR #{n} 狀態為 {state}，只能放棄已關閉未合併的 PR")
        if n in ignored_prs(self._recorded_bodies(issue)):
            return
        body = (f"lead 放棄舊 PR #{n}（已關閉未合併）：續跑偵測與合併不再把它當成本次工作；新一輪改用下一個分支（`-r<k>`）重做，不重用遠端仍保留舊提交的同名分支。\n\n"
                + IGNORE_MARKER.format(n=n) + "\n")
        self._notice(issue, body)

    def _notice(self, issue, text):
        source = self.issue_url(issue)

        def recover(error):
            print(f"#{issue} 紀錄原文（未上 forge）：{herdr_drive.redact(text)}；檢查結果：{error}", file=sys.stderr)
            lines = text.splitlines()
            return (f"結論：{lines[0]}\n\n詳細內容未通過格式檢查，請查閱 lead 本機紀錄。\n\n"
                    f"{lines[-1]}\n\n依據：{source}\n")

        return send_generated(self, issue, f"結論：{text.rstrip()}\n\n依據：{source}\n", recover=recover)

    def record_abandon(self, issue, reason, pr):
        marker = abandon_marker(reason)
        if any(marker in c for c in self._recorded_bodies(issue)):
            return False
        what = f"對應的 PR #{pr} 已關閉未合併" if pr else "尚無 PR"
        self._notice(issue, f"lead 放棄 issue #{issue}（{what}）\n\n原因：{reason}\n\n"
                            "接著整組關閉 issue team：關閉非 lead 的 agent 與 pane、清理 worktree、信任記錄與位置表；遠端分支與舊 PR 不動。\n\n"
                            + marker + "\n")
        return True

    def record_skip_issue_lint(self, issue, reason):
        marker = skip_lint_marker(reason)
        if any(marker in c for c in self._recorded_bodies(issue)):
            return False
        self._notice(issue, f"lead 略過本 issue 的格式檢查（--skip-issue-lint）\n\n原因：{reason}\n\n"
                            "只略過 body_lint 的 issue 格式檢查；Test seams 檢查（research 類除外）仍適用。\n\n" + marker + "\n")
        return True

    def record_lint_exempt(self, issue, since):
        marker = lint_exempt_marker(since)
        if any(marker in c for c in self._recorded_bodies(issue)):
            return False
        self._notice(issue, f"lead 對本 issue 豁免 Test seams 與格式檢查：編號 #{issue} 小於 issue_lint_since（{since}，由 init 設定），視為既有 issue。\n\n"
                            "新 issue（編號大於或等於門檻）照常檢查；門檻只能由 init 寫入，agent 不得修改。\n\n" + marker + "\n")
        return True

    def record_same_vendor(self, issue, reason, warnings):
        marker = same_vendor_marker(reason)
        if any(marker in c for c in self._recorded_bodies(issue)):
            return False
        lines = "\n".join(f"- {w}" for w in warnings)
        self._notice(issue, "⚠ 警告：本 issue 的角色未依預設分離廠牌（[roles] allow_same_vendor，使用者經 init 於終端機確認）。\n\n"
                            f"原因：{reason}\n\n{lines}\n\n廠牌分離是預設，agent 不得自行設定此例外。\n\n"
                            + marker + "\n")
        return True

    def record_role_switch(self, issue, rows):
        marker = role_switch_marker(rows[0]["time"])
        if any(marker in c for c in self._recorded_bodies(issue)):
            return False

        def names(value):
            return "、".join(value) if isinstance(value, list) else value

        lines = "\n".join(f"- {row['role']}：{names(row['old'])} → {names(row['new'])}" for row in rows)
        quota = "、".join(f"{kind} {'未知' if left is None else f'{left}%'}" for kind, left in rows[0]["quota"].items())
        self._notice(issue, f"本 issue 的角色已自動換人，不需要操作。\n\n{lines}\n\n原因：{rows[0]['reason']}\n\n"
                            f"當時每週剩餘：{quota}\n\n" + marker + "\n")
        return True

    def _find_pr(self, issue):
        hits = [p for p in self._issue_prs(issue) if p.get("state") != "CLOSED"]
        if len(hits) != 1:
            raise MergeError(f"找不到唯一對應 issue #{issue} 的 PR（符合 {len(hits)} 個）")
        return hits[0]

    def pr_binding(self, pr):
        self.flush()
        info = self._pr_view(pr)
        sha = str(info.get("headRefOid") or "")
        if not _FULL_SHA.fullmatch(sha):
            raise RequestError(f"PR #{pr} 取不到完整的 head SHA")
        return {"repo": self.repo, "pr": int(info.get("number") or pr), "base": str(info.get("baseRefName") or ""),
                "head_sha": sha, "head_ref": str(info.get("headRefName") or "")}

    def _pr_view(self, n, check=True):
        rc, out = self._gh("pr", "view", str(n), "-R", self.repo, "--json",
                           "number,state,baseRefName,headRefOid,headRefName", check=check)
        return _parse_json(out, "gh pr view") if rc == 0 and "{" in out else {}

    @staticmethod
    def _drift(binding, info):
        out = []
        if info.get("baseRefName") != binding["base"]:
            out.append(f"base {binding['base']} → {info.get('baseRefName') or '未知'}")
        if info.get("headRefOid") != binding["head_sha"]:
            out.append(f"head {binding['head_sha'][:12]} → {str(info.get('headRefOid') or '未知')[:12]}")
        return out

    def _issue_state(self, issue):
        rc, out = self._gh("issue", "view", str(issue), "-R", self.repo, "--json", "state", check=False)
        try:
            data = _parse_json(out, "gh issue view") if rc == 0 else {}
        except GhError:
            return ""
        return str(data.get("state") or "") if isinstance(data, dict) else ""

    def _ensure_issue_closed(self, issue, pr):
        for operation in tuple(self.github_waits):
            if operation and operation[1][:3] == ("pr", "merge", str(pr)):
                del self.github_waits[operation]
        resume_call(self, self._close_issue, issue, pr)

    def _close_issue(self, issue, pr):
        st = self._issue_state(issue)
        if st == "CLOSED":
            return
        if st == "OPEN":
            marker = f"<!-- herdr-tracks:merged-pr:{pr} -->"
            self.flush()
            records = self.issue_comment_records(issue, fresh=True)
            if not any(r["author"] == self.gh_user and marker in r["body"] for r in records):
                body = (f"結論：PR #{pr} 已以 merge commit 合併，lead 將關閉本 issue。\n\n"
                        f"依據：https://github.com/{self.repo}/pull/{pr}\n\n{marker}\n")
                previous = self.require_delivery
                self.require_delivery = True
                try:
                    delivered = send_generated(self, issue, body)
                finally:
                    self.require_delivery = previous
                if not delivered and self.box:
                    raise RequestError(f"PR #{pr} 已合併，尚未確認 issue #{issue} 的合併通知已送出")
            self._gh("issue", "close", str(issue), "-R", self.repo, check=False)
            st = self._issue_state(issue)
            if st == "CLOSED":
                return
        raise RequestError(f"PR #{pr} 已合併，但 issue #{issue} 仍未關閉（狀態 {st or '讀不到'}）；請人工確認並關閉")

    def _merge_status(self, n, base):
        owner, _, name = self.repo.partition("/")
        rc, out = self._gh("api", "graphql", "-f", "query=" + _STATUS_QUERY, "-f", f"owner={owner}", "-f", f"name={name}",
                           "-F", f"number={n}", "-f", f"base={base}", check=False)
        try:
            data = json.loads(out) if rc == 0 else None
        except ValueError:
            return None
        repo = (data.get("data") or {}).get("repository") if isinstance(data, dict) else None
        pr = repo.get("pullRequest") if isinstance(repo, dict) else None
        if not isinstance(pr, dict) or not pr.get("state"):
            return None
        entry = pr.get("mergeQueueEntry")
        events = (pr.get("timelineItems") or {}).get("nodes") or []
        return {"id": pr.get("id"), "state": pr.get("state"), "head": pr.get("headRefOid"),
                "reason": (events[-1] or {}).get("reason") if events else None,
                "mergeable": pr.get("mergeable"), "merge_state": pr.get("mergeStateStatus"),
                "entry": (entry.get("state") or "QUEUED") if isinstance(entry, dict) else None,
                "queue": isinstance(repo.get("mergeQueue"), dict)}

    def _settled_status(self, n, base, rereads=UNKNOWN_REREADS):
        st = self._merge_status(n, base)
        while rereads > 0 and st and st["state"] == "OPEN" and st["mergeable"] == "UNKNOWN":
            rereads -= 1
            self._sleep(self.poll_s)
            st = self._merge_status(n, base)
        return st

    def _queue_tests(self, st):
        return bool(st and st["queue"]) and getattr(self, "queue_runs_tests", False) is True

    def _behind_allowed(self, n, base, sha):
        if getattr(self, "queue_runs_tests", False) is not True:
            return False
        st = self._settled_status(n, base)
        return (self._queue_tests(st) and st["state"] == "OPEN" and st["head"] == sha
                and st["mergeable"] == "MERGEABLE" and not self._conflict(n, base, st))

    def _conflict(self, n, base, st):
        if not st or st["state"] != "OPEN":
            return None
        behind_only = st["merge_state"] == "BEHIND" and self._queue_tests(st)
        if st["mergeable"] in NEEDS_UPDATE_MERGEABLE or (st["merge_state"] in NEEDS_UPDATE_STATES and not behind_only):
            return MergeConflictError(n, base, f"PR #{n} 與 {base} 衝突或落後（mergeable={st['mergeable'] or '未知'}、"
                                               f"mergeStateStatus={st['merge_state'] or '未知'}），不合併、不等待；"
                                               f"需要以 merge commit 合併 origin/{base}、解衝突後 push，再重新驗收")
        return None

    def require_current_base(self, n, base, sha, queue=None, *, retry_transient=False):
        reason = "merge queue 未宣告會執行測試，須先同步並重新驗收" if queue else "須先同步並重新驗收"
        path = f"repos/{self.repo}/compare/{quote(base, safe='')}...{sha}"
        try:
            comparison = json.loads(self.gh("api", path))
        except (GhError, ValueError) as exc:
            if retry_transient and transient(exc):
                raise
            raise_converted(self, exc, MergeError(f"PR #{n} 無法查詢或解析目標分支 {base} 的比較結果，不合併。{reason}"))
        behind = comparison.get("behind_by") if isinstance(comparison, dict) else None
        if type(behind) is not int or behind < 0:
            raise MergeError(f"PR #{n} 與目標分支 {base} 的比較缺少有效的 behind_by，不合併。{reason}")
        if behind and not (queue is None and self._behind_allowed(n, base, sha)):
            raise StaleBaseError(n, base, f"PR #{n} 落後目標分支 {base} 共 {behind} 筆提交，{reason}")

    def update_branch(self, stale, head):
        n = stale.pr
        try:
            self.gh("api", "-X", "PUT", f"repos/{self.repo}/pulls/{n}/update-branch",
                    "-f", f"expected_head_sha={head}")
        except GhError as exc:
            if "HTTP 409" in str(exc) or "conflict" in str(exc).lower():
                raise MergeConflictError(n, stale.base, str(exc)) from exc
            raise

    def wait_for_updated_head(self, n, head):
        for _ in range(10):
            synced = self.pr_binding(n)["head_sha"]
            if synced != head:
                return synced
            self._sleep(self.poll_s)
        raise MergeError(f"PR #{n} 同步後仍未取得新的 head")

    def _enqueue(self, n, base, pid, sha):
        rc, out = self._gh("api", "graphql", "-f", "query=" + _ENQUEUE_MUTATION, "-f", f"id={pid}", "-f", f"sha={sha}",
                           check=False)
        try:
            data = json.loads(out[out.index("{"):out.rindex("}") + 1]) if out and "{" in out and "}" in out else {}
        except ValueError:
            data = {}
        data = data if isinstance(data, dict) else {}
        entry = ((data.get("data") or {}).get("enqueuePullRequest") or {}).get("mergeQueueEntry")
        if rc == 0 and isinstance(entry, dict):
            return
        errs = [str(e.get("message")) for e in data.get("errors") or [] if isinstance(e, dict) and e.get("message")]
        conflict = self._conflict(n, base, self._merge_status(n, base))
        if conflict:
            raise conflict
        why = self._brief("；".join(errs) or out) or f"結束碼 {rc}"
        raise MergeError(f"PR #{n} 下 gh pr merge 後沒有排入 merge queue，以 GraphQL enqueuePullRequest 排入也失敗：{why}；未合併")

    def _confirm_queued(self, n, base, sha, st):
        if not st or st["state"] != "OPEN":
            return False, 0
        conflict = self._conflict(n, base, st)
        if conflict:
            raise conflict
        if st["entry"]:
            return True, 0
        if st["queue"] and st["id"]:
            self._enqueue(n, base, st["id"], sha)
            return True, 1
        return False, 0

    @staticmethod
    def _release_when_queued(st, release):
        if release and st and st["state"] == "OPEN" and st["entry"] and st["entry"] != "UNMERGEABLE":
            release()
            return None
        return release

    def _watch_queue(self, n, base, st, queued, grace, sha):
        if not st or st["state"] != "OPEN":
            return queued, grace, None
        entry = st["entry"]
        if entry and entry != "UNMERGEABLE":
            return True, 0, None
        if not entry and grace:
            return queued, grace - 1, None
        conflict = self._conflict(n, base, st)
        if conflict:
            raise conflict
        if queued and not entry:
            merged = target_merge(self.repo, base, sha, lambda path: self._gh("api", path, check=False))
            if merged:
                return queued, grace, merged
        if queued or entry == "UNMERGEABLE":
            reason = f"，移出原因 {st['reason']}" if st.get("reason") else ""
            raise MergeError(f"PR #{n} 已被移出 merge queue（PR 仍為 OPEN，queue 項目 {entry or '已消失'}{reason}），未合併；"
                             "請查看 merge queue 的檢查結果後決定重新排入或修正")
        return queued, grace, None

    def _require_checks(self, n):
        deadline = self._clock() + self.merge_timeout
        while True:
            pending = self._checks_pending(n)
            if not pending:
                return
            if self._clock() >= deadline:
                raise ChecksPendingError(f"PR #{n} 的必要 CI 在 {self.merge_timeout} 秒內仍未跑完（{'、'.join(pending)}），不合併")
            self._sleep(self.poll_s)

    def _checks_pending(self, n):
        rc, out = self._gh("pr", "checks", str(n), "-R", self.repo, "--required", "--json", "name,bucket", check=False)
        text = (out or "").strip()
        try:
            items = _parse_json(text, "gh pr checks")
        except GhError:
            items = None
        if not isinstance(items, list) or not all(isinstance(c, dict) for c in items):
            raise MergeError(f"PR #{n} 讀不到必要 CI 的結果（結束碼 {rc}）：{self._scrub(text)[:200]}；不合併")
        bad = [f"{c.get('name') or '?'}={c.get('bucket') or '?'}" for c in items
               if c.get("bucket") not in ("pass", "skipping", "pending")]
        if bad:
            raise MergeError(f"PR #{n} 的必要 CI 未全部通過（{'、'.join(bad)}），不合併")
        return [f"{c.get('name') or '?'}=pending" for c in items if c.get("bucket") == "pending"]

    def merge(self, issue, binding=None):
        self.flush()
        queue_runs_tests = getattr(self, "queue_runs_tests", False)
        if type(queue_runs_tests) is not bool:
            raise MergeError("[merge] queue_runs_tests 設定錯誤，只接受布林值")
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
        if info.get("state") == "MERGED" and not self._drift(binding, info):
            self._ensure_issue_closed(issue, n)
            return {"pr": n, "head_sha": binding["head_sha"][:12]}
        if info.get("state") != "OPEN":
            raise MergeError(f"PR #{n} 狀態為 {info.get('state') or '未知'}，不是可合併的開啟狀態")
        if info.get("baseRefName") == "main" and str(info.get("headRefName") or "").startswith("milestone/"):
            raise MergeError(f"PR #{n} 是 milestone → main 的發布，須人類核准後由人合併，agent 不合併")
        drift = self._drift(binding, info)
        if drift:
            raise StaleVerificationError(f"PR #{n} 在驗收後變動（{'；'.join(drift)}）")
        st = self._settled_status(n, binding["base"])
        conflict = self._conflict(n, binding["base"], st)
        if conflict:
            raise conflict
        self._require_checks(n)
        sha = binding["head_sha"]
        queue = bool(st and st["queue"])
        if not (queue and queue_runs_tests):
            self.require_current_base(n, binding["base"], sha, queue)
        rc, out = self._gh("pr", "merge", str(n), "-R", self.repo, "--merge", "--match-head-commit", sha, check=False)
        if rc != 0:
            drift = self._drift(binding, self._pr_view(n, check=False))
            if drift:
                raise StaleVerificationError(f"PR #{n} 在驗收後變動（{'；'.join(drift)}）")
        st = self._merge_status(n, binding["base"])
        if rc != 0 and not (st and (st["state"] == "MERGED" or st["entry"] or _QUEUE_MSG.search(out or ""))):
            conflict = self._conflict(n, binding["base"], st)
            if conflict:
                raise conflict
            raise MergeError(f"PR #{n} 合併指令被拒：{self._brief(out)}")
        queued, grace = self._confirm_queued(n, binding["base"], sha, st)
        release = getattr(self, "release_final", None) if queue_runs_tests else None
        release = self._release_when_queued(st, release)
        deadline = self._clock() + self.merge_timeout
        while True:
            info = self._pr_view(n, check=False)
            state = info.get("state")
            if state == "MERGED":
                if info.get("headRefOid") != sha:
                    raise MergeError(f"PR #{n} 已合併，但合併的 head {str(info.get('headRefOid'))[:12]} 不是驗收的 {sha[:12]}；需要人工確認")
                self._ensure_issue_closed(issue, n)
                return {"pr": n, "head_sha": sha[:12]}
            if state == "CLOSED":
                raise ClosedUnmergedError(n, f"PR #{n} 已關閉但未合併（可能被移出 merge queue）")
            drift = self._drift(binding, info) if state == "OPEN" else []
            if drift:
                raise StaleVerificationError(f"PR #{n} 排入 merge queue 後變動（{'；'.join(drift)}）")
            if state == "OPEN":
                st = self._merge_status(n, binding["base"])
                try:
                    queued, grace, merged = self._watch_queue(n, binding["base"], st, queued, grace, sha)
                except (MergeError, AccountError):
                    raise
                except GhError:
                    if self._clock() >= deadline:
                        raise
                    self._sleep(self.poll_s)
                    continue
                if merged:
                    self._ensure_issue_closed(issue, n)
                    return {"pr": n, "head_sha": sha[:12], "merge_sha": merged}
                if st and st["state"] == "OPEN" and st["entry"]:
                    deadline = self._clock() + self.merge_timeout
                release = self._release_when_queued(st, release)
            if self._clock() >= deadline:
                raise MergeError(f"PR #{n} 等待合併逾時（{self.merge_timeout} 秒仍為 {state or '未知'}）")
            self._sleep(self.poll_s)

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
