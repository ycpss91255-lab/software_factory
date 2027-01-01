import datetime
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import expand  # noqa: E402
import handoff  # noqa: E402
import report  # noqa: E402

READ_VERBS = (("issue", "view"), ("pr", "view"), ("issue", "list"))
FINISHED_PR = ("MERGED", "CLOSED")
LEAD_MESSAGE = re.compile(
    r"(?:結論：)?lead 訊息（\d{4}-\d{2}-\d{2}）：([\w-]+)\n\n收件者：[^\n]+（session message 只帶本留言連結）\n\n(?=\S)"
)


class ForgeWriteRefused(RuntimeError):
    pass


def _posted_at(comment):
    try:
        return datetime.datetime.fromisoformat(str(comment.get("createdAt") or "").replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _final_handoff(block, issue):
    return not handoff.validate(block) and handoff.is_final(block) and block["issue"] == issue


def classify(snapshot, issue, trusted, pr_state=None, pr_head=None, current_branch=None):
    trusted = set(trusted or ())
    final, url = None, None
    text = ""
    candidates = ()
    notice, tested = None, False
    for c in snapshot.get("comments") or []:
        author = ((c.get("author") or {}).get("login")) if isinstance(c, dict) else None
        if author not in trusted:
            continue
        body = c.get("body") or ""
        held = report.activation_blockers(body)
        if held is not None:
            notice, tested = (held, c.get("url")), False
            continue
        tested = tested or report.has_activation_result(body)
        message = LEAD_MESSAGE.match(body)
        if message:
            if message[1] in report.ESCALATION_LABELS and report.comment_issue(c.get("url")) == issue:
                candidates = (message[1],)
                url = c["url"]
                text = body[message.end():]
            continue
        b = handoff.parse(body)
        if not b or handoff.validate(b) or b.get("issue") != issue:
            continue
        blocked_report = b["phase"] == "report" and b["status"] == "blocked" and b["role"] == "supervisor"
        candidates = report.ESCALATION_LABELS if blocked_report else ()
        text = handoff.before_block(body, handoff.blocks(body)[-1])
        url = c.get("url") or url
        if _final_handoff(b, issue):
            final = (b, c.get("url"), _posted_at(c))
    out = {"kind": None, "handoff_url": url, "pr": None, "pr_state": None, "final_at": final[2] if final else None}
    names = [report.canonical_label(str((x or {}).get("name") or "")) for x in snapshot.get("labels") or []]
    closed = str(snapshot.get("state") or "").upper() == "CLOSED"
    waiting = None
    if (notice or report.ACTIVATION_LABEL in names) and not (closed and tested):
        waiting = {"kind": "waiting", "blockers": notice[0] if notice else [], "closed_untested": closed}
    if final and current_branch and final[0]["pr"] is not None and not closed:
        try:
            head = pr_head(final[0]["pr"]) if pr_head else None
        except Exception:  # noqa: BLE001
            head = None
        if head != current_branch:
            final = None
    if final:
        block, furl, _ = final
        out.update(handoff_url=furl or url, pr=block["pr"])
        if (closed and not waiting) or block["pr"] is None:
            out["kind"] = "done"
            return out
        try:
            ps = pr_state(block["pr"]) if pr_state else None
        except Exception:  # noqa: BLE001
            ps = None
        out["pr_state"] = ps
        if ps == "MERGED" and waiting:
            out.update(waiting, released=True)
            return out
        if ps in FINISHED_PR:
            out["kind"] = "done"
            return out
    if candidates:
        out["handoff_url"] = url
    for label in candidates:
        if label in names:
            out.update(kind=label, text=text)
            return out
    if waiting:
        out.update(waiting, handoff_url=notice[1] if notice else url, released=False)
    elif notice:
        out.update(kind="done", handoff_url=notice[1], released=False)
    return out


class GitHubForge:
    def __init__(self, repo, gh, trusted):
        self.repo, self._gh, self.trusted = repo, gh, set(trusted)

    def _read(self, *args):
        if tuple(args[:2]) not in READ_VERBS:
            raise ForgeWriteRefused(f"forge 讀取層只讀，拒絕 gh {' '.join(map(str, args[:2]))}")
        return self._gh(*args)

    def snapshot(self, issue):
        out = self._read("issue", "view", str(issue), "-R", self.repo, "--json", "state,labels,comments")
        data = json.loads(out or "{}")
        if not isinstance(data, dict):
            raise ValueError(f"issue #{issue} 的 forge 輸出不是物件")
        return data

    def issues(self, limit=1000):
        out = self._read("issue", "list", "-R", self.repo, "--state", "all", "--limit", str(limit),
                         "--json", "number,state,title,body,comments")
        data = json.loads(out or "[]")
        if not isinstance(data, list):
            raise ValueError("issue list 的 forge 輸出不是陣列")
        return data

    def pr_state(self, pr):
        out = self._read("pr", "view", str(pr), "-R", self.repo, "--json", "state")
        return str((json.loads(out or "{}") or {}).get("state") or "").upper() or None

    def pr_head(self, pr):
        out = self._read("pr", "view", str(pr), "-R", self.repo, "--json", "headRefName")
        return str((json.loads(out or "{}") or {}).get("headRefName") or "") or None

    def with_blockers(self, status, issue):
        if status["kind"] == "waiting":
            try:
                status["blockers"] = expand.open_blockers(self._read, self.repo, int(issue))
            except Exception as exc:  # noqa: BLE001
                print(f"警告：讀不到 #{issue} 目前的阻擋項，沿用留言記錄（{type(exc).__name__}）", file=sys.stderr)
        return status

    def status(self, issue, current_branch=None):
        return self.with_blockers(classify(self.snapshot(issue), int(issue), self.trusted, pr_state=self.pr_state,
                                           pr_head=self.pr_head, current_branch=current_branch), issue)

    __call__ = status


def reader(cfg, gh=None):
    f = (cfg or {}).get("forge") or {}
    kind = f.get("type") or "github"
    repo = f.get("repo")
    import roles
    lead = roles.resolve_accounts(cfg).get("lead")
    if not repo or not lead:
        raise ValueError("設定缺少 forge.repo 或 lead 帳號，無法讀取 forge 狀態")
    if kind == "github":
        if gh is None:
            import lead_io
            gh = lead_io.LeadIO(repo, lead).gh
        return GitHubForge(repo, gh, {lead})
    if kind == "gitlab":
        raise NotImplementedError("forge gitlab 尚未實作")
    raise ValueError(f"不支援的 forge 類型：{kind!r}")
