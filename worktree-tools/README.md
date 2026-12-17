# worktree-tools

依 #26 的 workspace 佈局管理 worktree；結構依 #238 對齊 agent_harness 的「Repo location and worktrees」：

```
<name_ws>/
├── src/                          只放最新預設分支，不在這裡修改或 commit
├── worktree/<issue>/<slug>/      一個 issue 可有多個 worktree；第二層（slug）一定要有
└── .box/                         暫存，與 worktree 並存
```

第一層是 issue 編號（沒有 issue 時用用途名，如 `adr-0010`），第二層 slug 取分支描述的部分：分支 `fix/1073-review` → `worktree/1073/review`。同 issue 整個資料夾一次清理。

## 建立（#35、#238）

```
scripts/worktree-add.sh <name_ws> <branch> [--issue <編號|用途名>] [--slug <名稱>]
scripts/worktree-add.sh <name_ws> --pr <編號> [--issue ..] [--slug ..]   # 審查他人 PR，需先設 GH_TOKEN
scripts/worktree-add.sh <name_ws> --check-path <路徑>                    # 只檢查路徑是否符合佈局，不建立任何東西
```

- 從 src 的最新預設分支建立分支與 worktree，成功時在 stdout 印出路徑
- 路徑由分支推得：`<type>/<編號>-<描述>` → `worktree/<編號>/<描述>`（描述中的 `/` 轉 `-`；沒有描述如 `fix/42` → `worktree/42/fix`）。分支不含編號時必須明確給 `--issue`（可再給 `--slug`）
- **硬規則**：路徑必須是 `<name_ws>/worktree/<issue>/<slug>` 恰好兩層；不符合（含 `..`、不合法名稱、`WT_DIR_NAME` 設成 `worktree` 以外的值）一律拒絕，訊息含原因與正確範例
- 結束碼：`0` 成功；`1` 用法或前置條件錯誤（含分支不含編號又沒給 `--issue`）；`2` 目錄名或分支衝突（同 issue 同 slug 已存在，或過渡期舊位置 `.worktree/<分支>` 已有同分支的 worktree）；`4` 路徑或 issue／slug 不符合佈局。src 的本機預設分支落後遠端時不失敗：改從 `origin/<base>` 建立（新分支不追蹤遠端），在標準錯誤警告，src 不變動（#481）
- 不符合佈局時結束碼 4（建立前與 `--check-path` 都檢查）
- 不修改 src 的預設分支，不使用 `--force`
- `--pr` 會呼叫 `gh`，依 #99 必須帶明確帳號：`GH_TOKEN=$(gh auth token --user <帳號>) scripts/worktree-add.sh <name_ws> --pr 7`

## 清理（#36、#238）

```
scripts/worktree-prune.sh <name_ws> [--dry-run]
scripts/worktree-prune.sh <name_ws> --issue <編號> [--dry-run]            # 同 issue 整個資料夾一次清理
scripts/worktree-prune.sh <name_ws> --branch <分支> --closed-unmerged   # PR 關閉但未合併時手動清理
```

- 判斷依據：`git branch --merged <預設分支>`；刪除 worktree 目錄、本機分支，並 `git worktree prune`
- 安全條件：有未提交變更或未推送提交（本機有、任何遠端都沒有的提交）時不刪，輸出警告；`--issue` 對未併入的 worktree 也只警告保留
- 整組清理後，空的 `worktree/<issue>/` 以 `rmdir` 移除（只移除空資料夾，不遞迴刪除、不用 `rm -rf`；移除後驗證路徑已不存在，輸出「已移除空資料夾：…」）
- `--dry-run` 只列出將被刪除的項目，不改動任何內容
- `--closed-unmerged` 是唯一會用 `git branch -D` 的情形，必須搭配 `--branch` 明確指定（不能搭配 `--issue`），且仍遵守上述安全條件
- 已併入只看本機預設分支，本工具不 fetch；本機未 pull 時會判未併入並保留（`cleanup.py` 確認合併後會先 `git merge --ff-only` 快轉，#372）
- 過渡期：同時處理新的 `<name_ws>/worktree/` 與舊的 `<name_ws>/.worktree/<分支>`（舊根目錄名可用 `WT_DIR_NAME` 覆寫，只影響舊結構）；`--issue <n>` 也會處理分支屬於該 issue 的舊 worktree。從不動 `src` 與預設分支
- 觸發時機（`post-merge` hook、`gh pr merge` 後同步 src）由 #37、#38 負責

## 測試

無 bats 時以 python unittest 驅動 shell 腳本；測試在臨時目錄建立假的 `<name>_ws` 與本機 bare remote，不連 GitHub：

```
cd worktree-tools/tests && PYTHONPATH=. python3 -m unittest discover -s . -v
```

每個子行程（git 與腳本）有逾時，預設 120 秒，可用環境變數 `WT_TEST_TIMEOUT`（秒）調整；逾時即失敗、指出指令，並結束該子行程 session 內的所有行程（#669）。
