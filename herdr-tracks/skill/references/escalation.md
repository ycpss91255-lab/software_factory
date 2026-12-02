# lead 與 coordinator 的回報與上報（#145）

兩層架構（#141）：coordinator 對使用者，issue lead 負責單一 issue。兩層之間只傳**連結與摘要**，內容全在 issue／PR 留言，不重貼（#123）。實作在 `tools/report.py`。

## 完成回報
lead 完成、受阻或需要決定時，向 coordinator 發一行：

```
<status> #<issue> <最終交接留言連結>
```

`status` 為 `done`、`blocked`、`needs-decision`。範例：`done #7 https://example.invalid/org/repo/issues/7#issuecomment-1`

## 上報（只有三種情況）
| kind | 何時 |
|---|---|
| `needs_decision` | 需要使用者決定 |
| `unrecoverable` | 無法恢復的阻礙 |
| `cross_issue_conflict` | 跨 issue 衝突（須填 `other_issue`） |

其餘情況 lead 自己處理，不上報。上報三步：
1. 在 issue 加 `needs-owner` label。
2. 留一則決策請求留言：問題、選項、各選項影響、lead 的建議（`needs_decision` 必填選項與建議）。格式依 #16 與 #122。
3. 向 coordinator 發訊息，只含 issue 編號與連結：`needs-owner #7 <留言連結>`。

## 回覆
使用者決定由 coordinator 轉述（`decided_by` 必須是 `owner`）。lead 在 issue 記錄決策留言（#124，標記 `[decision:<id>]`），再移除 `needs-owner`。

## 檢查
所有往來內容通過個資掃描（#95）與 AI 標記掃描（#24）；缺欄位、狀態或 kind 不合法時驗證失敗。`report.py` 只產生文字與計畫，不連 GitHub；label 與留言由呼叫者執行，且每個 `gh` 呼叫帶明確帳號（lead 專屬帳號，見 #142）。

## 決策權限與角色（#152）
上報的三種情況以外，lead 可自行做 `approve`、`reject`、`return`、`merge`；範圍、seam、跳過、破壞性操作一律上報 owner（權限表見 `decisions.md`）。交接與決策記錄中的角色用 `lead`，舊的 `supervisor` 仍被接受。
