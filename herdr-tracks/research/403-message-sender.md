# 跨 session 訊息與寄件者限制（#403）

本機唯讀核對使用 `claude --version`、`codex --version`、`agy --version`，結果分別為 Claude Code 2.1.337、Codex CLI 0.173.0、Antigravity CLI 1.5.25。另核對三套 CLI 的 `--help` 與 `codex app-server --help`。本研究未啟用通道、變更設定、檢查私有 session 檔案或實際投遞訊息。

## Claude Code

- `SendMessage` 可傳給隊友，也可依名稱與必要時的短識別碼定位其他 session。同機透過每個 session 的 Unix socket 或 Windows named pipe 投遞，跨機則可經 Remote Control。收件端顯示寄件 session 名稱，通常也有回覆位址。名稱可用 `--name` 或 `/rename` 設定，適合辨識與路由。[跨 session 訊息](https://code.claude.com/docs/en/cross-session-messaging) · [Agent teams](https://code.claude.com/docs/en/agent-teams)
- `crossSessionInbound` 提供 `accept`、`hold`、`refuse`。未設定時，CLI 可依雙方權限模式決定直接送達或交由終端使用者逐則批准。查不到只自動接收指定 session 的清單。Unix socket 限制在同一 OS 使用者，Windows named pipe 要求驗證。文件另描述接收端以行程證據或 session token 驗證自己的子行程，這個例外適用於子行程回傳。[收件控制與 socket](https://code.claude.com/docs/en/cross-session-messaging#how-a-session-treats-an-incoming-message)
- `permissions.deny` 可停用當前 session 的傳送工具，`isolatePeerMachines` 可要求核准跨機傳送。官方 hooks 查不到在收件端依寄件者拒收 peer 訊息的事件。Channels 外掛的寄件者清單適用於各外部聊天管道。[跨 session 限制](https://code.claude.com/docs/en/cross-session-messaging#restrict-cross-session-messaging) · [Hooks](https://code.claude.com/docs/en/hooks) · [Channels](https://code.claude.com/docs/en/channels#security)

## Codex CLI

- CLI 的子代理由主代理派出並回傳結果。本機目前的協作工具也以目標 agent ID 路由。查不到一般獨立 CLI session 間的原生 peer 收件匣或收件者設定中的寄件者清單。[Codex 子代理](https://learn.chatgpt.com/docs/agent-configuration/subagents)
- App Server 提供客戶端輸入通道。客戶端以 `threadId` 指定對話，可用 `turn/start` 開始一輪或用 `turn/steer` 搭配 `expectedTurnId` 追加輸入。兩個 ID 都用於定位。文件與本機 `codex app-server --help` 均列出 stdio、Unix socket 與 WebSocket。WebSocket 可在握手時驗證 capability token 或簽名 bearer token，查不到按 thread 限制寄件者的原生設定。本機實際 socket 權限未量測。[App Server 協定](https://learn.chatgpt.com/docs/app-server#protocol) · [追加輸入](https://learn.chatgpt.com/docs/app-server#steer-an-active-turn)
- 官方 hooks 有 `UserPromptSubmit` 等生命週期事件，查不到經驗證的 peer 寄件者欄位或相應拒收規則。若採用 App Server 客戶端，應在接收請求的服務驗證身分與操作權限。[Codex hooks](https://learn.chatgpt.com/docs/hooks)

## Antigravity CLI（agy）

- 官方文件列出子代理的 `send_message`，參數有 `Recipient` 與 `Message`，閒置子代理可因收到訊息而喚醒。查不到此工具可投遞到任意獨立本機 CLI session 的證據，亦查不到接收端的寄件者清單或 peer socket 權限說明。[子代理](https://antigravity.google/docs/subagents/?app=cli) · [協作工具](https://antigravity.google/docs/hooks/#agent-collaboration)
- 本機 `agy --help` 列出 `--conversation`、`--input-format stream-json`、`acp` 與 `--remote-control`。其中 conversation ID 用於恢復對話，stream-json 與 ACP 可由客戶端透過標準輸入送 prompt，Remote Control 提供遠端操作。這些介面文件與設定 schema 查不到按 agent 寄件者限制收件的選項。[CLI 指令](https://antigravity.google/docs/cli/reference/) · [設定 schema](https://antigravity.google/schemas/v1/settings.json) · [ACP](https://antigravity.google/docs/ide/extensions/acp/)
- `PreToolUse` 可依工具名稱比對 `send_message` 並檢查傳送參數。收件端可用 `PreInvocation` 在模型執行前終止，文件中的 payload 提供當前 `conversationId` 和 `lastUserInput`，查不到經驗證的寄件者欄位或專用的收件 hook。[Antigravity hooks](https://antigravity.google/docs/hooks/)

## 對 #395 的建議

沿用 forge 驗證作為採取工作流動作前的必要條件。訊息只觸發查詢，收件端先執行 `session_message.py verify`。依可信設定確認收件角色、寄件 issue 與允許的訊息類型，再向預期的 GitHub repo 查詢留言，驗證留言確實屬於該 issue、作者是該 issue 的 lead 帳號、類型與目前狀態標籤相符。使用連號、名稱與位址做路由時，授權仍取自 forge 查詢。查詢失敗或資料不符時，僅記錄並忽略。相同留言可能被重送，執行前應以留言 ID 和動作類型檢查是否已處理。

Forge 驗證涵蓋已記錄的工作流請求及其作者。若部署目標也要求模型完全收不到同 OS 帳號的未授權訊息，應另外約束入口，例如 Claude 收件端採 `crossSessionInbound: refuse`，再由受控的 forge 輪詢提供通知。這屬於後續設計提案，須由 #395 評估。
