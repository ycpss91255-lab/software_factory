---
name: tdd-workflow-init
version: 0.7.0
description: tdd-workflow 的一次性設定：詢問並記錄目標 repo 路徑、在 `<ws>` 層安裝 harness（AGENTS.md、兩個 skill、claude／codex／agy 的 hook 設定與 `.herdr-tracks/app`，不寫入目標 repo、不裝到全域）、預先信任資料夾、在 `<ws>/.github` 建立 issue／PR 模板、設定既有 issue 豁免門檻，結果記在 `<ws>/.herdr-tracks/init.json`。使用者在終端機互動執行，同意只能來自終端機輸入，agent 只看 dry-run 計畫。觸發情境：第一次設定、設定缺項、tdd-workflow 預檢失敗、版本落後、換機器、換 repo、換帳號、安裝 skill。
---

# tdd-workflow-init

tdd-workflow（日常平行跑 issue 的流程）的一次性設定。只在第一次設定、設定缺項或預檢要求重跑時使用；日常派工與執行在 `tdd-workflow`，這個 skill 不啟動任何 issue team。

程式在 software_factory 的 `agent` 分支 `<clone>/herdr-tracks/`：`init/`（`init.py` 框架與互動模式、`init_launch.py` 準備 init 指令、`init_items.py` 項目註冊表、`init_templates.py`、`init_sandbox_image.py` 沙箱映像項目、`init_agents_md.py` 目標 repo 的 AGENTS.md 項目、`guided.py` 引導式設定）；與 `tdd-workflow` 共用的 `shared/`（`init_contract.py` 標記格式與版本契約、`agents_md.py` AGENTS.md 判定、`policy.py`、`trust.py`、`wtlayout.py`）。issue #250、#252、#275、#281、#287、#292、#333。

指令路徑（#624）：`<ws>/.herdr-tracks/app/…` 是 init 安裝在工作區的程式（`use/`、`gates/`、`shared/`、`tools/`、`hooks/`、`worktree-tools/scripts/`），從 `<ws>` 執行可寫成 `.herdr-tracks/app/…`；`<clone>/herdr-tracks/init/…` 是 software_factory clone 內的 init（clone 位置記錄在 `<ws>/.herdr-tracks/app/source.json`），init 一律從 clone 執行。程式產生的提示與任務文字已帶入實際路徑。

## 規則

- 同意只能來自使用者在終端機（TTY）的輸入。agent 只能跑不帶 `--apply` 的 dry-run 看計畫，再請使用者自行執行；`--apply --yes` 只給非互動腳本，agent 一律拒絕，政策也 deny（`policy.default.toml`）。
- 只寫已同意的項目；已存在的檔不覆蓋；`<ws>` 不可在任何 git 工作樹內；不修改 `~/.claude/settings.json`、hook 或其他 skill。
- 版本只由 init 寫入 `init.json`（`skill_version` 取自 `<clone>/herdr-tracks/VERSION`）；`tdd-workflow` 只讀並在不一致時停下，請使用者回到這裡重跑（`[init] outdated = warn|block`）。

## 步驟

1. **harness 在 `<ws>`（#622）**：init 的 `target-repo` 題目記錄目標 repo（預設 `<ws>/src`），`ws-harness` 項目把 AGENTS.md、兩個 skill（預設複製自 software_factory 的 `skills/`，#648）、hook 設定與 `.herdr-tracks/app` 裝在 `<ws>` 這層，不寫入目標 repo。全域 `~/.claude/skills/` 不得有同名 skill（全域優先）；見 `references/install.md` 與 `references/init-settings.md`「ws 層 harness 與目標 repo」。
2. **看計畫（唯讀）**：`python3 -I <clone>/herdr-tracks/init/init.py --ws <ws>`（無 TTY 只 dry-run，列出待回答清單，結束碼 3）；agent 把計畫念給使用者聽。
3. **準備指令（不代同意）**：`python3 -I <clone>/herdr-tracks/init/init_launch.py --ws <ws> --config <config> --herdr`，把完整的單行 init 指令放進目前 herdr workspace 的 `init` tab（已有就重用並開新 pane，沒有就新建）的輸入列，不按 Enter、不搶焦點。不在 herdr 內或 herdr 不可用時退回只印單行指令（`--print`，預設），請使用者自行貼上。這支腳本唯讀、不帶 `--apply`／`--yes`、不替使用者按 Enter，agent 環境也可執行；它只準備指令，不代同意。
4. **請使用者按 Enter**：請使用者切到 `init` tab 按 Enter，進入互動模式：先看完整計畫，需要的數值在同一輪回答（Enter 採用建議值；高風險同意須親手輸入），最後在「全部套用？[y/N]」輸入 y 才寫入（#400）。要逐項確認時輸入 `e`，改為逐項回答（`[Y/n/s]`，只按 Enter 等同 y），預覽寫入的位置與內容後以 `[Y/n]` 確認才寫入。引導式題目（例如 issue 豁免門檻）由 `init/guided.py` 在 TTY 逐題詢問，agent 不代答。
5. **確認**：使用者完成後，agent 以 `python3 -I <ws>/.herdr-tracks/app/use/use_check.py --ws <ws> --config <config>` 驗證（結束碼 0 才算完成；擋下時依輸出補項目），再回到 `tdd-workflow`。

## 參考文件（需要時再讀）

- `references/init-settings.md`：init 設定——model 與 effort 詢問、資料夾信任、`init/init.py` 框架（互動模式、同意、冪等、`<ws>/.herdr-tracks/init.json` 標記、項目註冊表介面）、引導式設定（`init/guided.py`）
- `references/install.md`：skill 裝在 `<ws>`（`<ws>/.agents/skills` 與 `.claude/skills` 連結；SF 的原始碼在 `skills/`；舊做法 init PR 放入）、全域同名 skill 的預檢與移除、啟動位置、舊版 `herdr-tracks` 的汰換、init 建立 issue 與 PR 模板、init 框架與標記
- tdd-workflow skill 的 `references/templates.md`：issue 與 PR 模板（YAML forms、PR 範本、commit 範本）的格式與 gh 實測行為
- tdd-workflow skill 的 `references/boundaries.md`：操作邊界
- tdd-workflow skill 的 `references/preflight.md`：預檢與「use 預檢」（結束碼 6）
