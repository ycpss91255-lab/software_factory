# worktree-tools

依 #26 的 workspace 佈局管理 worktree。目錄名依 owner 的決定使用隱藏的 `.worktree`（#26 原寫 `worktree`），可用環境變數 `WT_DIR_NAME` 覆寫：

```
<name>_ws/
├── src/                  只放最新 main，不在這裡修改或 commit
└── .worktree/<branch>/   一個分支一個 worktree（分支名的 / 轉為 -；目錄名可用環境變數 WT_DIR_NAME 覆寫，預設 .worktree）
```

## 建立（#35）

```
scripts/worktree-add.sh <name_ws> <branch>
scripts/worktree-add.sh <name_ws> --pr <編號>     # 審查他人 PR，需先設 GH_TOKEN
```

- 從 src 的最新 `main` 建立分支與 worktree，成功時在 stdout 印出路徑
- 分支名的 `/` 轉為 `-`（`feat/89-workflow` → `.worktree/feat-89-workflow`）
- 結束碼：`0` 成功；`1` 用法或前置條件錯誤；`2` 目錄名或分支衝突（如 `feat/foo` 與既有的 `feat-foo`）；`3` src 的本機 `main` 落後遠端（請先在 src 執行 `git pull --ff-only`）
- 不修改 src 的 `main`，不使用 `--force`
- `--pr` 會呼叫 `gh`，依 #99 必須帶明確帳號：`GH_TOKEN=$(gh auth token --user <帳號>) scripts/worktree-add.sh <name_ws> --pr 7`

## 清理（#36）

```
scripts/worktree-prune.sh <name_ws> [--dry-run]
scripts/worktree-prune.sh <name_ws> --branch <分支> --closed-unmerged   # PR 關閉但未合併時手動清理
```

- 判斷依據：`git branch --merged main`；刪除 worktree 目錄、本機分支，並 `git worktree prune`
- 安全條件：有未提交變更或未推送提交（本機有、任何遠端都沒有的提交）時不刪，輸出警告
- `--dry-run` 只列出將被刪除的項目，不改動任何內容
- `--closed-unmerged` 是唯一會用 `git branch -D` 的情形，必須搭配 `--branch` 明確指定，且仍遵守上述安全條件
- 只處理 `<name_ws>/.worktree`（或 `WT_DIR_NAME` 指定的目錄）底下的 worktree，從不動 `src` 與 `main`
- 觸發時機（`post-merge` hook、`gh pr merge` 後同步 src）由 #37、#38 負責

## 測試

無 bats 時以 python unittest 驅動 shell 腳本；測試在臨時目錄建立假的 `<name>_ws` 與本機 bare remote，不連 GitHub：

```
cd worktree-tools/tests && PYTHONPATH=. python3 -m unittest discover -s . -v
```
