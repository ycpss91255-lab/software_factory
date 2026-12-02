# 決策記錄與權限（#124）

任何影響結果的決定都要記錄到 issue 或 PR；**只在 pane 或對話裡做的決定視為沒發生**，要補記錄，或重做一次再記錄。實作在 `tools/decisions.py`。

## 與既有決議的關係
- 決策留言的格式沿用 #16：標題「owner 決定（日期）」或「<角色> 決定（日期）」，內容寫決定、依據、範圍；不改 issue 本文、不新增 ADR。
- #121：builder 發現約定的 seam 不合適，只能留言提出，由 admin 同意後修改。
- #96、#115：破壞性或不可逆操作（例如 `git branch -D`）由 owner 決定。
- 交接留言（#122）的 `decisions` 欄列出本階段的決定；本文件定義每一筆決定的結構與權限。

## 必須記錄的決定
lead（舊稱 supervisor）對 builder 的批准與拒絕（記錄指令類型與理由，不貼完整輸出）、reviewer 的 blocker 與退回、跳過測試或驗收的例外、範圍與設計變更。

## 決策權限

| 角色 | 可決定 | 不可決定 |
|---|---|---|
| admin（owner） | 全部：`approve`、`reject`、`return`、`skip`、`scope_change`、`seam_change`、`destructive`、`merge` | — |
| lead | `approve`（單次指令批准）、`reject`、`return`（退回修正）、`merge`（以 merge commit 經 merge queue 合併） | 範圍與 seam 變更、跳過、破壞性操作（一律上報 owner，見 `escalation.md`） |
| supervisor（lead 的舊別名） | `approve`、`reject`、`return` | 範圍與 seam 變更、跳過、破壞性操作、合併 |
| builder、tester、reviewer、researcher | 只提出（留言），不決定 | 一律不可自行放行 |

沒有權限的人做的決定，稽核會標為 `unauthorized`。

## 決定的結構與決策留言
交接區塊 `decisions` 的每一筆是物件，不能只是一句話：

```json
{"id": "d1", "kind": "approve", "by": "lead", "summary": "核准 builder 在 worktree 內安裝測試相依"}
```

對應的決策留言（`decisions.format_comment` 產生）：

```text
lead 決定（2026-12-03）

決定：核准 builder 在 worktree 內安裝測試相依
理由：只在 worktree 內，無外部影響
依據：見 #118

[decision:d1]
```

`[decision:<id>]` 是稽核用的標記。內容聚焦：決定、理由、依據連結；不貼冗長的對話或輸出。

## 稽核
收尾前，admin 先取得該 issue 的留言，再稽核：

```bash
GH_TOKEN=$(gh auth token --user <admin帳號>) gh api repos/<org>/<repo>/issues/<n>/comments --paginate --jq '[.[].body]' > <box>/i<n>.comments.json
python3 -I tools/decisions.py audit --comments-file <box>/i<n>.comments.json
```

輸出 JSON：`missing`（區塊有決定、卻沒有決策留言）、`unauthorized`（無權決定）、`invalid`（結構不合格，或 `blocked` 卻沒列 blockers 與 decisions）、`complete`。有任何一項就標未完成，結束碼為 1。
