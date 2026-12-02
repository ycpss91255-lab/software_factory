---
name: herdr-tracks
description: 以 herdr 平行開發多個 issue 的完整流程（研究→實作→review→修正→回報）。先預檢 herdr、agent CLI、forge 帳號、遠端機器與 SSH 金鑰，再依使用者指定的角色分配啟動。使用者輸入 /herdr-tracks 或要求「平行跑多個 issue、codex/agy/claude 分工」時使用。
---

# herdr-tracks（原型）

工具目錄：`~/agent_workflow`（`tools/preflight.py`、`tools/herdr_drive.py`、`config.example.toml`）。
流程腳本：Workflow `codex-herdr-tracks`（目前在 `~/seggpt_ws/.claude/workflows/`，角色寫死為 codex 實作／claude 監督／agy 研究；角色參數化尚未完成）。

## 步驟

1. **設定檔**：找專案內的 `herdr-tracks.toml`；沒有就以 `~/agent_workflow/config.example.toml` 為底，和使用者確認：
   - 角色分配 `[roles]`：coding / review / triage / research 各由哪個 agent（claude、codex、agy）負責
   - forge 帳號 `[forge.accounts]`：admin / supervisor / builder 各用哪個帳號（只存帳號名，絕不存 token）
   - 是否跑遠端機器 `[machine]`
2. **預檢（唯讀）**：`python3 -I ~/agent_workflow/tools/preflight.py <config.toml>`。有 ✗ 就列出「→」後的補法給使用者，由使用者決定；不要自行改 SSH 授權、`~/.bashrc` 或登入帳號。全過才往下。
3. **啟動**：向使用者確認 issue 清單與 track 分法，再以 Workflow 工具執行 `codex-herdr-tracks`，args 依設定檔組出。使用者輸入本 skill 即視為同意多 agent 流程。
4. **遠端**：`herdr_drive.py` 加 `--machine <label> --ssh-target <user@host> --ssh-key <路徑> --remote-home <絕對路徑> --remote-box <遠端工作目錄內的相對路徑>`。`--remote-box` 必須在遠端 agent 的 cwd 底下，否則會跳「讀取工作目錄外」的權限提示而 blocked。遠端的信任資料夾提示要使用者自己按。

## 規則

- 每個 gh 呼叫以 `GH_TOKEN=$(gh auth token --user <acct>)` 指定帳號，不用 `gh auth switch`；token 不寫入檔案、不傳到遠端。
- TDD（先紅後綠）、單一職責 commit、一 issue 一 PR、agent 命名 `i<issue>-<role>-<task>`、一 issue 一 herdr tab。
- 明顯不可行就把原因記在 issue 並停止。
- 目前只支援 GitHub；GitLab 尚未實作。
