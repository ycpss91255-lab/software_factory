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

## 測試

無 bats 時以 python unittest 驅動 shell 腳本；測試在臨時目錄建立假的 `<name>_ws` 與本機 bare remote，不連 GitHub：

```
cd worktree-tools/tests && PYTHONPATH=. python3 -m unittest discover -s . -v
```
