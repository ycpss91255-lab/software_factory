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
`verify、fix、record_decision、merge、cleanup、comment、add_label、notify、issue_url`。io 的真實實作是 `tools/lead_io.py` 的 `LeadIO`（#151）：
- 帳號：`gh auth token --user <lead 帳號>` 取得 token，只放進子行程環境的 `GH_TOKEN`；不用 `gh auth switch`，token 不進 argv、不寫檔、不出現在錯誤訊息。登入帳號與設定不符時丟 `AccountError`，拒絕執行。
- 合併：只用 `gh pr merge <PR> --merge`（走 merge queue），輪詢到 `MERGED`；被拒、PR 關閉未合併（被移出 queue）、等待逾時（預設 900 秒）都丟 `MergeError`，由 lead 當作「無法恢復的阻礙」上報。PR 以內文的 `Closes／Refs #<n>` 找，必須唯一。
- label：缺少的 label 先建立再重試，已存在不算錯；其他失敗丟 `GhError`。
- 留言一律用 `--body-file` 暫存檔，用完即刪。決策記錄只接受 lead 能決定的類別（批准、拒絕、退回、合併），其餘拒絕。
- `verify`、`fix` 由 workflow 驅動 builder、tester、reviewer 後以 callable 注入；`cleanup` 可用 `lead_io.cleanup_argv()` 組出 `cleanup.py --execute` 指令。
- Test seams：`lead.load_seams(issue, io)` 經 `io.issue_body` 讀 issue 內文並解析「## Test seams」，不再由呼叫端手動帶入。

## 試跑步驟（尚未執行，由統籌者以真實小 issue 進行）
1. 準備：設定檔 `lead` 帳號至少 WRITE；本機與遠端 `gh` 皆已登入該帳號；跑預檢全綠（除已知項目）。
2. 開一個只改文件的小 issue（宣告 `lite` 前先用完整模式），影響範圍一個檔案。
3. coordinator 以 `coordinator.dispatch(<n>, …)` 開 `i<n>` tab 與 `i<n>-claude-lead`，用 `watch` 等待。
4. lead 以 `LeadIO(repo, <lead 帳號>, verifier=…, fixer=…, cleaner=…, coordinator=<coordinator agent 名稱>)` 跑 `lead.run_issue`。
5. 檢查：PR 為 merge commit、issue 有最終交接留言、tab 與 agent 已關閉、coordinator 狀態表為「完成」，且 coordinator 全程沒有讀 issue 內文。
6. 另跑一次故意讓閘門連續失敗，確認上報（`needs-owner` label 加決策請求留言）。

