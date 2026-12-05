"""從 forge 唯讀判定 issue 狀態（#371）：forge（GitHub／GitLab）的交接留言與狀態標籤是唯一來源。

lead 完成或上報只寫 forge（最終交接留言、上報留言與狀態標籤），不回傳給 coordinator；
coordinator 的狀態表、status --refresh、看板與整組關閉都經這裡讀 forge。

- classify(snapshot, issue, trusted, pr_state)：純函式，把一份快照判讀成 {kind, handoff_url, pr, pr_state}。
  kind：done（信任帳號的最終交接留言 phase=report、status=ok，且 issue 已關閉、對應 PR 已合併或關閉、或沒有 PR），
  上報標籤（report.ESCALATION_LABELS，舊標籤轉成 needs-decision），或 None（forge 上沒有結論）。
  只採信 trusted 帳號（lead）留下的交接區塊：別人貼的「完成」留言不能讓 coordinator 關閉 issue team。
- GitHubForge：以注入的帳號限定 gh(*args)->str（lead_io.LeadIO.gh）讀取；_read 只放行 issue view、pr view、issue list（#377 lookup），
  其餘一律丟 ForgeWriteRefused（唯讀）。
- reader(cfg)：依 [forge] type 選實作；gitlab 尚未實作（NotImplementedError），新增 forge 只要在這裡加一個類別。
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import handoff  # noqa: E402
import report  # noqa: E402

READ_VERBS = (("issue", "view"), ("pr", "view"), ("issue", "list"))
FINISHED_PR = ("MERGED", "CLOSED")


class ForgeWriteRefused(RuntimeError):
    """forge 讀取層只讀：寫入類指令被拒。"""


def _final_handoff(block, issue):
    return not handoff.validate(block) and handoff.is_final(block) and block["issue"] == issue


def classify(snapshot, issue, trusted, pr_state=None):
    """快照 {state, labels[{name}], comments[{author{login}, body, url}]} → {kind, handoff_url, pr, pr_state}。
    pr_state(pr)->str：issue 未關閉時查最終交接留言所指 PR 的狀態；沒給或查不到就不判定完成。"""
    trusted = set(trusted or ())
    final, url = None, None
    for c in snapshot.get("comments") or []:
        author = ((c.get("author") or {}).get("login")) if isinstance(c, dict) else None
        if author not in trusted:
            continue
        b = handoff.parse(c.get("body") or "")
        if not b or handoff.validate(b) or b.get("issue") != issue:
            continue
        url = c.get("url") or url
        if _final_handoff(b, issue):
            final = (b, c.get("url"))
    out = {"kind": None, "handoff_url": url, "pr": None, "pr_state": None}
    if final:
        block, furl = final
        out.update(handoff_url=furl or url, pr=block["pr"])
        if str(snapshot.get("state") or "").upper() == "CLOSED" or block["pr"] is None:
            out["kind"] = "done"
            return out
        try:
            ps = pr_state(block["pr"]) if pr_state else None
        except Exception:  # noqa: BLE001  查不到 PR 狀態：不判定完成
            ps = None
        out["pr_state"] = ps
        if ps in FINISHED_PR:
            out["kind"] = "done"
            return out
    names = [report.canonical_label(str((x or {}).get("name") or "")) for x in snapshot.get("labels") or []]
    for label in report.ESCALATION_LABELS:
        if label in names:
            out["kind"] = label
            break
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
        """所有 issue（含已關閉）的編號、狀態、標題、內文與留言（#377：decisions.py lookup 查已決議內容）；只讀。"""
        out = self._read("issue", "list", "-R", self.repo, "--state", "all", "--limit", str(limit),
                         "--json", "number,state,title,body,comments")
        data = json.loads(out or "[]")
        if not isinstance(data, list):
            raise ValueError("issue list 的 forge 輸出不是陣列")
        return data

    def pr_state(self, pr):
        out = self._read("pr", "view", str(pr), "-R", self.repo, "--json", "state")
        return str((json.loads(out or "{}") or {}).get("state") or "").upper() or None

    def status(self, issue):
        return classify(self.snapshot(issue), int(issue), self.trusted, pr_state=self.pr_state)

    __call__ = status


def reader(cfg, gh=None):
    """依設定檔 [forge] 建立讀取器；gh 沒給就用 lead 帳號的 lead_io.LeadIO.gh（token 只在子行程環境變數）。"""
    f = (cfg or {}).get("forge") or {}
    kind = f.get("type") or "github"
    repo = f.get("repo")
    import roles
    lead = roles.resolve_accounts(cfg).get("lead")   # supervisor 是 lead 的舊別名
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
