# 完成後清理並明確記錄（#114）

workflow 完成後，本機 worktree、herdr 的 tab／pane／agent、遠端暫存都要關閉，並把清理結果寫回 issue。實作在 `use/cleanup.py`。遠端分支由平台刪除（repo 設定 `delete_branch_on_merge`，見 #115），不在本工具範圍。

## 清理範圍

| 對象 | 動作 | 依據 |
|---|---|---|
| 本機 worktree 與本機分支 | 呼叫 `worktree-prune.sh <ws> --issue <n>`（同 issue 整個資料夾一次清理，含過渡期舊結構中屬於該 issue 的 worktree；分支不依 `<type>/<n>-…` 命名或 `--closed-unmerged` 時改用 `--branch <分支>`）：已併入預設分支才刪；有未提交變更或未推送提交的保留並警告；`worktree/<n>/` 空了就以 `rmdir` 移除並驗證路徑已不存在（#238） | #35、#36 |
| herdr tab（標籤 `i<n>`） | `herdr tab close`；tab 內有 lead（它正在執行本工具）或非本 issue 的 agent 時不關 tab，只關其餘 agent 的 pane，並記為未清理；lead 與 tab 由 coordinator 在 `done` 後關閉（#233） | 一個 issue 一個 tab |
| herdr pane 與 agent | 名稱符合 `i<n>-<agent>-<任務>` 的非 lead agent，整組關閉其 pane；`i7` 不會誤中 `i70` | agent 命名規則、#233 |
| 資料夾信任記錄 | 加 `--trust-script <trust.py>` 時，worktree 刪除之後呼叫 `trust.py --path <ws>/worktree/<issue>/<slug> --remove --apply`（舊位置存在時另移除舊路徑的記錄，過渡期）：只移除該 worktree 精確路徑的記錄（寫前備份到 `<ws>/.herdr-tracks/backups/`），不動上層與其他路徑；失敗不中止其餘清理。#389 起只有 agy 會寫 worktree 紀錄，claude、codex 由 `src` 涵蓋，這一步仍會清掉舊版留下的紀錄 | #168、#389 |
| 遠端機器 | `herdr --machine <標籤>` 同樣關 tab 與 pane；刪除遠端暫存目錄中的 `i<n>-*` 檔（只刪本 issue 的）；以 `--remote-worktree` 指定時，用 `rmdir /s /q` 刪遠端 `worktree\<issue>\<slug>` 的 worktree（刪後以非遞迴 `rmdir` 盡力移除空的 issue 資料夾，同 issue 還有別的 worktree 時保留、不算失敗；過渡期也接受舊的 `.worktree` 底下；其他路徑一律拒絕，絕不動 `src`） | #86、#151 |
| driver 的 state、result、task 檔 | 只有 **issue 已關閉**才刪本 issue 的 `<box>/i<n>-*`（含目錄；符號連結只刪連結本身、不跟隨，單項失敗不中止其餘，#373）；未關閉就保留並記為未清理 | `herdr_drive.py` |

## 安全
1. PR 必須已合併（以 `gh pr view` 查證），否則整份計畫拒絕；唯一例外見下方「PR 已關閉未合併（`--closed-unmerged`，#217）」。
   已合併時刪 worktree 前先 `git fetch origin <PR 目標分支>`（行程內 credential helper），並以 forge 的合併 commit 為準：合併 commit 須在 `origin/<base>` 上、本機分支 tip 須含在合併 commit 內；確認後以 `git merge --ff-only origin/<base>` 快轉 src 的本機 base（src 須在 base 且無未提交變更；dry-run 只檢查可否快轉），`worktree-prune.sh` 再以本機 base 判定並用 `branch -d` 刪除。fetch 失敗、對不上、src 不在 base、有未提交變更或無法快轉，就不刪 worktree 與分支、不移除信任記錄，記為失敗並附原因，其餘項目照常（#372）。`worktree-prune.sh` 本身不 fetch。
2. 只動屬於該 issue 的資源，不動其他 issue 或使用者自己開的 tab 與 agent。
3. 預設只 dry-run（唯讀預覽，worktree 只跑 `--dry-run`）；加 `--execute` 才動手。
4. 單項失敗不中止其餘項目；失敗項會列在留言的「未清理」並使結束碼為 1。
5. 不使用 `rm`；沒有 `branch -D`（`--closed-unmerged` 的情形除外）；`git worktree remove --force` 只在一般移除失敗、且已確認無未提交與未推送內容時才重試。
6. 每個外部指令都有逾時（`worktree-prune.sh` 的每個 git 步驟預設 60 秒，由 `WT_TIMEOUT` 調整；外層另有總時限），不讀 stdin、git 不跳互動提示；逾時結束碼 124，記為失敗並繼續。順序固定：關 pane 與 agent → 刪 worktree → 刪本機分支 → prune。卡點與處理見 `boundaries.md`。

## 用法
```bash
# 先 dry-run（預設）
python3 -I .herdr-tracks/app/use/cleanup.py --issue 7 --pr 12 --repo <org>/<repo> --gh-user <admin帳號> \
  --ws <ws> --branch feat/7-demo --prune <ws>/.herdr-tracks/app/worktree-tools/scripts/worktree-prune.sh --box <box>
# 確認後執行，並輸出清理留言
python3 -I .herdr-tracks/app/use/cleanup.py ... --execute --comment-out <box>/i7.cleanup.md
```
`--ws` 是工作區（`<name>_ws`）的路徑，不是名稱。可用絕對路徑，或相對於目前目錄（cwd）的路徑。合併後清理若找不到目標 repo，會列出相對於該工作區的路徑並提示檢查目前目錄（#265）。

遠端另加 `--machine <標籤> --ssh-target <user@host> --ssh-key <私鑰> --remote-box <遠端家目錄下的相對目錄>`。`--gh-user` 的 token 只在行程內取得，不出現在參數列與輸出。

## PR 已關閉未合併（`--closed-unmerged`，#217）

PR 關閉但未合併（例如決定改用乾淨分支重做）時，worktree 與信任記錄仍要清。預設仍拒絕（狀態為 `CLOSED` 時拒絕訊息會提示此旗標）；明確加 `--closed-unmerged` 才放行，且同時要符合：

- 該 PR 的狀態是 `CLOSED`（開著的 PR 即使加旗標也拒絕；已合併的照一般流程，不需要旗標）
- 本機分支 tip 已在遠端：`git ls-remote --heads origin <分支>` 的 tip 等於本機 tip；或本機 tip 已包含在遠端 base 分支（`git merge-base --is-ancestor <tip> origin/<base>`，base 取 PR 的目標分支，尚無 PR 時取 `origin/HEAD`），例如沒有自己 commit 的空分支（#446）。查不到遠端、取不到 base，或 tip 有任何不在遠端的 commit，都視為不符，不猜
- worktree 沒有未提交內容（`git status --porcelain` 為空）
- 本機分支已不存在時：worktree 資料夾也不存在就沒有可遺失的內容，放行；worktree 還在（例如分離 HEAD）就拒絕（#505）

任一不符就**整份計畫拒絕**，不關 pane、不刪任何東西，並在輸出的 `reason` 列出所有原因（先推送或處理未提交內容再重試）。放行後 worktree 以 `worktree-prune.sh --branch <分支> --closed-unmerged` 刪除（唯一用 `branch -D` 的情形，prune 自己仍檢查未提交與未推送）；本機分支與 worktree 都已不存在時不執行 prune，該項列為未清理並說明不需刪除（#505），其餘項目（pane、信任記錄等）與一般清理相同。遠端分支與舊 PR 不動。

```bash
python3 -I .herdr-tracks/app/use/cleanup.py --issue 7 --pr 12 ... --closed-unmerged            # 先 dry-run
python3 -I .herdr-tracks/app/use/cleanup.py --issue 7 --pr 12 ... --closed-unmerged --execute
```

## 清理留言
`--comment-out` 產生的留言同時是一則 `phase=cleanup` 的交接留言（格式見 `handoff.md`）：

- 人看的清單：已清理的 worktree 與分支、tab、pane 與 agent（名稱與 id）、遠端暫存檔、driver 檔案；以及**未清理的項目與原因**。
- 路徑一律改寫成相對於 `<name>_ws` 的形式，不留絕對家目錄路徑；通過隱私掃描。
- 機器區塊：有失敗項 `status` 為 `failed`，否則 `ok`；`task_hash` 為 `cleanup-i<n>-pr<m>`，重跑不重貼。

貼到 issue 的指令（admin 帳號）：

```bash
GH_TOKEN=$(gh auth token --user <admin帳號>) gh issue comment <n> -R <org>/<repo> --body-file <box>/i<n>.cleanup.md
```

## 完成即關閉、整組一次關閉（#188、#233）
審查、驗收與寫測試的角色完成並保存結果後即回收位置。每輪取代關閉（#247）仍會檢查殘留位置。等待與退回修正時沿用同一個 builder，PR 合併或關閉後整組收尾，由 coordinator 關閉 lead 與 `i<n>` tab。暫停單一 issue 是例外（#939）。`pause` 遇到工作中的 agent 或 lead 鎖會延後關閉，監看與 `sweep --close` 會重試。位置記入 layout log，保留 worktree、分支、狀態與結果檔。`resume` 在 lead 執行鎖釋放後沿用或重建位置，以原命令接續。位置表無法判讀或啟動失敗時保留暫停，修復後可重試。

### 每輪取代關閉（整組一次關閉的唯一例外，#247）
每輪取代關閉（#247）會先關閉上一輪殘留的 reviewer 與 tester。builder 沿用同一個 agent，暫停是例外。
- 先關閉並驗證：`round_restart.start_round` 關閉後讀 `herdr agent list` 與 pane 清單驗證舊 agent 不在；關不掉重試一次，仍失敗就不派工、上報 `needs-coordinator`（#367），issue team 保留（不整組關閉）。
- 記錄：每輪留言記錄輪次、agent 名稱、關閉結果（`closed`），狀態檔 `<box>/lead-<n>.state.json` 的 `rounds.<輪次>.retired` 同步記錄。
- 與整組關閉的關係：PR 關閉後整組一次關閉時，被取代的舊輪次 agent 早已關閉，只關閉最後一輪的 agent；名稱帶 `-r<輪次>` 仍符合 `i<n>-` 前綴，`cleanup.py`、sweep 與殘留驗證不需要改。細節與命名見 `lead.md` 的「每輪重啟（#247）」與 `team-layout.md`。

### 收尾順序（自動，#243）
issue 的 PR 關閉（**合併或關閉未合併，兩者相同**）後，由 lead 的狀態機（`lead.close_team`，`lead_run.py` 重跑時從 GitHub 狀態判定）自動依序做，不需要人手動下清理指令；agent 與使用者都不必、也不能自行關閉：

1. 先關閉：`cleanup.py --phase agents` 整組關閉該 issue 所有 `i<n>-*` 的 builder、tester、reviewer、researcher agent 與 pane（先關，避免 agent 的工作目錄在 worktree 內占用檔案）。lead 不關自己，tab 內有 lead 時 tab 也保留。結束後讀 `herdr agent list` 驗證無殘留；有殘留重試一次，仍有就停在這一步（見下）。
2. 掛鉤點：依註冊順序執行 `lead.CLEANUP_HOOKS`（以 `lead.register_cleanup_hook(<名稱>, fn)` 註冊，`fn(issue, io)` 丟例外視同該步失敗）。清理 docker 資源（#248）之後掛在這裡，本 issue 只留註冊介面、不實作；順序在關 agent 之後、刪 worktree 之前（compose 檔在 worktree 內）。
3. 清理：`cleanup.py --phase rest` 刪 worktree 與本機分支、移除信任記錄、刪該 issue team 的位置表（`<box>/team-<n>.layout.json` 與 `.layout.log`，#271）。PR 關閉未合併時帶 `--closed-unmerged`，條件見下方 #217；沒有 PR 的放棄（`--pr 0`）條件相同。
4. 留清理留言（兩階段的結果併成同一則，含關閉後仍存在的 agent 的驗證結果），再留最終交接留言（說明原因與結果）。
5. lead 留最終交接留言（不回傳 coordinator，#371）；coordinator 以 `status --refresh` 從 forge 判定完成後關閉 lead 與 `i<n>` tab（lead 無法關閉自己），並刪位置表（冪等）。
6. 驗證：`herdr agent list`、`herdr tab list` 沒有 `i<n>-` 前綴的 agent 與 `i<n>` 標籤的 tab（遠端用 `--machine` 同樣檢查）；仍有殘留就重試一次，仍在的記在狀態表（`closed.residual`）與清理留言「關閉後仍存在的 agent 或 pane」。

位置表漏記時（#1244），關閉與殘留檢查會核對隊伍分頁內實際的 pane。

- 同隊名稱的 agent 所在的 pane 一併關閉。
- 沒有 agent 或名稱不屬於本隊的 pane 保留，列為殘留。分頁內有其他隊伍的 agent 時，逐 pane 判斷，只關閉同隊的 pane。
- 手動執行 `sweep --close` 較保守。分頁內有其他隊伍或未命名的 agent 時，漏記的 pane 都保留並列為殘留。
- 沒有位置表時，`watch --all` 也會核對分頁內實際的 pane。`status --refresh` 與 `sweep` 只看 agent 清單，不會列出沒有 agent 的 pane。
- 同工作區其他分頁的同隊 agent 只列為殘留。其他工作區不受影響。

| 時機 | 誰關 | 關什麼 |
|---|---|---|
| PR 關閉後的整組關閉（合併或關閉未合併） | `cleanup.py`（lead 執行） | 本 issue 非 lead 的所有 agent 與 pane；結束後再讀一次 agent 清單，列出殘留 |
| 收到 `done` 回報後 | coordinator | lead 與 `i<n>` tab，並驗證無殘留 |
| 收到 `blocked`、`needs-decision` | 不關 | 保留 builder 與 tab，等使用者決定；狀態表的「資源」欄標示「保留」與原因 |

### 失敗處理與例外（#243）
- **PR 關閉未合併不再停在 blocked：** lead 偵測到 PR 已關閉未合併（續跑偵測，或合併途中被移出 merge queue）就走上面同一條路徑整組關閉，並在 issue 留最終交接留言記錄原因與結果；不編輯既有留言。
- **任一步失敗就停在該步：** 殘留的 agent、掛鉤失敗、清理被安全條件拒絕（未推送的提交、未提交的內容）或有失敗項目時，lead 不回報 done，記錄在上報留言（名稱與原因）並加 `ready-for-human`（標籤詞彙見 `escalation.md`），issue team 保留；排除後重跑同一個指令，從頭冪等重試（已關閉的 agent、已刪的 worktree 都是空操作，已貼的留言不重複）。PR 合併後的收尾（#466 取代 #210 的「仍回報 done」）：每步失敗都記錄並繼續做完其餘步驟；清理或掛鉤失敗時不回報 done，改上報 blocked（`ready-for-human`，留言列出未完成步驟與原因），重跑只補做收尾、不再合併；只有關閉 agent 失敗而清理成功時仍回報 done 並列出未完成項（coordinator 關 lead 時會一併關閉 `i<n>-*`）。
- **保留（issue team 不關閉）：** blocked（無法恢復的阻礙）、needs-decision、needs-info、ready-for-human、needs-coordinator 這幾種情況保留 builder 與 tab；狀態表標示保留與原因。使用者決定要重做時沿用同一組 agent。
- **放棄 issue：** `lead_run.py ... --abandon "<原因>"` 單一指令（`coordinator.lead_run_command(..., abandon=<原因>)` 可組出指令）。只允許 PR 已關閉未合併或尚無 PR；PR 開著或已合併就拒絕（結束碼 1、說明原因，什麼都不動）。流程：在 issue 留一則記錄（帶 `<!-- herdr-tracks:abandon:<原因雜湊> -->`，同一原因不重複），再走與上面完全相同的 `close_team`（尚無 PR 時 `cleanup.py --pr 0 --closed-unmerged`；本機分支 tip 若不在遠端會被拒絕，先推送或確認不需要）。完成時留最終交接留言（尚無 PR 時區塊 `pr` 為 null），由 coordinator 依 forge 判定完成後關閉 lead 與 tab。命名不符的 tab（例如 `i70`、使用者自己的 tab）一律不動。
- `cleanup.py` 單獨使用時仍可手動執行（預設 `--phase all`，等同過去的一次做完），但自動收尾與放棄都經 lead；掛鉤點只在 lead 的路徑上執行。

### 孤兒掃描
`coordinator.py sweep --state <狀態檔>` 預設只列出已完成卻還存在的 agent 與 tab，加 `--close` 才關閉並記錄；`watch --all` 會自動關閉已完成隊伍的殘留並通知一次（#1244）。`--done 7,9` 可補上呼叫端已確認完成（含放棄）的 issue。進行中、被擋、需要決定的 issue 不會被列入。只依命名比對（`i<n>-` 前綴、`i<n>` 標籤；`i3` 不會誤中 `i31`），不動其他 issue 或使用者自己開的 tab（tab 內有別人的 agent 時只關本 issue 的 pane）。

## 與自動清理的分工
合併後由 `lead.close_team` 自動清理 worktree，流程見 `worktree.md`。

## 刪除後驗證路徑已消失（#197）

只看結束碼不可靠：Windows 上資料夾被 pane 的工作目錄或程序占用時，`rmdir /s /q` 會刪光內容、資料夾本身刪不掉，印出「檔案正由另一個程序使用」，結束碼卻是 0。

- 遠端 worktree：刪除後以 `if exist "<路徑>" (exit 1) else (exit 0)` 驗證；仍存在就重試一次，仍存在則該項記為失敗，原因寫「仍存在（可能被 pane 或程序占用）」，並列入清理留言的「未清理的項目與原因」
- 本機 worktree：`worktree-prune.sh` 輸出「已刪除：<路徑>」的路徑必須真的不存在，否則記為失敗；輸出「警告：」的保留項目（未提交變更、未推送提交）不算失敗
- 順序不變：先關閉該資料夾內的 pane 與 agent，再刪除；占用多半就是 pane 沒關乾淨
- dry-run 不刪除也不驗證；單項失敗不中止其餘清理
