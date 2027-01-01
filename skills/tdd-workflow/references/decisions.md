# 決策記錄與權限（#124）

任何影響結果的決定都要記錄到 issue 或 PR；**只在 pane 或對話裡做的決定視為沒發生**，要補記錄，或重做一次再記錄。實作在 `use/decisions.py`。

## 與既有決議的關係
- 決策留言的格式沿用 #16：標題「owner 決定（日期）」或「<角色> 決定（日期）」，內容寫決定、依據、變更後的範圍與驗收條件。不改 issue 本文、不新增 ADR。
- #121：builder 發現約定的 seam 不合適，只能留言提出，由 admin 同意後修改。
- #96、#115：破壞性或不可逆操作（例如 `git branch -D`）由 owner 決定。
- 交接留言（#122）的 `decisions` 欄列出本階段的決定；本文件定義每一筆決定的結構與權限。

## 必須記錄的決定
lead 對 builder 的批准與拒絕（記錄指令類型與理由，不貼完整輸出）、reviewer 的 blocker 與退回、跳過測試或驗收的例外、範圍與設計變更。

## 決策權限

角色的職責與界線以 `rules.md`「角色分工（預設）」的角色表為準，下表只列各角色可記錄的決定種類。

| 角色 | 可決定 | 不可決定 |
|---|---|---|
| admin（owner） | 全部：`approve`、`reject`、`return`、`skip`、`scope_change`、`seam_change`、`destructive`、`merge` | — |
| lead（`by` 仍填舊別名 `supervisor`） | `approve`（單次指令批准）、`reject`、`return`（退回修正） | 範圍與 seam 變更、跳過、破壞性操作、合併 |
| coordinator（#377） | `approve`、`reject`、`return`（依 contract 決定） | 範圍與 seam 變更、跳過、破壞性操作、合併（使用者決定後以 `--by owner` 記錄） |
| builder、tester、reviewer、researcher | 只提出（留言），不決定 | 一律不可自行放行 |

沒有權限的人做的決定，稽核會標為 `unauthorized`。

## 決定的結構與決策留言
交接區塊的 `decisions` 是字串陣列。每筆字串摘要一項決定，沒有決定時填 `[]`。builder、tester、reviewer、researcher 一律填 `[]`，需要別人決定的事寫在 `blockers`（#1171）。

```json
["核准 builder 在 worktree 內安裝測試相依"]
```

稽核只將字串摘要計入 `string_count`。舊交接陣列中的決策物件仍可讀取，稽核會檢查欄位、決策權限與對應的決策留言。

交接摘要不能取代決策留言。`decisions.format_comment` 依 `by` 欄位產生留言標題。下例中的 `supervisor` 是 lead 在決策協定中沿用的舊別名。

```text
supervisor 決定（2026-12-03）

決定：核准 builder 在 worktree 內安裝測試相依
理由：只在 worktree 內，無外部影響
依據：見 #118

[decision:d1]
```

`[decision:<id>]` 是稽核用的標記。內容聚焦：決定、理由、依據連結；撰寫者送出前刪去冗長的對話或輸出，以連結指向證據，將核對後的摘要留在 issue 決策留言。

## coordinator 的決定與問使用者前的查詢（#377）
使用者與 coordinator 在對話中討論；決定之後，coordinator 以 `coordinator.py decide` 把決定記錄到相關 issue 或 PR，只在對話裡的決定同樣視為沒發生。

```bash
python3 -I .herdr-tracks/app/use/coordinator.py decide --config <設定檔> --issue <n> --kind return --basis "<依據：規則、issue 或 contract 位置>" [--acceptance "<驗收條件>"] [--by owner] "<決定>"
```

- 用 `--acceptance` 寫明變更後的驗收條件。省略、傳入空字串或只填空白時，留言顯示「驗收條件：不變」。
- 用 `--waive-check <檢查項>` 指明 `approve` 豁免的檢查項，可重複（#803）。只能搭配 `--issue` 與 `--kind approve`。程式把當時開啟中的 PR 與 head 一併寫入留言，只對該 PR 與 head 有效，head 改變就失效。證據類檢查（`evidence_verified`、`red_reason_match`、`slice_pairs`、`probe`）、不存在的檢查項、沒有開啟中的 PR 都拒絕，不留言。沒有帶這個選項的 `approve` 不豁免任何檢查項。
- 實際決定者寫在標題與標記（#377，程式強制）：`--by` 預設 `coordinator`，留言標題「coordinator 決定（日期）」、標記 `[decision:coordinator-<hash>]`；只有使用者在對話中親自決定的才給 `--by owner`（「owner 決定（日期）」、`[decision:owner-<hash>]`）。`--pr <n>` 留在 PR。以 lead 帳號（coordinator 讀寫 forge 用的帳號）留言；缺 `--basis`、類型不在決定者權限內（coordinator 只能 `approve`、`reject`、`return`）或含個資時拒絕，不留言。
- 轉給 lead 的決定（`lead_run.py --decision`）同樣標明決定者：預設記成 coordinator 決定，只有 `lead_run_command(..., decided_by="owner")`（`--decided-by owner`）才記成 owner 決定。標記只由決定者與決定文字決定，coordinator 先 `decide` 再轉給 lead 時，lead 看到同一個標記就不重貼。
- 問使用者前先查已決議內容（#377，程式強制）：先跑 `decisions.py lookup <關鍵字>…`（搜尋本 skill 的 `references/`、已關閉 issue 的標題與內文、所有 issue 的決策留言，列出命中位置），再把結果交給 `relay_to_user`（或 `coordinator.py relay --lookup-file`）。缺 lookup 結果、「已查」是空的、沒搜 references 或 issue、關鍵字都不在問題裡就拒絕送出；轉問使用者時若未提供決定類型（`--decision-kind`）也未提供缺陷判斷（`--is-defect`），同樣退回。副作用須判斷是否為缺陷，確認缺陷須附 `--defect-issue` 編號。查詢無命中且其餘檢查通過時照送，請求附「已查：…」一行。已決議的事不再問使用者，照決議做並以 `decide` 記錄依據。

```bash
python3 -I .herdr-tracks/app/use/decisions.py lookup 紅綠 commit --config <設定檔> > <box>/lookup.json
python3 -I .herdr-tracks/app/use/coordinator.py relay --line "needs-decision #<n> <連結>" --question "紅綠分開的 commit 偏好哪種標題格式？" --decision-kind preference --lookup-file <box>/lookup.json
```

lookup 只比對字面：語意相近但用詞不同的決議查不到，關鍵字由 coordinator 選。

## 討論記錄（#858）

coordinator 在回覆使用者的同一輪，將有意義的討論留在相關 issue。沒有相關 issue 就先開 issue 再記錄（#1210）。引用原話前也要遮蔽姓名、信箱、家目錄路徑與憑證。

- 使用者的要求、偏好與優先順序要附原話。例如「請先做匯出」要記下匯出排在其他工作之前。
- 記下決定、理由與放棄的選項。例如為了相容既有讀取器，保留舊格式，放棄直接替換。
- 研究與比較要寫結論和來源網址，不能用本機檔案代替。
- 更正時列出原本的說法、正確說法及依據。
- 使用者的疑問若揭露缺陷或不清楚之處，寫下疑問與查證結論。

不用記錄單純查詢進度、寒暄或重複確認。沒有新資訊就不重複留言。遇到誤報時，在最後回覆另起一行註明免記理由，例如「不需記錄：重複確認，沒有新資訊」。

### Stop hook 的判斷與限制

只看 coordinator 同一 session 的逐字稿。使用者列有來源時只採計 `origin.kind` 為 `human` 的文字。沒有來源時，排除系統通知、固定格式的 lead 上報、對話摘要與中斷標記。助理回覆文字後，下一則使用者訊息才開始新一輪，工具呼叫期間的補充仍算同一輪。

略過常見寒暄、簡短確認與單純進度查詢，例如「請問 #858 的進度？」。其他進度問法或補充資料仍會被當成要求。含「決定」「採用」等詞時列為決定，其餘預設為要求。判斷不呼叫模型。

Bash 指令文字含 `gh issue create`、`gh issue comment` 或 `coordinator.py decide`，且對應工具結果沒有錯誤標記、輸出含本 repo 的 issue 或 PR 網址，才清除先前的提醒。網址可帶 `#issuecomment-<編號>`。複合指令也適用。若輸出省略網址，成功後仍會提醒。hook 無法核對網址是否對應這次寫入、內容是否完整或免記理由是否合理。

同一則訊息只提醒一次。hook 在狀態檔旁以 session 與 `uuid` 的雜湊建立空檔，例如 `state.json` 的紀錄放在 `state.reminders/`。佇列變更、上報與背景通知都不會重置紀錄。缺少 `uuid` 或無法保存紀錄時，僅靠 `stop_hook_active` 避免連續攔停。討論檢查出錯會寫到 stderr，仍照常計算可展開項目。

## 稽核
收尾前，admin 先取得該 issue 的留言，再稽核：

```bash
GH_TOKEN=$(gh auth token --user <admin帳號>) gh api repos/<org>/<repo>/issues/<n>/comments --paginate --jq '[.[].body]' > <box>/i<n>.comments.json
python3 -I .herdr-tracks/app/use/decisions.py audit --comments-file <box>/i<n>.comments.json
```

輸出 JSON：`missing`（區塊有決定、卻沒有決策留言）、`unauthorized`（無權決定）、`invalid`（結構不合格，或 `blocked` 卻沒列 blockers 與 decisions）、`complete`。有任何一項就標未完成，結束碼為 1。
