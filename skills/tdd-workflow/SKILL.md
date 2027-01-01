---
name: tdd-workflow
version: 0.7.0
description: 以 herdr 平行開發 issue 的日常流程（研究→實作→review→修正→回報）：coordinator 派工、每個 issue 一位 lead 與 builder／tester／reviewer、worktree、清理與 PR 檢查。一個 workflow 負責一個 issue，大型 issue 拆 parent/sub-issue。只做預檢與執行，不做任何設定；未 init 或預檢失敗（結束碼 6）時先到 tdd-workflow-init。觸發情境：平行跑 issue、派工、issue lead、coordinator、codex／agy／claude 分工、派工到別台電腦、/tdd-workflow。
---

# tdd-workflow

coordinator 與 lead 不得向使用者提出違反 references/rules.md 的選項。每個 issue 各開一個 PR，僅由該 issue 的 lead 流程合併。禁止合集 PR，任何角色、決定、環境變數或目標 repo 的豁免標記都不能例外。

（原名 herdr-tracks；`/herdr-tracks` 已改名為 `/tdd-workflow`，一次性設定另在 `tdd-workflow-init`。）

在 herdr pane 內驅動多個 agent（claude、codex、agy）平行處理 issue，所有進度記錄在 forge（GitHub）的 issue／PR。可在本機或 herdr 已存的 SSH 遠端機器上執行。

程式與測試在 software_factory 的 `agent` 分支 `<clone>/herdr-tracks/`（`use/` 日常流程、`shared/` 兩個 skill 共用、`init/` 屬於 tdd-workflow-init）：`use/herdr_drive.py`（驅動 agent）、`use/preflight.py`（預檢）、`use/roles.py`（角色分配）、`config.example.toml`、`tests/`。母 issue #85。

指令路徑（#624）：`<ws>/.herdr-tracks/app/…` 是 init 安裝在工作區的程式（`use/`、`gates/`、`shared/`、`tools/`、`hooks/`、`worktree-tools/scripts/`），從 `<ws>` 執行可寫成 `.herdr-tracks/app/…`；`<clone>/herdr-tracks/init/…` 是 software_factory clone 內的 init（clone 位置記錄在 `<ws>/.herdr-tracks/app/source.json`），init 一律從 clone 執行。程式產生的提示與任務文字已帶入實際路徑。

## 主控 session 規則

main session 在 `<name>_ws` 啟動（skill、hook 與指示由 init 安裝在 `<ws>` 層，#620；lead 同樣開在 `<ws>`，見 `references/coordinator.md`）。main session 的職責、界線與範圍外的事交給誰，以 `references/rules.md`「角色分工（預設）」的角色表為準。派工、確認單一事件、拆分 issue 與 lead 的上報交給派工 sub agent，啟動方式見 `references/coordinator.md`「派工 sub agent」（#1152）。查根因、長時間指令與批次 gh 操作由主控交給背景程序或 subagent。主控派工後核對工作識別碼，在對應 issue 進度留言記錄執行方式。

## 以 token 換時間（#317）

開發加速用 token 處理：能並行的 issue 立即全部展開，不以用量為由排隊；只有真正相依（GitHub 關係或內文「Blocked by」行；同一 parent 下的順序不算）才依序。由 coordinator 的 `dispatch --issues` 與 `expand` 以程式判斷相依、檔案重疊與資源，init 在 `<ws>/.claude/settings.json` 安裝 Stop hook（`hooks/coordinator_stop.py`），只對 coordinator session 生效，主 session 只收到討論記錄提醒，可展開的 issue 由派工 sub agent 的監看派出。派工角色仍有可展開的 issue 時，第一次停止會被擋下並提示 `expand`，佇列與設定未變時於 60 秒內重用判斷結果。驗收輪的 tester、reviewer-spec、reviewer-standards 同時派出。`--warn-panes` 只警告，不是延後派工的理由。見 `references/coordinator.md`。

## 建立後不編輯（#224）

issue、PR、留言建立後一律不編輯。明文禁止：`gh issue edit`／`gh pr edit` 改內文或標題（`--title`、`--body`、`--body-file`）、`gh issue／pr comment` 的 `--edit-last`／`--delete-last`、`gh api` 以 PATCH／PUT／DELETE 改 issues／pulls／comments 的內容（含 graphql 的 update／delete mutation）、編輯或刪除任何留言。寫錯就關閉另開，補充用留言；標籤、狀態、指派不在此限；`gh pr edit --base`／`-B` 只改目標分支，基底不算內容，允許（不得與內容旗標混用）。政策檔與 `hooks/no_edit_guard.py` 強制（見 `references/hooks.md`）。

## 步驟

0. **use 預檢（唯讀）**：`python3 -I <ws>/.herdr-tracks/app/use/use_check.py --ws <ws> --config <設定檔>`（`lead_run`、`coordinator dispatch` 啟動時也會自動跑同一個判定）。結束碼 6＝init 沒完成、標記損毀、版本不一致（`[init] outdated = warn|block`），或新鏈路帳號缺少、未登入、與相對角色共用（#432）：**停下**。init 相關的請使用者到 `tdd-workflow-init` 在終端機自行完成設定（提示的指令帶同一個 `--config`，#440）；帳號問題 init 不處理，請使用者依提示在設定檔 `[forge.accounts]` 補上缺的鍵或登入 gh（#440）。本 skill 不做任何設定、不代為同意、不自行修正版本。
1. **設定檔**：找專案內的 `herdr-tracks.toml`；沒有就以 `config.example.toml` 為底，與使用者確認角色分配、forge 帳號、是否用遠端機器（欄位見 `references/config.md`）。設定檔只存帳號名稱，絕不存 token。
2. **預檢（唯讀）**：`python3 -I .herdr-tracks/app/use/preflight.py <config.toml>`。有 ✗ 就把「→」後的補法列給使用者，由使用者決定；不得自行改 SSH 授權、shell 設定或登入帳號。全過才往下（失敗項補法見 `references/preflight.md`）。
3. **確認 issue**：一個 workflow 只負責一個 issue。大型 issue 先由 owner 帳號拆成 parent／sub-issue，每個 sub-issue 各啟動一個 workflow、各開一個 PR（規則見 `references/rules.md`）。
4. **啟動**：唯一入口是 `use/coordinator.py dispatch`（開 `i<n>` tab 與 lead，見 `references/coordinator.md`），lead 在自己的 pane 執行 `use/lead_run.py`（一個 issue 一個 `worktree/<issue>/<slug>`，見 `references/lead.md`、`references/worktree.md`）；角色與帳號由同一份設定檔經 `use/roles.py` 解析（相對角色共用帳號會以結束碼 1 拒絕）。**第一次一律先跑 `lead_run.py … --dry-run`** 看計畫（分支、worktree、各 agent 與帳號），確認再實跑。大型 issue 先拆 parent／sub-issue 再各自派工，標準見 `references/issue-scope.md`。舊的 JS 流程腳本已移除（#316），流程規則只在 Python 核心一份。使用者輸入本 skill 視為同意多 agent 流程。 lead 不回傳 coordinator（#371）：完成與上報只寫到 forge（交接留言與狀態標籤），coordinator 不被推送，需要時以 `use/coordinator.py status --refresh` 從 forge 讀取（完成時整組關閉；見 `references/coordinator.md`「狀態來源：forge」）。 工作區有代號時以 `claude -n <代號>-coordinator` 啟動 coordinator，無代號時才使用設定檔 `[coordinator] name`；lead 上報後以 session message 送固定格式一行 `<標籤> #<n> <留言連結>`（done 不送），coordinator 只把符合格式的整行視為上報，狀態仍以 forge 為準（#380）。使用者只與 coordinator 和 lead 互動，下層需要人介入一律以 `needs-coordinator` 上報。
5. **遠端**：`herdr_drive.py` 加 `--machine <label> --ssh-target <user@host> --ssh-key <路徑> --remote-home <絕對路徑> --remote-box <遠端 cwd 底下的相對路徑>`。遠端建置見 `references/remote-windows.md`。
5a. **資源與平行數（#80）**：`python3 -I .herdr-tracks/app/use/resources.py --config <設定檔>` 對本機與設定檔中的遠端主機（`[machine]`、`[[resources.hosts]]`）各輸出一筆 JSON（核心、記憶體、負載、磁碟、GPU、docker、是否連得上與原因代碼、`recommended_parallel`），連不上只標該筆、結束碼 0；可拆開的工作依建議平行數分派，重的工作優先派到負載低的主機。長時間監看：加 `--watch --ws <ws>`（每 30 秒取樣，附加到 `<ws>/.box/resources.jsonl`，過載以 CPU 忙碌率、可用記憶體％、PSI 門檻加遲滯判定，連續 3 次才換狀態，連不上、過載、恢復各通知一次）。是否再開一個 issue team 由 `resources.can_admit(host_sample, cfg)` 決定（未過載且 `recommended_parallel` > 執行中 team 數），不靠 agent 判斷。公式、門檻與欄位見檔頭；coordinator 與 dashboard 直接匯入 `resources.collect`／`resources.watch`／`resources.can_admit`。
6. **回報**：在 issue／PR 留言記錄結果，向使用者彙整。

## 參考文件（需要時再讀）

- `references/rules.md`：流程與工作規則（issue、PR、commit、TDD、命名、帳號）
- `references/config.md`：設定檔欄位、角色分配、forge 帳號
- `references/agents.md`：claude／codex／agy 在 herdr 下的啟動、完成偵測、blocked 特徵與批准按鍵（實測）
- `references/preflight.md`：預檢項目與每個失敗項的補法
- tdd-workflow-init skill 的 `references/install.md`：兩個 skill 的安裝、同步與舊版 `herdr-tracks` 的汰換（以 repo 為準）
- `references/remote-windows.md`：遠端 Windows 電腦完整建置步驟
- `references/pitfalls.md`：已知的坑
- `references/verify.md`：如何驗證（單元測試與 Windows 端對端）
- `references/worktree.md`：一個 workflow 一個 worktree（`<name>_ws/src` 加 `worktree/<issue>/<slug>`）、建立、merge 後清理、遠端佈局
- `references/issue-scope.md`：「夠小」的標準、何時先拆 parent／sub-issue
- `references/templates.md`：issue 與 PR 模板（YAML forms、PR 範本、commit 範本）、init 建立到`<ws>/.github`、建立前的格式檢查與 gh 實測行為
- tdd-workflow-init skill 的 `references/init-settings.md`：init 設定（資料夾信任、`init/init.py` 互動模式與標記、引導式設定）；本 skill 只讀標記，不執行設定
- `references/preflight.md` 的「use 預檢」：issue team 啟動前由 `use/use_check.py` 唯讀讀 `init.json`，缺項、損毀、版本落後都擋或警告（lead_run 與 coordinator dispatch 共用，結束碼 6，沒有略過旗標）
- `references/hooks.md`：hook 範本——缺明確帳號的 gh 一律擋下；`no_edit_guard.py` 擋下編輯與刪除 issue、PR、留言（init 自動安裝到 Claude Code 與 Codex）
- `references/boundaries.md`：操作邊界——agent 可做與禁止做的路徑與指令（政策檔 `policy.default.toml`）、worktree 刪除為何會卡住與處理
- `references/team-layout.md`：issue team 版面（#271）——一個 issue 的所有 agent 在同一個 `i<n>` tab，左欄依序放 lead、reviewer-spec、reviewer-standards，右欄放 researcher（研究類）、builder、tester、reviewer-final 與額外 tester，由 `use/team_layout.py` 建立、重啟補回原位，agent 不得自己 split；含 herdr 實測與限制
- `references/lead.md`：issue lead——herdr 長駐 agent，全權負責單一 issue、依上報清單處理例外並在 forge 交接
- 每輪重啟（#247）：reviewer（Spec、Standards）與 tester 每一輪 review 都是全新 agent（lead 先關舊的、再於同一位置啟動，新 session），builder 沿用；由 `lead_run` 的 `round_restart` 程式強制（沒有續用路徑；關不掉就停給 lead 處理，#977），輪次與 agent 識別寫入狀態檔與交接留言；見 `references/lead.md`、`references/team-layout.md`
- 完成即關閉、整組一次關閉（#188、#233、#243）：審查與測試完成後釋放位置，等待與退回時沿用 builder，暫停時等工作結束再關閉全隊（#939），PR 合併或關閉未合併後由 lead 自動整組關閉 issue team——先關 builder、tester、reviewer、researcher 的 agent 與 pane，再（docker 掛鉤，#248）清 worktree、信任與位置表，`done` 後 coordinator 關閉 lead 與 `i<n>` tab、驗證無殘留；只有 blocked、needs-decision、needs-info、ready-for-human、needs-coordinator 保留 builder；放棄 issue 用 `lead_run.py --abandon "<原因>"`（只限 PR 已關閉未合併或尚無 PR），agent 不得自行 `gh pr close` 或 `herdr tab／pane close`；見 `references/cleanup.md`、`references/lead.md`、`references/coordinator.md`
- `references/handoff.md`：階段交接留言的格式與時機
- `references/decisions.md`：決策記錄（需要使用者決定時的選項、影響與建議）
- `references/comments.md`：issue／PR 留言的格式規則
- `references/writing.md`：團隊留言的結論前綴、證據格式與傳訊規則
- `references/escalation.md`：上報原因與標籤對照（needs-decision、needs-info、ready-for-human、needs-coordinator）
- `references/gates.md`：PR 與 issue 的格式檢查（body_lint、commit_lint、pr_gates）
- `references/privacy.md`：隱私規則與自動掃描（repo、issue、留言不放個資）
- `references/enforcement-map.md`：硬性規則對照表（每條規則由哪個 hook、政策、閘門把關與繞過測試名稱，以及仍只有文字的規則清單；`tests/test_enforcement_map.py` 檢查）

## 限制

目前只支援 GitHub；GitLab 尚未實作（#91）。權限對齊 #53：builder=write、其餘 triage、agent 不得為 admin，不使用 fork（#112）。角色分配（#88）：設定檔、`roles.py` 與 `herdr_drive.py --kind` 已完成；流程由 `lead_run.py` 執行（#164），一個 issue 一次、角色與帳號依 `roles.py` 解析結果、含 tester 階段與 `--dry-run`；尚未對真實 repo 完整實跑。
