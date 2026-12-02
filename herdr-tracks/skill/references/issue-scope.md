# 「夠小」的標準：何時直接跑、何時先拆

一個 workflow 只負責一個 issue。啟動前先判斷這個 issue 夠不夠小。

## 夠小（直接啟動 workflow）

同時符合：

1. **單一事件**：現象與目標能用一句話說完，不含「順便」。
2. **單一 PR**：一個 PR 就能完整交付，PR 描述裝得下 red→green 的 commit 對。
3. **最小單元 commit**：能拆成數個各自只做一件事的 commit（一個行為、一次文件同步、一個清理步驟）。
4. **可獨立驗收**：有明確的驗收標準，不依賴同一批其他未完成的 issue。

例：
- 「預檢要檢查遠端 gh 帳號登入」：一個檢查項、一組測試、一份文件。
- 「`herdr_drive.py` 新增 `--poll-s`」：一個參數、一個行為。
- 「移除誤 commit 的 `__pycache__` 並加 `.gitignore`」：一個清理。

## 太大（先拆成 parent／sub-issue）

任何一項成立：

- 驗收標準超過一組彼此獨立的條目，或需要不同人／不同 agent 各做一塊。
- PR 會同時動到互不相干的模組，或要同時改行為與搬檔。
- 內文出現「以及」「同時」「順便」串起兩件以上的事。
- 預估 commit 超過一個 PR 能清楚審查的量。

例：
- 「角色可設定、預檢強制分離、workflow 參數化」：三件事，各一個 sub-issue（#88、#94、#89）。
- 「支援 GitLab」：要拆 forge 介面、`glab` 帳號、MR 名詞對應等多個 sub-issue。

## 拆的做法

1. 由 admin 帳號先在 parent issue 列出子任務，為每件事開一個 sub-issue（先開 issue 再動手；開立遵守 `--label` 與 `--body-file`）。
2. 以 API 連結 parent／sub（agent 帳號無法連結，見 `rules.md`）。
3. 對每個 sub-issue 各啟動一個 workflow（`issue.number` 填 sub-issue 編號）。
4. 若誤把大型 issue 丟給 workflow（`issue.subIssues` 有值），workflow 不執行，只回傳拆分提示。

## 怎麼先看計畫

用 `dryRun: true` 啟動：只組出每個 agent 的名稱、種類、帳號、tab 與驅動指令，不啟動 agent、不碰 GitHub。確認角色與帳號正確再實跑。
