# 階段交接留言（#122）

每個階段結束，由該階段的角色在 issue 或 PR 留**一則**交接留言。下一個角色只依這則留言接手；流程中斷後從最後一則合格的交接留言續跑。實作在 `use/handoff.py`。

## 與既有決議的關係
- 決策留言的標題格式沿用 #16（「owner 決定（日期）」或「Revision N」）；交接留言不取代它。
- 紅綠證據放各 commit 的訊息本文，PR 描述只放對照表（#9、#82、#118、#226）；完整 log 放證據檔（#74）。交接留言只放連結，不重貼。
- 清理結果留言（#114）是一種階段類型：`phase` 為 `cleanup`。
- 隱私與佔位依 #95；留言通過隱私掃描。
- #24：不署名 AI。各角色以各自的 GitHub 帳號發言，作者欄已標明是誰，內文不寫 agent 名稱、版本或 session 編號。

## 格式
留言 = 人看的敘述 + 結尾一段 fenced JSON。

**敘述**（完整、聚焦、不寫客套與重貼）：做了什麼、決定了什麼與理由、證據在哪（連結）、未涵蓋與風險、下一步與交給誰。沒內容的項目直接省略。

**機器可讀區塊**（鍵名與列舉值固定用英文，是協定的一部分，不受語言設定影響）：

| 欄位 | 型別 | 說明 |
|---|---|---|
| `phase` | 字串 | `research`、`build`、`test`、`review`、`fix`、`report`、`cleanup` |
| `role` | 字串 | `admin`、`supervisor`（lead 的舊別名，交接協定仍使用此值）、`builder`、`tester`、`reviewer`、`researcher` |
| `issue` | 整數 | issue 編號 |
| `pr` | 整數或 null | PR 編號 |
| `head_sha` | 字串 | 本階段結束時的 commit SHA（7 到 40 位十六進位，或空字串） |
| `status` | 字串 | `ok`、`blocked`、`failed` |
| `decisions` | 字串陣列 | 本階段的決定摘要（見[決策記錄](decisions.md)） |
| `blockers` | 陣列 | 卡住的原因 |
| `next` | 字串 | 下一步與交給哪個角色 |
| `task_hash` | 字串 | 任務內容的 hash；同一階段同一 hash 已成功交接就不重貼 |

builder、tester、reviewer、researcher 沒有決定權，`decisions` 一律填 `[]`（#1171）。測試說明寫在摘要或留言內文，需要別人決定的事寫在 `blockers`。

agent 回報完成時與 lead 送出留言前，程式都以 PR 閘門 `handoff_schema` 的同一組規則檢查留言檔（`pr_gates.draft_handoff_errors`，#819）。缺少 JSON 區塊、JSON 損壞或欄位內容不合格時，把錯誤交回同一個 agent 修正，不另開一輪；多次修正仍不合格就上報，不送出。已貼出的舊交接仍照 PR 閘門處理。

區塊內不寫工具、產品與模型名稱（`next`、`decisions`、`blockers` 內也不寫），只寫角色；驗證會擋下。需要指出產品限制時寫在留言正文。

一般交接區塊恰為上表 10 個欄位，不得新增或刪除（#364）。本輪識別（如 `tester-r3`）寫在留言內文，不寫成 `id` 之類的欄位。lead 派給 builder、tester、reviewer 的任務結尾附區塊骨架（`handoff.skeleton`），含本任務 `task_hash` 的實際值，照抄後只改值。

只有 lead 產生的 `phase=report`、`role=supervisor`、`status=blocked` 上報會另寫 `cause`（#874）。審查退回達上限且有審查項目時用 `review_cap`，同步達上限用 `sync_cap`，其餘情況包含純閘門失敗都用 `other`。舊上報缺少此欄位時按 `other` 處理，詳見 [coordinator 指令](coordinator.md)。

PR 閘門 `handoff_schema` 只因交接區塊不合格而失敗，或合併前重檢交接不合格時（#364、#819）：
- 退回寫出該留言的角色補一則合格留言（依區塊角色與內文識別找該輪 agent，不重做審查）；builder 的區塊才退給 builder；reviewer 的區塊沒有識別、判定不出是哪一位就上報。
- 補交接不計入審查失敗次數（`fix_rounds`），補好後沿用同一個 head 的審查結論。同一個 head 最多補 3 則不同的不合格留言，記在狀態檔的 `handoff_failures`，重跑不重複計算，新的 coordinator 決定生效後歸零。同一行程內補過、同一則仍不合格就上報。

範例（已遮蔽）：

````text
完成實作並通過本機測試。決定沿用既有的 `resolve_accounts` 介面，因為它已有測試涵蓋。紅綠證據見 commit 訊息與 PR 描述的對照表。未涵蓋：遠端機器的佈局檢查。下一步交給 reviewer。

```json
{
  "phase": "build",
  "role": "builder",
  "issue": 7,
  "pr": 12,
  "head_sha": "abc1234",
  "status": "ok",
  "decisions": [],
  "blockers": [],
  "next": "reviewer 審查",
  "task_hash": "h1"
}
```
````

## 續跑與去重
workflow 啟動時讀該 issue 與 PR 的留言（由舊到新），呼叫 `handoff.resume(comments)`：
- `start`：沒有合格的交接留言，從頭開始。
- `continue`：最後一則 `status` 為 `ok`，從 `block["phase"]` 的下一階段接。
- `stop`：最後一則是 `blocked` 或 `failed`，停下並回報，不自行重試。

格式不合格的留言會被忽略，不影響判斷。貼留言前呼叫 `handoff.is_duplicate(comments, block)`；已經成功交接的階段不重貼。留言本身用 `handoff.check_comment(body)` 檢查（缺敘述、缺區塊、欄位不合格都會回報）。
