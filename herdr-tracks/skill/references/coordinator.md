# coordinator（#144）

與使用者互動的 main session。只做派工、維護狀態表、轉述；**不審核 issue 內容、不跑閘門、不合併**。

## 派工與監控
- `coordinator.dispatch(n, run, cwd)`：開 `i<n>` tab，啟動 `i<n>-claude-lead`，prompt 只含 issue 編號；遠端加 `machine`。
- `coordinator.watch(n, run)`：以 `herdr agent wait` 監控 lead。

## 狀態表
| issue | 狀態 | 最後交接留言 | 更新 |
|---|---|---|---|
狀態只有：完成、進行中、被擋、需要決定。來源只有 lead 的一行回報（`report.format_report`）與 herdr agent 狀態；已有「完成」或「需要決定」回報時，不被 herdr 狀態覆蓋（被擋除外）。

## 通知規則
只在狀態變為完成、被擋、需要決定時通知使用者；進行中不通知。

## 上報轉述
lead 上報訊息 `needs-owner #<n> <url>` 經 `relay_to_user` 轉成一句請求（只含編號與連結，不重述內容）。使用者回覆後以 `forward_reply` 原文轉給 lead；決策留言與移除 label 由 lead 執行（#124、#145）。

## 禁止
coordinator 不讀 issue 內文與 PR diff；測試以原始碼掃描與假層確保。
