# Git、GitHub 與 herdr 保護 hook（#157、#690）

`policy_guard.py` 是 PreToolUse hook。它會檢查 Bash 工具的指令文字，適用有 `HERDR_TRACKS_AGENT=1` 的 pane 與沒有角色變數的主控 session（#1044）。拒絕時以結束碼 2 擋下工具呼叫，並在 stderr 顯示固定理由。

| 指令 | 判定 |
| --- | --- |
| `herdr workspace create`，含 `--machine`、`bash -c` 與 `script -qec` 包裝 | 所有角色一律拒絕，即使沒有 `HERDR_TRACKS_AGENT=1`。請使用者自行在 init tab 回答。 |
| 推送至 `agent` 或 `main`、可能涵蓋主線的批次推送、強制推送 | 拒絕 |
| `gh pr merge` 使用 `--admin` | 拒絕 |
| `coordinator.py dispatch`、`expand`、`topic`，或指令提到 `HERDR_TRACKS` 變數或含 shell 展開、且未明確寫出 `--issue <編號>` 的 `watch`，角色不是 coordinator，或缺少 `HERDR_TRACKS_ROLE` 且推斷不出角色 | 拒絕，交由 coordinator 派工（#1150、#1152） |
| coordinator 以 `Edit`、`Write`、`MultiEdit`、`NotebookEdit` 改派工腳本 | 拒絕，交由 lead 派 builder 修改（#1150）。`matcher` 要包含這些工具才會檢查 |
| `gh api` 寫入，或存取 ruleset、分支保護、設定端點 | 拒絕 |
| 一般 feature branch 推送、`gh pr create`、`gh pr merge --merge` | 放行，其他 hook 與角色政策仍會各自判定 |

## 安裝與停用

init 安裝的 Claude Code、Codex 與 agy 預設命令 hook 已透過 `gh_explicit_account.py` 呼叫 `policy_guard.py` 的 space 檢查。更新既有工作區時，請由使用者重跑 init 同步程式。

init 也在 `<ws>/.claude/settings.json` 與 `<ws>/.codex/hooks.json` 直接註冊 `policy_guard.py`（#1044）。從 `<ws>` 啟動的 session 不需手動加入，角色判定見 [hooks.md](../../skills/tdd-workflow/references/hooks.md)。

下列設定供 `<ws>` 以外的專案啟用 Git 與 GitHub 保護，只在有 `HERDR_TRACKS_AGENT=1` 的 pane 生效。從 repo 路徑執行的 hook 不推斷管理角色。

在 Claude Code 的使用者或專案 `settings.json` 中，將下列設定加入現有的 `hooks.PreToolUse` 陣列。把 `<repo>` 換成 repo 的絕對路徑，並保留其他 hook 規則。

```json
{
  "hooks": {
    "PreToolUse": [
      {
        "matcher": "Bash",
        "hooks": [
          {"type": "command", "command": "python3 -I '<repo>/herdr-tracks/hooks/policy_guard.py'"}
        ]
      }
    ]
  }
}
```

移除這筆 command 即可停用。可與 [明確帳號 hook](../../skills/tdd-workflow/references/hooks.md) 並用；明確帳號 hook 由 init 以絕對路徑註冊在 `<ws>/.claude/settings.json`（#402、#622、#648）。Builder 的分支推送仍須使用 `push_branch.py`。

## 限制

判定只依賴可解析的 Bash 指令文字。範本會檢查常見的 `command`、`sudo`、`xargs`、`nohup`、`time` 包裝、`bash/sh -c` 的指令字串，以及命令替換。包裝程式的所有旗標組合、`xargs` 由輸入補上的參數、腳本內部、別名，以及從 Git 設定或目前分支推導的隱含推送目標，都超出檢查範圍。命令替換解析失敗或巢狀層數過深時，hook 會拒絕執行。其他工具與無法解析的 hook 輸入會放行。伺服器端應使用 ruleset 保護主線，並以帳號權限限制設定修改與管理員合併。

hook 會檢查 `exec`、`timeout`、`nice`、`stdbuf` 包裝，以及 `eval` 和 `zsh/dash -c` 的指令字串。Shell 保留字前綴後的指令也會被檢查。受保護的 GitHub API 端點以路徑或完整 HTTPS URL 表示時，皆套用相同的判定。

未加引號的 Shell 群組與程序替換會被拒絕。動態展開的指令名稱或推送 refspec 同樣會被拒絕。引號中的括號可作為一般參數。

claude 各角色的檔案編輯限制、寫測試者的 shell 寫檔限制、builder 的指令政策判定，以及驗收 tester、reviewer 與 researcher 的唯讀 shell 判定（`edit_scope_guard.py`，#428、#433、#470、#609、#1151）不需安裝：由 `lead_run` 經 `herdr_drive.py --edit-guard`、`--shell-guard` 在啟動時帶入，見 [hooks.md](../../skills/tdd-workflow/references/hooks.md)。
