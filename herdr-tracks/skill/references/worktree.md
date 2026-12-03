# 一個 workflow 一個 worktree（#105，佈局沿用 #26）

## 佈局

```
<name>_ws/
├── src/                      只放最新預設分支（多數 repo 是 main；software_factory 是 agent）；不在這裡修改或 commit
└── .worktree/<branch>/       一個 issue 一個 worktree（分支名的 / 轉為 -）
```

- worktree 目錄名預設是隱藏目錄 `.worktree`（owner 於 #26 留言決定：給 agent 與腳本用，人不需要看到）。git 本身沒有 `.worktree` 的慣例，只在 `.git/worktrees/` 放內部紀錄，目錄位置可自由決定。
- 目錄名是單一可覆寫的值：workflow 的 `wtDir`、腳本的環境變數 `WT_DIR_NAME`、預檢的 `[workspace] worktree_dir`，預設都是 `.worktree`。
- 不在 `<name>_ws/` 之外建立 worktree；`.worktree` 在 `<name>_ws/` 底下、不在 `src` 這個 repo 內，所以不需要 `.gitignore`。

## 分支與目錄命名

一個 workflow 只負責一個 issue → 一條 feature branch：`<type>/<issue>-<slug>`。

| 欄位 | 規則 | 例 |
|---|---|---|
| `type` | `feat`、`fix`、`docs`、`chore`、`test`、`refactor`（issue 的 `branchType`，預設 `feat`） | `feat` |
| `slug` | 小寫英數與 `-` | `onnx-export` |
| 分支 | `<type>/<issue>-<slug>` | `feat/35-onnx-export` |
| 目錄 | 分支名的 `/` 轉 `-` | `<name>_ws/.worktree/feat-35-onnx-export` |

不合規的 `slug`、`branchType`、`wtDir` 會讓 workflow 直接報錯（dry-run 也一樣）。

## workflow 怎麼用

啟動 args（欄位完整說明見 `workflow/codex-herdr-tracks.js` 檔頭）：

| 欄位 | 意義 | 預設 |
|---|---|---|
| `ws` | `<name>_ws` 路徑 | `cwd` |
| `wtDir` | worktree 目錄名 | `.worktree` |
| `wtAdd` | `worktree-tools/scripts/worktree-add.sh`（#35） | 沒給就用等價的 `git worktree add … origin/<base>` |
| `wtPrune` | `worktree-tools/scripts/worktree-prune.sh`（#36） | 沒給就用 `git worktree remove` 加 `git branch -d` |
| `repoDir` | `src` 的路徑 | `<ws>/src` |

- supervisor 在 builder 啟動前建立 worktree，builder 的 pane `--cwd` 就是該 worktree，不碰 `src`。
- dry-run 的計畫列出 `worktree`（`branch`、`dirName`、`path`、`src`、`add`）與 `cleanup`（`command`、`when`），不啟動任何 agent。
- 大型 issue（有 `subIssues`）與研究 issue 不建立 worktree。
- 本機的自訂目錄名會以 `WT_DIR_NAME=<名稱>` 傳給腳本；解析後的預設分支（`--base`，或設定檔 `default_branch`，或 repo 預設分支）會以 `WT_BASE=<分支>` 傳給 `worktree-add.sh`（#185）；遠端 shell 不一定是 posix（Windows 為 PowerShell／cmd），不加環境變數前綴，改在遠端用該機的設定處理。

## 預設分支（#185）

`worktree-add.sh` 與 `worktree-prune.sh` 都不寫死 `main`：`WT_BASE` 優先；沒有時取 `src` 的 `origin/HEAD`（一般 clone 會有）；仍取不到就以結束碼 1 報錯並說明補法（設定 `WT_BASE=<分支>`，或在 `src` 執行 `git remote set-head origin -a`），不猜分支。software_factory 的預設分支是 `agent`。

## merge 後清理

PR 以 merge commit 合併後，由 admin 執行計畫裡的 `cleanup.command`：

```
<worktree-prune.sh> <name>_ws --branch <type>/<issue>-<slug>
```

- 只清已併入預設分支的 worktree 與本機分支；有未提交變更或未推送提交的不刪（#36）。
- 預設不用 `--closed-unmerged`（PR 關閉未合併才手動用）。
- 不使用 `rm`；每個 git 步驟有逾時（`WT_TIMEOUT`，預設 60 秒）；被鎖定的、有程序占用而逾時的、有未提交或未推送內容的都保留並在 stderr 說明原因；目錄已消失的只清登記（#161，細節見 `boundaries.md`）。
- 目前沒有自動觸發：#37（`post-merge` hook）與 #38（`gh pr merge` 後同步 `src`）實作後才會自動；在那之前，merge 後手動執行上面的指令。

## 暫存位置（#211）

driver、lead、coordinator 的暫存（`*.task.md`、`*.schema.json`、結果與狀態檔、`lead-<n>.report`、核准稽核檔）一律放 `<ws>/.box`（`herdr_drive.default_box(ws)`），`<ws>` 本身不是 git 工作樹，所以 `src` 與各 worktree 保持乾淨。`--box` 指到 git 工作樹內時 driver 會在 stderr 警告。舊版預設 `<ws>/src/.cache/agents` 會讓預檢報「src 有未提交變更」，並提示搬移；**工具不會自動刪除**舊資料夾，請確認沒有進行中的任務後自行搬到 `<ws>/.box`。

## 遠端機器

遠端用同樣的佈局，路徑以遠端的 `ws` 為準（例如 `C:/<ws>`）；`wtAdd`／`wtPrune` 要填遠端上的路徑。預檢的佈局檢查只檢查本機的 `ws_dir`；遠端佈局檢查尚未涵蓋。

## 預檢

設定檔有 `[workspace] ws_dir` 才檢查（唯讀，不建立目錄、不改 index）：`src` 是 git 工作樹、`src` 在預設分支（`[workspace] default_branch` 優先，否則以 admin 帳號查 repo，#165；查不到標「無法判定」不算失敗）且沒有未提交變更、所有 worktree 都在 `.worktree` 底下、目錄名與分支名一致。補法見 `preflight.md`。
