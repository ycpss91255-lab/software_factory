# 安裝到 `~/.claude/skills/`

skill 的唯一來源是 software_factory 的 `agent` 分支 `herdr-tracks/skill/`。`~/.claude/skills/herdr-tracks/` 只是安裝出來的副本，**以 repo 為準**；不要直接改安裝副本。

## 安裝與更新

1. 取得最新 `agent` 分支（新 clone，或既有 clone 先 `git fetch` 再 `git checkout agent` 與 `git merge --ff-only origin/agent`）。
2. 複製：`mkdir -p ~/.claude/skills/herdr-tracks && cp -r <clone>/herdr-tracks/skill/. ~/.claude/skills/herdr-tracks/`
3. 驗證：`diff -r <clone>/herdr-tracks/skill ~/.claude/skills/herdr-tracks`，輸出必須為空。

repo 刪除或改名的檔案不會被 `cp` 清掉；更新後 `diff -r` 若出現 `Only in ~/.claude/…`，確認是舊檔後手動刪除該檔，再重跑 `diff`。

## 範圍

- 只動 `~/.claude/skills/herdr-tracks/`。不修改 `~/.claude/settings.json`、hook 或其他 skill。
- hook 範本（`herdr-tracks/hooks/`）不自動安裝，由使用者決定（見 `references/hooks.md`）。
- 設定檔 `herdr-tracks.toml` 放在使用的專案內，只存帳號名稱，不存 token（見 `references/config.md`）。不放進安裝副本。

## 安裝後確認

在 Claude Code 輸入 `/herdr-tracks`，skill 應被載入。工具（`tools/`、`gates/`、`workflow/`）不在安裝副本內，仍從 clone 執行，路徑由 skill 的指示給出。

## 遠端機器

遠端不需要安裝 skill。工具由本機的 `herdr_drive.py` 以 `scp` 同步到遠端暫存目錄（見 `references/remote-windows.md`）。

## init 建立 issue 與 PR 模板（#228）

模板是 skill 的交付物（來源 `skill/templates/github/`，說明與 gh 實測見 `templates.md`），由 init 在**目標 repo** 建立，只在使用者同意時寫入：

1. 預覽（dry-run，預設，不寫任何東西）：`python3 -I herdr-tracks/tools/init_templates.py --target <ws>/src`。列出 `.github/ISSUE_TEMPLATE/` 的三個 forms、`config.yml`、`pull_request_template.md` 各自是缺少、相同或內容不同（附 diff）。預檢也會提示目標 repo 是否已有模板。
2. 問使用者是否同意；同意才加 `--apply`。只寫**缺少**的檔，已存在的檔**不覆蓋**（內容不同只列差異，由使用者決定要不要合併）。
3. 寫入位置不是預設分支：目標在預設分支時，工具另建 worktree 與分支（預設 `chore/herdr-tracks-templates`，在 `<ws>/worktree/init/<slug>/`，沒有 issue 所以第一層用途名 `init`）再寫入；`--branch` 指到預設分支或分支已存在一律拒絕。工具**不 commit、不 push、不開 PR**，只印出下一步：檢查變更、用 commit 範本 commit、以 builder 帳號 push、`body_lint.py pr` 通過後開 PR。
4. 與 org 標準的關係：這組模板不屬於 software_factory 或 org；是否提供給 software_factory 或放進 org 的 `.github` repo 當預設，由使用者決定，skill 不自行套用（見 `templates.md`）。

## init 框架與標記（#250）

安裝後的一次性設定用 `python3 -I herdr-tracks/tools/init.py --ws <ws>`：使用者在終端機直接執行即進入互動模式：先顯示計畫，逐項詢問（y／n／跳過），預覽將寫入的位置與內容，輸入 y 才寫入；同意只能來自終端機輸入，agent 環境（`HERDR_TRACKS_AGENT`）拒絕，agent 只能跑 dry-run 看計畫，再請使用者自行執行。無 TTY 時只 dry-run 並列待回答清單（結束碼 3）。`--apply --yes` 只保留給非互動腳本（CI、自動化），agent 環境一律拒絕，政策也 deny agent 執行（缺 `--yes` 會被拒絕）；細節見 `init-settings.md` 的「init 互動模式（#275）」。結果記在 `<ws>/.herdr-tracks/init.json`，skill 版本取自 `herdr-tracks/VERSION`。`<ws>` 不可在任何 git 工作樹內。註冊表介面、強制點與標記格式見 `init-settings.md`。
