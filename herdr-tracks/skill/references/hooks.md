# hook 範本：agent pane 內缺明確帳號的 gh 一律擋下（#101）

**只是範本**：這個 skill 不會替你安裝，也不修改你的任何 Claude 設定檔；要不要啟用由你決定。

## 做什麼
`hooks/gh_explicit_account.py` 是 Claude Code 的 PreToolUse hook。只在 agent 角色的 pane 生效（`herdr_drive.py` 啟動 pane 時設 `HERDR_TRACKS_AGENT=1`），其他 session 不受影響：

| 情況 | 結果 |
|---|---|
| 指令沒有 gh 的資源類子命令（`gh auth …`、`gh --version`、`git …`） | 放行 |
| 指令自己帶 `GH_TOKEN=<值>`，或 pane 環境已有 `GH_TOKEN` | 放行 |
| 指令把 `GH_TOKEN` 清掉（`env -u GH_TOKEN`、`unset GH_TOKEN`、`GH_TOKEN=`） | 擋下 |
| 以上都不是（沒有帳號可用） | 擋下，並提示 `GH_TOKEN=$(gh auth token --user <帳號>) gh …` |
| 輸入不是合法 JSON、或不是 Bash 工具 | 放行（fail open） |

擋下時結束碼 2、說明寫到 stderr。

## 安裝（由你自己做）
在你的 `~/.claude/settings.json`（或專案的 `.claude/settings.json`）加入：

```json
{
  "hooks": {
    "PreToolUse": [
      { "matcher": "Bash", "hooks": [ { "type": "command", "command": "python3 -I <repo>/herdr-tracks/hooks/gh_explicit_account.py" } ] }
    ]
  }
}
```

`<repo>` 換成本 repo 的實際路徑。可與既有的全域 hook 並存（例如 `gh issue create` 必須帶 `--label` 與 `--body-file` 的檢查）：各自獨立判斷，任何一個擋下就會擋下。

## 停用
- 移除上面那段設定；或
- 暫時不想擋：不要在該 pane 設 `HERDR_TRACKS_AGENT`（這個變數只由 `herdr_drive.py` 啟動的 pane 設定）。

## 限制
- 以指令文字判斷，行內引號中的 `gh …` 也可能被當成呼叫（偏保守）
- 只攔 Bash 工具；其他方式（例如腳本內部呼叫 gh）要靠預檢的 `ghscan` 掃描
- 只在本機 Claude session 生效；遠端電腦要在遠端自己安裝

## 與操作邊界政策的關係（#161）
這個 hook 只擋「缺明確帳號的 gh」。更完整的允許與禁止範圍（push 主線、`--admin`、改 repo 設定、`rm` 的範圍等）由 `boundaries.md` 的政策檔定義；hook 要套用政策時，呼叫 `policy.decide_command(...)`，或用命令列 `python3 -I tools/policy.py check-command --role <角色> "<指令>"`（結束碼 0＝允許、2＝禁止、3＝未涵蓋）。預檢會檢查本 hook 是否已安裝（唯讀）。
