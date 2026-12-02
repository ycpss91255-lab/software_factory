# coordinator（#144）

與使用者互動的 main session。只做派工、維護狀態表、轉述；**不審核 issue 內容、不跑閘門、不合併**。

## 派工與監控
- `coordinator.dispatch(n, run, cwd)`：開 `i<n>` tab，啟動 `i<n>-claude-lead`，prompt 只含 issue 編號；遠端加 `machine`。
- `coordinator.watch(n, run)`：以 `herdr agent wait` 監控 lead。

## 狀態表
| issue | 狀態 | 最後交接留言 | 更新 |
|---|---|---|---|
狀態有：完成、進行中、被擋、需要決定、疑似卡住（心跳逾時，見下）。來源只有 lead 的一行回報（`report.format_report`）與 herdr agent 狀態；已有「完成」或「需要決定」回報時，不被 herdr 狀態覆蓋（被擋除外）。

## 通知規則
只在狀態變為完成、被擋、需要決定時通知使用者；進行中不通知。

## 上報轉述
lead 上報訊息 `needs-owner #<n> <url>` 經 `relay_to_user` 轉成一句請求（只含編號與連結，不重述內容）。使用者回覆後以 `forward_reply` 原文轉給 lead；決策留言與移除 label 由 lead 執行（#124、#145）。

## 禁止
coordinator 不讀 issue 內文與 PR diff；測試以原始碼掃描與假層確保。

## 存檔續跑與心跳（#151）
- `StatusTable.save(path)` 以原子寫入（暫存檔再 replace）存成 JSON，只含狀態、連結與待通知清單，不含 token 與內文；`StatusTable.load(path)` 重啟後續跑，檔案不存在或損毀時從空表開始，狀態由 lead 回報與 herdr 重新推導。
- `check_stale(now, timeout_s)`：「進行中」的 issue 超過逾時秒數沒有更新，就標成「疑似卡住」並通知一次；`now` 與更新時間須為 epoch 秒。herdr 的 `working` 算心跳，`idle`、`unknown` 不算；之後 lead 的回報會把狀態改回來。
