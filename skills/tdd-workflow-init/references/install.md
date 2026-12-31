# skill 裝在 repo（#388）

## 委託升級（#1083、#1094）

1. **首次從舊版升級**。來源 clone 更新後，使用者在終端機執行 `python3 -I <clone>/herdr-tracks/init/init.py --ws <ws> --config <config> --apply --grant-upgrade`。先回答缺少的設定，核對更新檔案、工作區和目標目錄的信任、hook 雜湊及委託範圍，再輸入一次 `yes`。安裝和信任都完成後才寫入委託。失敗時依訊息檢查已完成的步驟，修正後重跑，已寫入的檔案可能保留。
2. **後續升級**。coordinator 在來源 clone 更新到整合分支後執行 `python3 -I <clone>/herdr-tracks/init/init.py --ws <ws> --config <config> --delegated-upgrade`。若有新設定待選、需重新信任 Codex hook、檔案衝突或變更超出委託範圍，升級會停止。請使用者檢查提示，必要時重新執行第一步。
3. **撤回**。使用者在終端機執行 `python3 -I <clone>/herdr-tracks/init/init.py --ws <ws> --revoke-upgrade` 並輸入 `yes`。這只撤回後續升級權限，保留既有安裝和信任。

使用者可在終端機以 `python3 -I <clone>/herdr-tracks/init/init.py --ws <ws> --grant-upgrade` 建立委託，改用 `--revoke-upgrade` 即可撤回。委託只涵蓋程式、skill、hook 註冊與說明檔，不含重新信任。coordinator 使用 `--delegated-upgrade` 從設定的整合分支升級。程式先備份並印出還原指令，使用者可在終端機執行該指令並確認還原。

安裝程式以 `guided.is_agent()` 檢查 `HERDR_TRACKS_AGENT`，拒絕標記為下層角色的執行者。這個標記只用來避免誤用，無法防止執行者刻意清除標記。lead 與 coordinator 的環境都沒有這個標記，安裝程式無法區分兩者。政策只允許 coordinator 執行委託升級，成功紀錄 `<ws>/.herdr-tracks/upgrades.jsonl` 中的 `actor=coordinator` 表示委託角色，無法單憑這個欄位確認執行者身分。

## 安裝位置

> #622 起，init 的 `ws-harness` 項目把兩個 skill 裝在 `<ws>/.agents/skills`（`<ws>/.claude/skills` 連結到它），不再放進目標 repo，也不對目標 repo 開 PR；目標 repo 的位置由 init 題目 `target-repo` 記錄。細節見 `init-settings.md`「ws 層 harness 與目標 repo（#622）」。

兩個 skill 的實際檔案由 init 複製到 `<ws>/.agents/skills/`（跨 agent 共用位置，#382 owner 決定），**不安裝到全域 `~/.claude/skills/`**。`<ws>/.claude/skills` 是指向 `.agents/skills` 的相對連結，讓從 `<ws>` 啟動的 Claude Code 讀得到；worker 由 herdr_drive 以 `--add-dir <ws>` 載入（#623）。

| 實際檔案 | claude 讀取位置 | 指令 | 用途 |
|---|---|---|---|
| `<ws>/.agents/skills/tdd-workflow-init/` | `<ws>/.claude/skills/tdd-workflow-init`（經資料夾連結） | `/tdd-workflow-init` | 一次性設定（第一次設定、設定缺項、預檢失敗） |
| `<ws>/.agents/skills/tdd-workflow/` | `<ws>/.claude/skills/tdd-workflow`（經資料夾連結） | `/tdd-workflow` | 日常平行跑 issue（只預檢、不做設定） |

兩個 skill 的 `version` 都等於 `<clone>/herdr-tracks/VERSION`，由測試強制。

## software_factory 本身（#648）

software_factory 視同一般目標 repo（#621 決定）：skill 的**原始碼**在 repo 根的 `skills/<名稱>/`（產品路徑，不是 CLI 會自動載入的位置），init 從這裡複製到 `<ws>/.agents/skills`。repo 不放 `.agents/skills`、`.claude/skills` 或註冊 hook 的 `.claude/settings.json`，避免在 worktree 中與 `<ws>` 安裝的版本同名重複載入（#621 第 10 點）。改了 skill 原始碼要重跑 init 才會更新 `<ws>` 的版本；`tests/test_skill_source_dir.py` 檢查原始碼位置與 init 的安裝來源。

## 其他目標 repo

目標 repo 不是 software_factory 時做法相同：由 init 的 `ws-harness` 項目把兩個 skill 裝在 `<ws>/.agents/skills`，不寫進目標 repo、不對目標 repo 開 PR。舊的「以 PR 把 skill 放進目標 repo」工具已移除（#653），不要把 harness commit 進目標 repo；skill 更新後重跑 init 的 `ws-harness` 項目即可。

## 全域不得有同名 skill

Claude Code 的優先順序是 enterprise > personal（全域）> project：全域 `~/.claude/skills/`（有設 `CLAUDE_CONFIG_DIR` 時是 `$CLAUDE_CONFIG_DIR/skills/`）留有 `tdd-workflow` 或 `tdd-workflow-init`，會蓋過分支上的版本。

- 預檢 `use/preflight.py` 的「全域 skill 不得與 repo 內 skill 同名」一列：有同名項目（含壞掉的連結）就 ✗（#388，程式強制：`preflight.check_global_skills`，繞過測試在 `tests/test_skill_in_repo.py`）。
- `coordinator.py dispatch` 與 `lead_run.py` 共用的 use 預檢（`use_check.gate`）同樣擋下，結束碼 6，不會因為沒跑 `preflight.py` 而漏掉。
- 由使用者自行移除：`rm -r ~/.claude/skills/tdd-workflow ~/.claude/skills/tdd-workflow-init`（本流程與 agent 不動使用者家目錄；移除前確認裡面沒有自己加的檔）。
- 舊版的 `~/.claude/skills/herdr-tracks/`（指令 `/herdr-tracks`，#287 改名）同樣由使用者自行移除，不建議保留。已經跑過舊版 init 的 `<ws>` 不用重做：`init.json` 格式沒變。

## 啟動位置

main session（coordinator）與 lead 一律在 `<name>_ws` 啟動（#620），skill 從 init 安裝的 `<ws>/.claude/skills` 載入。lead 由 `coordinator.py dispatch` 依 `--ws` 開在 `<ws>`，`src` 會被拒；見 tdd-workflow skill 的 `references/coordinator.md`。

## 範圍

- 不寫入 `~/.claude/`（skill、`settings.json`、hook 都不動）；全域殘留只由預檢提示，由使用者移除。
- init 的 `ws-harness` 會在 `<ws>/.claude/settings.json` 和 `<ws>/.codex/hooks.json` 註冊 `gh_explicit_account.py` 與 `no_edit_guard.py`。請勿在全域 `~/.claude/settings.json` 重複註冊。預檢發現帳號檢查重複時只會警告，請自行移除全域的重複項目。詳見 tdd-workflow 的 `references/hooks.md`。
- 設定檔 `herdr-tracks.toml` 放在使用的專案內，只存帳號名稱，不存 token（見 tdd-workflow skill 的 `references/config.md`）。

## 安裝後確認

在 `<ws>/src` 啟動 Claude Code，輸入 `/tdd-workflow-init` 與 `/tdd-workflow`，兩個 skill 都應被載入；兩者的觸發情境不重疊（init：第一次設定、設定缺項；use：平行跑 issue）。程式（`init/`、`use/`、`shared/`、`gates/`）仍從 clone 執行，路徑由 skill 的指示給出；`shared/` 是兩個 skill 共用的程式目錄，沒有 SKILL.md，不是第三個 skill。

## 遠端機器

遠端不需要安裝 skill。工具由本機的 `use/herdr_drive.py` 以 `scp` 同步到遠端暫存目錄（見 tdd-workflow skill 的 `references/remote-windows.md`）。

## init 建立 issue 與 PR 模板（#228）

模板是 skill 的交付物（來源 `.agents/skills/tdd-workflow-init/templates/github/`，說明與 gh 實測見 tdd-workflow skill 的 `references/templates.md`），由 init 在**目標 repo** 建立，只在使用者同意時寫入：

1. 預覽（dry-run，預設，不寫任何東西）：`python3 -I <clone>/herdr-tracks/init/init_templates.py --target <ws>/src`。列出 `.github/ISSUE_TEMPLATE/` 的三個 forms、`config.yml`、`pull_request_template.md` 各自是缺少、相同或內容不同（附 diff）。預檢也會提示目標 repo 是否已有模板。
2. 問使用者是否同意；同意才加 `--apply`。只寫**缺少**的檔，已存在的檔**不覆蓋**（內容不同只列差異，由使用者決定要不要合併）。
3. 寫入位置不是預設分支：目標在預設分支時，工具另建 worktree 與分支（預設 `chore/herdr-tracks-templates`，在 `<ws>/worktree/init/<slug>/`，沒有 issue 所以第一層用途名 `init`）再寫入；`--branch` 指到預設分支或分支已存在一律拒絕。工具**不 commit、不 push、不開 PR**，只印出下一步：檢查變更、用 commit 範本 commit、以 builder 帳號 push、`body_lint.py pr` 通過後開 PR。
4. 與 org 標準的關係：這組模板不屬於 software_factory 或 org；是否提供給 software_factory 或放進 org 的 `.github` repo 當預設，由使用者決定，skill 不自行套用（見 tdd-workflow skill 的 `references/templates.md`）。

## init 框架與標記（#250）

安裝後的一次性設定用 `python3 -I <clone>/herdr-tracks/init/init.py --ws <ws>`：使用者在終端機直接執行即進入互動模式：預設一次說明全部項目（寫入什麼、寫到哪、為何必要），需要的數值在同一輪回答（Enter 採用建議值），最後只問一次「全部套用？[y/N]」，只有 y 才寫入；輸入 `e` 改為逐項確認（#400）。逐項確認時先顯示計畫，逐項詢問（一般項目提示 `[Y/n/s]`，只按 Enter 等同 y；高風險同意如沙箱的 `agree-non-rootless` 由 `explicit_consent` 強制，必須親手輸入、Enter 不算），預覽將寫入的位置與內容，最後確認提示 `[Y/n]`（Enter 或 y 才寫入）；Enter 預設只在 TTY 生效；同意只能來自終端機輸入，agent 環境（`HERDR_TRACKS_AGENT`）拒絕，agent 只能跑 dry-run 看計畫，再請使用者自行執行。無 TTY 時只 dry-run 並列待回答清單（結束碼 3）。`--apply --yes` 只保留給非互動腳本（CI、自動化），agent 環境一律拒絕，政策也 deny agent 執行（缺 `--yes` 會被拒絕）；細節見 `init-settings.md` 的「init 互動模式（#275）」。結果記在 `<ws>/.herdr-tracks/init.json`，skill 版本取自 `<clone>/herdr-tracks/VERSION`。`<ws>` 不可在任何 git 工作樹內。註冊表介面、強制點與標記格式見 `init-settings.md`。

## 用 `init_launch.py` 準備 init 指令（#292）

使用者不必自己貼很長的指令：agent 先跑不帶 `--apply` 的 dry-run 念出計畫，再執行 `python3 -I <clone>/herdr-tracks/init/init_launch.py --ws <ws> --config <config> --herdr`，把完整的單行指令（`python3 -I <clone>/herdr-tracks/init/init.py --ws <ws> --config <config>`，絕對路徑、shell 安全引號）放進目前 herdr workspace 的 `init` tab 輸入列：已有 `init` tab 就重用並開一個新的普通 pane（不打進既有 pane），沒有就新建；不搶焦點（`--no-focus`）、不按 Enter。請使用者切到 `init` tab 按 Enter 進入互動模式；完成後 agent 以 `python3 -I <ws>/.herdr-tracks/app/use/use_check.py --ws <ws> --config <config>` 驗證。

- 預設 `--print`：只印單行指令（不含換行、不含 `--apply`／`--yes`）。`--herdr` 才動 herdr；herdr 不可用、不在 herdr 內或任何呼叫失敗，退回只印指令（結束碼 0，原因寫 stderr）。
- 程式強制：腳本不寫任何設定、不替使用者按 Enter（只用 `herdr pane send-text` 送不含換行的文字，沒有 `pane run`、`send-keys`）；路徑含 `--apply`、`--yes`、換行或控制字元會被拒絕（結束碼 2）；`HERDR_TRACKS_AGENT` 環境可執行，但政策對 `init.py --apply`／`--yes` 的 deny 不變，同意仍只來自使用者在終端機按 Enter（#275、#277、#290）。
