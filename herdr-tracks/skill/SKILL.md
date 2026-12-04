---
name: herdr-tracks
description: 以 herdr 平行開發 issue 的完整流程（研究→實作→review→修正→回報）。一個 workflow 負責一個 issue，大型 issue 拆 parent/sub-issue。開工前先預檢 herdr、agent CLI、forge 帳號、遠端機器與 SSH 金鑰，再依使用者指定的角色分配啟動。使用者輸入 /herdr-tracks，或要求「平行跑多個 issue、codex/agy/claude 分工、派工到別台電腦」時使用。
---

# herdr-tracks

在 herdr pane 內驅動多個 agent（claude、codex、agy）平行處理 issue，所有進度記錄在 forge（GitHub）的 issue／PR。可在本機或 herdr 已存的 SSH 遠端機器上執行。

程式與測試在 software_factory 的 `agent` 分支 `herdr-tracks/`：`tools/herdr_drive.py`（驅動 agent）、`tools/preflight.py`（預檢）、`tools/roles.py`（角色分配）、`config.example.toml`、`tests/`。母 issue #85。

## 主控 session 規則

main session 只做：與使用者討論、分派任務、監控進度。實作、長時間指令、測試、批次 gh 操作一律放背景（run_in_background）或交給 subagent；不要在前景阻塞。

## 建立後不編輯（#224）

issue、PR、留言建立後一律不編輯。明文禁止：`gh issue edit`／`gh pr edit` 改內文或標題（`--title`、`--body`、`--body-file`）、`gh issue／pr comment` 的 `--edit-last`／`--delete-last`、`gh api` 以 PATCH／PUT／DELETE 改 issues／pulls／comments 的內容（含 graphql 的 update／delete mutation）、編輯或刪除任何留言。寫錯就關閉另開，補充用留言；標籤、狀態、指派不在此限；`gh pr edit --base`／`-B` 只改目標分支，基底不算內容，允許（不得與內容旗標混用）。政策檔與 `hooks/no_edit_guard.py` 強制（見 `references/hooks.md`）。

## 步驟

1. **設定檔**：找專案內的 `herdr-tracks.toml`；沒有就以 `config.example.toml` 為底，與使用者確認角色分配、forge 帳號、是否用遠端機器（欄位見 `references/config.md`）。設定檔只存帳號名稱，絕不存 token。
2. **預檢（唯讀）**：`python3 -I tools/preflight.py <config.toml>`。有 ✗ 就把「→」後的補法列給使用者，由使用者決定；不得自行改 SSH 授權、shell 設定或登入帳號。全過才往下（失敗項補法見 `references/preflight.md`）。
3. **確認 issue**：一個 workflow 只負責一個 issue。大型 issue 先由 owner 帳號拆成 parent／sub-issue，每個 sub-issue 各啟動一個 workflow、各開一個 PR（規則見 `references/rules.md`）。
4. **啟動**：先 `python3 -I tools/roles.py <設定檔> > resolved.json` 解析角色、帳號與啟動參數（有相對角色共用帳號會以 exit 1 提醒）；再以 Workflow 工具執行 `codex-herdr-tracks`（`herdr-tracks/workflow/`），args 帶 `issue`（只一個）、`resolved` 與 `ws`（一個 issue 一個 `worktree/<issue>/<slug>`，見 `references/worktree.md`），欄位見腳本檔頭註解。**第一次一律加 `dryRun: true`** 看計畫（每個 agent 的名稱、種類、帳號、驅動指令），確認再實跑。大型 issue（`issue.subIssues` 有值）workflow 只回傳拆分提示，標準見 `references/issue-scope.md`。使用者輸入本 skill 視為同意多 agent 流程。
5. **遠端**：`herdr_drive.py` 加 `--machine <label> --ssh-target <user@host> --ssh-key <路徑> --remote-home <絕對路徑> --remote-box <遠端 cwd 底下的相對路徑>`。遠端建置見 `references/remote-windows.md`。
6. **回報**：在 issue／PR 留言記錄結果，向使用者彙整。

## 參考文件（需要時再讀）

- `references/rules.md`：流程與工作規則（issue、PR、commit、TDD、命名、帳號）
- `references/config.md`：設定檔欄位、角色分配、forge 帳號
- `references/agents.md`：claude／codex／agy 在 herdr 下的啟動、完成偵測、blocked 特徵與批准按鍵（實測）
- `references/preflight.md`：預檢項目與每個失敗項的補法
- `references/install.md`：安裝到 `~/.claude/skills/` 的做法、更新與驗證（以 repo 為準）
- `references/remote-windows.md`：遠端 Windows 電腦完整建置步驟
- `references/pitfalls.md`：已知的坑
- `references/verify.md`：如何驗證（單元測試與 Windows 端對端）
- `references/worktree.md`：一個 workflow 一個 worktree（`<name>_ws/src` 加 `worktree/<issue>/<slug>`）、建立、merge 後清理、遠端佈局
- `references/issue-scope.md`：「夠小」的標準、何時先拆 parent／sub-issue
- `references/templates.md`：issue 與 PR 模板（YAML forms、PR 範本、commit 範本）、init 建立到目標 repo、建立前的格式檢查與 gh 實測行為
- `references/init-settings.md`：init 設定——model 與 effort 詢問、資料夾信任、`tools/init.py` 框架（使用者在終端機執行即進入互動模式，同意只能來自終端機輸入；無 TTY 只 dry-run；`--apply --yes` 只給非互動腳本、agent 一律拒絕、冪等、`<ws>/.herdr-tracks/init.json` 標記、項目註冊表介面）、引導式設定（`tools/guided.py`：缺少就在 TTY 逐題詢問使用者、無 TTY 輸出待回答清單、agent 環境拒絕代答）
- `references/preflight.md` 的「use 預檢」：issue team 啟動前由 `tools/use_check.py` 唯讀讀 `init.json`，缺項、損毀、版本落後都擋或警告（lead_run 與 coordinator dispatch 共用，結束碼 6，沒有略過旗標）
- `references/hooks.md`：hook 範本——缺明確帳號的 gh 一律擋下；`no_edit_guard.py` 擋下編輯與刪除 issue、PR、留言（不自動安裝，由使用者決定）
- `references/boundaries.md`：操作邊界——agent 可做與禁止做的路徑與指令（政策檔 `policy.default.toml`）、worktree 刪除為何會卡住與處理
- `references/team-layout.md`：issue team 版面（#271）——一個 issue 的所有 agent 在同一個 `i<n>` tab，左 lead 佔滿高度、右側由上到下 researcher／builder／tester／reviewer-spec／reviewer-standards，由 `tools/team_layout.py` 建立、重啟補回原位，agent 不得自己 split；含 herdr 實測與限制
- `references/lead.md`：issue lead——herdr 長駐 agent，全權負責單一 issue、完成主動回報、只在三種情況上報
- 每輪重啟（#247）：reviewer（Spec、Standards）與 tester 每一輪 review 都是全新 agent（lead 先關舊的、再於同一位置啟動，新 session），builder 沿用；由 `lead_run` 的 `round_restart` 程式強制（沒有續用路徑；關不掉就上報 `ready-for-human`），輪次與 agent 識別寫入狀態檔與交接留言；見 `references/lead.md`、`references/team-layout.md`
- 完成即關閉、整組一次關閉（#188、#233、#243）：階段結束不關 agent（唯一例外：每輪取代關閉，#247），PR 合併或關閉未合併後由 lead 自動整組關閉 issue team——先關 builder、tester、reviewer、researcher 的 agent 與 pane，再（docker 掛鉤，#248）清 worktree、信任與位置表，`done` 後 coordinator 關閉 lead 與 `i<n>` tab、驗證無殘留；只有 blocked、needs-decision、needs-info、ready-for-human 整組保留；放棄 issue 用 `lead_run.py --abandon "<原因>"`（只限 PR 已關閉未合併或尚無 PR），agent 不得自行 `gh pr close` 或 `herdr tab／pane close`；見 `references/cleanup.md`、`references/lead.md`、`references/coordinator.md`
- `references/privacy.md`：隱私規則與自動掃描（repo、issue、留言不放個資）

## 限制

目前只支援 GitHub；GitLab 尚未實作（#91）。權限對齊 #53：builder=write、其餘 triage、agent 不得為 admin，不使用 fork（#112）。角色分配（#88）：設定檔、`roles.py` 與 `herdr_drive.py --kind` 已完成；流程腳本（#89）已改為一個 issue 一次、角色與帳號依 `roles.py` 解析結果、含 tester 階段與 `dryRun`；尚未對真實 repo 完整實跑。
