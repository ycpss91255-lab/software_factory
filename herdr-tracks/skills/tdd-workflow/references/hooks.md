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
這個 hook 只擋「缺明確帳號的 gh」。更完整的允許與禁止範圍（push 主線、`--admin`、改 repo 設定、`rm` 的範圍等）由 `boundaries.md` 的政策檔定義；hook 要套用政策時，呼叫 `policy.decide_command(...)`，或用命令列 `python3 -I shared/policy.py check-command --role <角色> "<指令>"`（結束碼 0＝允許、2＝禁止、3＝未涵蓋）。預檢會檢查本 hook 是否已安裝（唯讀）。

# hook 範本：保護主線與 GitHub 設定（#157）

`hooks/protect.py` 在 `HERDR_TRACKS_AGENT=1` 的 Claude Code pane 檢查 Bash 指令，可與帳號檢查並用。

| 指令 | 結果 |
|---|---|
| 一般 feature 分支推送、`gh pr create`、`gh pr merge --merge` | 此 hook 放行，其他政策仍可擋下 |
| `gh pr merge --admin` | 擋下 |
| 目標為 `agent` 或 `main` 的推送、可能包含主線的批次推送、強制推送 | 擋下 |
| `gh api` 寫入，或存取 ruleset、分支保護、設定端點 | 擋下 |

擋下時以結束碼 2 回報，stderr 只寫固定理由。請保留 repo 中的 `hooks/` 與 `shared/` 相對位置。

## 安裝

在 Claude 的使用者或專案 `settings.json` 中，為 `hooks.PreToolUse` 的 `Bash` matcher 新增下列 command。把 `<repo>` 換成 repo 的絕對路徑，並保留既有的 hook。

```json
{ "type": "command", "command": "python3 -I \"<repo>/herdr-tracks/hooks/protect.py\"" }
```

## 限制

此範本是本機輔助檢查。它只讀取 Bash 工具交給 hook 的指令文字，無法解析 Git 設定推導出的預設推送目標、shell 別名或腳本內的呼叫。請以伺服器端 ruleset、合併佇列及帳號權限保護主線與設定。

# hook 範本：no_edit_guard 擋下編輯與刪除 issue、PR、留言（#224）

`hooks/no_edit_guard.py` 是檢查內容編輯與刪除的 PreToolUse hook。

| 指令 | 結果 |
|---|---|
| `gh issue／pr edit`，旗標只有 `--add-label`、`--remove-label`、`--add-assignee`、`--remove-assignee`、`--add-reviewer`、`--remove-reviewer`、`--add-project`、`--remove-project`、`--milestone`、`--remove-milestone`、`-R` | 放行 |
| `gh pr edit` 的 `--base <分支>`、`--base=<分支>`、`-B <分支>`（只改目標分支，**基底不算內容**，#231），可與上面的放行旗標並用 | 放行 |
| `gh pr edit --base` 與 `--title`、`--body`、`--body-file`、`-t`、`-b`、`-F` 或未知旗標混用；`gh issue edit --base`（issue 沒有基底）；`gh api -X PATCH …/pulls/N`（即使只帶 `base`） | 擋下（改基底只走 `gh pr edit --base`） |
| `gh issue／pr edit` 帶 `--title`、`--body`、`--body-file` 或任何不在上面清單的旗標 | 擋下 |
| `gh issue／pr comment --edit-last`、`--delete-last` | 擋下 |
| `gh api` 以 PATCH／PUT／DELETE 打 issues、pulls、comments、reviews；或對 `…/issues/N`、`…/comments/ID` 帶 `-f`／`-F`／`--input` | 擋下 |
| `gh api graphql` 的 update／delete Issue、IssueComment、PullRequest、PullRequestReview 等 mutation | 擋下 |
| 新增留言、建立 issue／PR、標籤與指派、唯讀查詢、非 Bash 工具 | 放行 |
| 輸入不是合法 JSON、Bash 指令不是字串、含 `gh` 但無法解析 | 擋下（**fail-closed**，與 `gh_explicit_account.py` 的 fail-open 相反） |

## 安裝（由你自己做）
在 `settings.json` 的 `hooks.PreToolUse`（matcher `Bash`）加一筆 command：`python3 -I <repo>/herdr-tracks/hooks/no_edit_guard.py`，可與其他 hook 並存。與 `gh_explicit_account.py` 不同，它**不看** `HERDR_TRACKS_AGENT`：裝在哪個 session 就在哪個 session 生效（包含使用者的主 session）。擋下時結束碼 2、原因寫到 stderr。

## 限制
- 以指令文字判斷：腳本內部、別名、拼接出來的 gh 呼叫看不到；`bash -c`、`eval` 與巢狀只解包到有限層數。
- 只攔 Bash 工具；網頁介面或其他工具的編輯不在範圍。
- 真正的保護是規則加政策檔（`policy.default.toml` 的 deny 規則，供 approvals 與預檢使用）；hook 是輔助。
