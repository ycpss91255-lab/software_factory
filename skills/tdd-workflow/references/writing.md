# Issue 團隊寫作規則

每次更新都在第一行寫目前狀態和結論或下一步，讓讀者不用回翻對話。

1. 多個步驟用編號，每步寫清楚誰要做什麼。
2. 每項判斷附可核對的證據。交接、審查和決策留言至少附一個 commit SHA、檔案與行號或證據連結。執行過指令就列指令和關鍵輸出。單寫 issue 編號不足以查證。
3. 未確認的事寫明待查項目。刪掉開場白、客套、重複摘要和題外話。
4. 詳情記在 GitHub 或 GitLab。允許傳訊時，同 issue 的訊息和 lead 上報只用一行指出問題或新討論，附 issue、PR 或留言網址。沿用角色的傳訊權限。

送出前用 `body_lint.py` 檢查留言檔。交接用 `handoff`，審查用 `review`，決策用 `decision`。保留[交接格式](handoff.md)要求的 JSON。

交接首行範例「測試已通過，下一步由 reviewer 核對提交 abc1234。」

訊息範例「驗收條件有新討論 https://github.com/org/repo/issues/707#issuecomment-123」
