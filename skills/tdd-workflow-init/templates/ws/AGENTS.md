# <name>_ws 的 harness 原則

本檔由 tdd-workflow-init 安裝在 `<name>_ws/`（`CLAUDE.md` 是指向本檔的連結），不屬於目標 repo；重跑 init 會核對內容，不要手改，要改請改 skill 來源再重跑 init。目標 repo 自己的規範在該 repo 的 `AGENTS.md`，兩者同時適用，衝突時以目標 repo 為準。

## 佈局

- coordinator 與 lead 從 `<name>_ws` 啟動；目標 repo 的位置記在 `.herdr-tracks/settings/target_dir.json`（預設 `src`），由 init 詢問。
- 目標 repo 只放 repo 本身的內容：harness（skill、hook、設定、本檔）一律在 `<name>_ws` 這層，不 commit 進目標 repo。
- 不在目標 repo 的工作樹直接修改或 commit；每個 issue 在 `worktree/<issue>/<slug>` 的 worktree 工作，暫存放 `.box/`。
- `.herdr-tracks/` 只由 init 與引導式設定寫入，agent 不改。

## 流程

- 日常流程依 `.agents/skills/tdd-workflow`；設定與重跑 init 依 `.agents/skills/tdd-workflow-init`。
- 改到行為的變更先有紅燈再實作，紅綠分開 commit。只有寫測試的 tester 可以評估後修改或刪除既有測試，非紅燈調整以 premise commit 在本文說明原因。其他角色不得修改、刪除或弱化測試。
- 只用 merge commit 合併，不 rebase、不 squash、不 force push 已推送的分支。
- gh 指令一律明確帶帳號（`GH_TOKEN=$(gh auth token --user <帳號>) gh …`）；hook 會擋下沒帶帳號的呼叫。
- 對外寫入、不可還原或本檔與 skill 沒寫到的重大事項，上報使用者決定。
