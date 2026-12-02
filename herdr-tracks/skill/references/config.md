# 設定檔（herdr-tracks.toml）

範例：`config.example.toml`。設定檔只存名稱與路徑，不存任何 token，可放進 git。

```toml
[roles]                 # 誰負責什麼：claude / codex / agy
coding    = "codex"     # 實作
supervise = "claude"    # 監督實作中的 agent
review    = "claude"    # PR review
triage    = "claude"    # issue / PR 審核
research  = "agy"       # 研究查詢

[forge]
type = "github"         # github | gitlab（gitlab 尚未實作）
host = "github.com"
repo = "owner/repo"

[forge.accounts]        # 角色 → 帳號
admin      = "..."      # 開 issue、設 sub-issue、驗收、合併
supervisor = "..."      # 監督 agent、寫 review 與進度留言（pull-only）
builder    = "..."      # 實作、push 到 fork、開 PR（pull-only）

[forge.min_permission]  # 可省略；各角色對 repo 的最低權限（NONE<READ<TRIAGE<WRITE<MAINTAIN<ADMIN）
# admin      = "MAINTAIN" # 預設
# supervisor = "READ"     # 預設
# builder    = "READ"     # 預設；另外要求 builder 帳號下有該 repo 的 fork 且有 WRITE

[machine]               # 可省略；要在遠端跑才填
label       = "Windows"                 # herdr machine add 時的 --label
ssh_target  = "user@host"
ssh_key     = "~/.ssh/id_ed25519_herdr"
remote_home = "C:/Users/<user>"
```

## 角色分配

- 預設：codex 實作、claude 監督與 review／issue 審核、agy 研究。
- 使用者可改，例如 agy 實作、codex review、claude 審核 issue／PR；沒寫的角色用預設值。
- 角色名只能是 `coding`、`supervise`、`review`、`triage`、`research`；agent 只能是 `claude`、`codex`、`agy`，否則 `tools/roles.py` 的 `load_roles` 丟出清楚的錯誤。
- `herdr_drive.py --kind <claude|codex|agy>` 依角色啟動對應 agent（預設 claude，行為不變）；各 agent 的啟動參數、批准按鍵與 blocked 特徵見 `agents.md`。
- 預檢只檢查被設定用到的 agent CLI（加上 claude）。
- 流程腳本（Workflow）把角色接到 `--kind` 的部分屬於 #89，尚未完成。

## forge 帳號

- 帳號角色對應的最低權限（預檢會檢查，可用 `[forge.min_permission]` 覆寫）：admin 需 MAINTAIN 以上（連結 sub-issue、合併）；supervisor、builder 為 pull-only（READ 即可），builder 的 PR 從自己的 fork 開，所以 builder 帳號下要有該 repo 的 fork 且對 fork 有 WRITE。token 還需要 `repo`（或 `public_repo`）scope。
- agent 在 herdr pane 的帳號：啟動前在 pane 內 `export GH_TOKEN=$(gh auth token --user <supervisor>)`（遠端為 PowerShell：`$env:GH_TOKEN=(gh auth token --user <supervisor>)`，由遠端自己的 gh 取得）。
- 目前只支援 GitHub。GitLab（`glab`）需抽象層、每角色以 `GITLAB_TOKEN`／`GITLAB_HOST` 在單一行程內指定、PR 改稱 MR、sub-issue 為 work item／epic（#91，尚未實作）。
