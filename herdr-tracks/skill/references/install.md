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
