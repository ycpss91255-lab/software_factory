# issue lead（#143）

每個 issue 一個 lead：herdr 裡的長駐 agent `i<n>-claude-lead`，在 `i<n>` tab 內全權負責該 issue 到完成。coordinator（與使用者互動的 main session）只派工與追蹤狀態，不審核內容（#141）。

## 啟動（全部用 herdr）
coordinator 呼叫 `tools/lead.py` 的 `launch(issue, 設定檔, workspace, cwd, lead 帳號)`：
1. `herdr tab create --label i<n>`，取得根 pane
2. `herdr pane run` 以 lead 專屬帳號設定 `GH_TOKEN`（`gh auth token --user <lead>`；不用 `gh auth switch`，token 不落地）
3. `herdr agent start i<n>-claude-lead --kind claude`（可帶 model／effort）
4. `herdr agent prompt` 送出 prompt 範本

prompt 範本只含 issue 編號與設定檔路徑：

> 你是 issue #<n> 的 lead。依 herdr-tracks skill 的 references/lead.md，用設定檔 <路徑> 全權負責這個 issue 到完成：驅動 builder／tester、請 reviewer 審、依閘門判斷通過或退回、合併（--merge）、清理。只有需要使用者決定、無法恢復的阻礙、跨 issue 衝突才上報（issue 加 needs-owner 並留決策請求）；完成時留最終交接留言並回報一行狀態。

lead 帳號是專屬帳號（設定鍵 `lead`，至少 WRITE，不與 builder、reviewer 共用，見 #142）。workflow 只是薄層；builder、tester、reviewer、researcher 也都是 herdr agent。

## 流程（`run_issue`）
1. 驗收（`io.verify`）：閘門（#126）與 reviewer 的 Spec／Standards 結論
2. 通過 → 記錄 lead 能做的決定（批准、拒絕、退回、合併）→ `--merge` 走 merge queue → 清理（#114）→ 留最終交接留言（#122）→ 回報 `done #<n> <交接留言連結>`
3. 未通過 → 把回饋交給 builder 修正再驗；連續失敗超過上限（預設 3 次）就上報，不無限重試

## 上報（只有三種，見 `escalation.md`）
| 情況 | kind |
|---|---|
| 需要使用者決定：範圍、seam、跳過、不可逆操作（lead 無權，#124） | `needs_decision` |
| 無法恢復的阻礙：權限不足、環境損壞、閘門連續失敗 | `unrecoverable` |
| 與其他 issue 的改動衝突 | `cross_issue_conflict` |

上報動作：在 issue 留決策請求留言（結尾有交接區塊）、加 `needs-owner` label、向 coordinator 發 `needs-owner #<n> <連結>`。使用者決定後由 lead 記錄決策並移除 label。

## io 介面
`verify、fix、record_decision、merge、cleanup、comment、add_label、notify、issue_url`。io 實作負責實際的 gh 與 herdr 呼叫，每個 gh 呼叫都要帶明確帳號。
