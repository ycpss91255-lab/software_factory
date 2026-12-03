# Claude Code 儲存庫保護 hook

`protect.py` 在 `HERDR_TRACKS_AGENT=1` 的 pane 檢查 Bash 工具送來的指令。它擋下 `gh pr merge --admin`、指定目的分支為 `agent` 或 `main` 的推送、強制推送，以及透過 `gh api` 寫入或讀取受保護的設定端點。擋下時以結束碼 2 回報固定理由。明確推送至功能分支、建立 PR 與帶 `--merge` 的一般合併指令可通過這一層檢查。GitHub 上的合併權限仍由儲存庫政策決定。

## 安裝與停用

在 Claude Code 的使用者或專案 `settings.json` 中，將以下項目加入現有的 `hooks.PreToolUse` 陣列：

```json
{
  "matcher": "Bash",
  "hooks": [
    {
      "type": "command",
      "command": "python3 -I '<repo>/herdr-tracks/hooks/protect.py'"
    }
  ]
}
```

將 `<repo>` 換成儲存庫的絕對路徑，並保留儲存庫內的 `herdr-tracks/tools/policy.py`。使用 Python 3.11 或以上版本。此範本可以和 `gh_explicit_account.py` 一起使用，兩者分別檢查儲存庫操作與明確帳號。移除這個項目即可停用。

## 限制

hook 只分析 Claude Bash 工具接收到的指令文字，適合檢查直接呼叫及明示的推送目的分支。省略 refspec 時，實際推送位置可能取決於本機 Git 設定。Shell 別名、腳本內部操作、變數展開和其他工具的呼叫可能超出文字判斷的範圍。實際保護由伺服器端 ruleset、merge queue 和受限的帳號權限提供。

本機測試以 `decide(command)` 驗證允許、拒絕和回報內容。實際 Claude 設定的載入與觸發需在安裝環境確認。
