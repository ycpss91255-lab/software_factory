# issue lead（#143）

每個 issue 在 `i<n>` tab 保留 lead pane。派工後由程式直接執行 `lead_run.py`，等待下層工作、審查、合併與收尾。派工回傳的 lead 名稱沿用原有規則，平常沒有長駐模型（#854）。

1. 在 lead pane 查看進度。coordinator 依[監看指令](coordinator.md#派工與監控)讀取 forge 標籤與交接連結。沒有模型時，以上報留言和標籤為準。
2. 下層回報 `stalled` 時，程式在同一 pane 執行 `claude -p`，提供原因、已記錄決定與檔案位置。處理後重新交派。程式依 `reason_code` 區分原因，例如 `format` 與 `branch_behind`。缺碼一律視為 `stalled`。同一步驟每個代碼只啟動一次，最多三次。重複、超限或啟動失敗就上報。
3. 下層執行中（包含建置、平行審查與最後把關）輪詢時，程式讀取 `approvals-<issue>.jsonl` 新增的重大指令（`escalate`）紀錄，將同一次輪詢讀到的多筆新紀錄合併成一次 `claude -p` 啟動，任務附各筆紀錄識別（`id`）與「禁止代為核准或送按鍵，不要自行重跑 lead_run」的限制，不中斷原本的下層角色。讀取時不移動游標，只在 `claude -p` 以結束碼 0 結束後才確認送達，同一批重跑不重複送出。送達前若程式中止，游標保持不變，重跑時帶相同識別重送一次。找不到執行檔或非零結束碼時不移動游標，改依既有上報方式在 issue 留上報留言（附該批紀錄）並加標籤，不中斷下層已完成的結果；上報成功送達後視為已交付 coordinator、重跑不重送，上報也失敗則保留紀錄供重跑再交付，後續新增的紀錄照常處理。
4. 中斷或重開機後，在工作區根目錄以原派工的設定、issue、slug、路徑與選項重跑同一條 `lead_run.py` 指令。舊隊伍也可直接接續，保留原本的 `.box`。同一 issue 已在執行時，第二次執行回傳 4。
5. 要對話時，等程式停下或用 Ctrl+C 中斷，在原 lead pane 執行 `claude "請擔任 issue #854 的 lead，先讀取現有進度，等我提問"`，將 854 換成該 issue 編號。退出對話後重跑原指令。

## 達上限後的續派與上報（#852）

提出發現的角色在結果檔逐項填寫 `needs_decision`：審查者與驗收 tester 填在 `findings`、`checks` 各項，最後把關的 `fixes` 每項填 `issue` 與 `needs_decision`，builder 和 test_writer 填在結果檔最外層。交接留言的 JSON 欄位維持原格式。

達上限後由 lead 自行續派或上報，只依下表與 `needs_decision` 固定欄位和次數判定，不比對失敗訊息、測試名稱或原因文字（審查輪次之間既有的重複發現偵測維持不變）。

| 退回來源 | `needs_decision` | 由 lead 續派 | 上報 |
|---|---|---|---|
| 任何來源 | 不是 `none`，或缺少 | 不續派 | 第 1 次就上報，保留分類 |
| 審查、驗收、最後把關的發現 | 全部 `none` | 最多 1 次 | 第 2 次 |
| 程式執行的檢查（相關測試、紅綠重跑、完整測試） | 由程式填 `none` | 合計最多 1 次 | 第 2 次 |
| `tests_wrong` | `none` | 最多 2 次 | 第 3 次 |
| 分支落後、交接格式 | 由程式填 `none` | 各最多 1 次 | 第 2 次 |

- 次數存在狀態檔，從上一個 coordinator 決定生效後開始計算，新的決定生效後全部歸零。建議不列入阻擋項目；續派後須重新驗收，完整測試仍須通過，不得變更政策、跳過審查、驗收或完整測試。
- 一般程式修正填 `none`（例如修改範圍判斷或排序規則）；變更範圍、需求或 Test seams 填 `scope`，變更驗收標準填 `acceptance`，新權限或帳號填 `permission`，刪除遠端資源、推送預設分支或不可還原操作填 `irreversible`，規則衝突、政策變更或弱化測試斷言填 `rule`。續派不授予額外權限。
- lead 續派前先把類別與依據留在 issue，合併前核對作者和留言，自行貼上 lead 標記不能重置上限。同步須有新 head 且 patch-id 相同；只有 handoff_schema 失敗時交原角色補件；測試前提交原 test_writer，續派 builder 前須通過 `strengthen_tests` 的範圍、斷言與重播檢查。其餘停止點見 [停止點表](escalation.md#coordinator_decision-停止點852)。

## 每輪共用的審查資料（#855）

`lead_run.py` 在角色的 CLI 沙箱外準備 `.box/i<issue>-pr<PR>-r<輪次>-<完整 head>.json`。資料包含 issue 與驗收標準、受信任的決定、PR 內文與紅綠對照、提交訊息、有上下文的差異、格式與提交閘門，以及紅綠重播和相關測試逐檔執行的指令、退出碼與輸出。下一輪另列前一版 head、兩版差異和前輪退回原因。

重播與相關測試只依退出碼判定，原始輸出留供審查者閱讀。同輪續跑會核對 head、指令與退出碼。程式依 `shared/path_rules.py` 與 `test.not_tests` 辨識測試路徑，只將 `test_*.py`、`*_test.py` 與 `*.bats` 交給 `[test] command` 在工作樹逐檔執行。沒有設定執行器時，符合上述命名且檔名為合法 Python 模組名稱的檔案用 unittest。其他測試資料檔、非合法模組名稱的 Python 檔、執行器不接受的路徑和沒有執行器的 Bats 檔都記錄「未執行」及原因。

相關測試退出碼 0 代表通過，1 或 2 代表失敗並退回。5 標示沒有執行案例，只有全部已執行的相關測試檔都回傳 5 才因零案例退回。其他退出碼、逾時或無法啟動時，程式重試該檔一次。仍失敗就由 lead 上報。

設定 `[remote_test]` 時，相關測試檔一次送到遠端測試機執行，同時執行的檔案數沿用完整測試的設定，結束後清除遠端檔案。遠端連不上時先等待，逾時才上報，其他遠端異常直接上報，都不改在本機執行。沒有設定時在本機逐檔執行。

重播的結束碼 75 與 78 代表遠端環境問題，處理方式與相關測試相同（#1228）。75 先等待再重試，逾時才上報，78 直接上報。兩者都不退回，也不寫入進度檔，續跑時重新執行重播。其他非 0 結束碼照常退回。

重播與每個測試檔完成後，結果立即寫入 `.box/lead-i<issue>-pr<PR>-r<輪次>-<完整 head>.progress`，此檔屬於控制檔，只由程式寫入。同輪同一個 head 續跑時只補未完成的項目，head 改變就全部重跑。審查資料完成後刪除該檔。

1. Spec 核對需求和重播證據，Standards 核對規範與測試品質，驗收 tester 另試邊界情況。各角色讀任務指定的同一份檔案，可以查其他檔案。只有懷疑結果有誤時才重跑，交接時寫明原因。
2. 第一段通過後，程式使用最後把關帳號執行完整測試或等待 CI，核對本 head 的提交狀態，把結果寫回同一份資料。最後把關取得成功結果後才開始，仍須審查整個 PR。未設最後把關時，程式在派工前以驗收帳號驗證完整測試。
3. 同輪續跑時程式核對資料摘要。資料遺失或損壞就停止派工，head 改變就重新準備。檢查失敗時退回並附輸出，完整測試仍在進行時不派出最後把關。

## 修復派工（#712）

派工前依 [修復順序](rules.md#每次修復的順序712) 核對 Root cause 與最小範例。確認寫測試者用該範例重現失敗，實作者再做最小修正。同一審查問題第二次退回或達上限且無法依 #852 處理時，暫停自動修正，在 `## Root cause` 列出回報依據，重新核對根因與指令輸出。

同一 PR、同一外部決定下，已完成修正的阻擋項目若在新審查中再次出現，就立即上報。一般審查比對檔案與問題文字，最後把關比對修正項目，文字比對會合併連續空白。沿用舊結果不算新發現。

審查中的失敗檢查（例如 `requirements_met`）按面向、檢查 ID 與原因比對。同一次執行中，派修完成後下一次新審查若這三項都相同，立即附根因上報。跨程序重啟後，檢查項目重新計算連續失敗次數，更新 head 後仍可再次派修。累計退回上限照常生效。

## 命令列入口（#164）
lead agent 不自己摸索流程，而是在自己的 pane 執行 `use/lead_run.py`，由它走完 `run_issue`：

```
python3 -I .herdr-tracks/app/use/lead_run.py --config <設定檔> --issue <n> --slug <slug> --ws <ws> --cwd <cwd> [--base <分支>] [--decision "<使用者的決定>"] [--no-behavior] [--skip-issue-lint [原因]] [--dry-run]
```
- 建 worktree（`worktree-add.sh`）→ 驅動 builder（`herdr_drive.py`，任務含紅綠證據與 Test seams）→ PR 閘門（`pr_gates`，#126）→ 驅動 reviewer 的 Spec 與 Standards 與 tester（各自帳號、全新 context）→ 退回修正或合併（`--merge`）→ 清理（`cleanup.py`，清理留言貼回 issue）→ 最終交接留言（forge 上的唯一完成記錄；lead 不回傳 coordinator，#371）。
- 所有 agent 都由 `herdr_drive.py` 在 herdr 內啟動，名稱 `i<n>-<agent>-builder`、`-review-spec`、`-review-standards`、`-tester`（reviewer 與 tester 第 2 輪起名稱加 `-r<輪次>`，見「每輪重啟（#247）」）；帳號依設定檔的角色（builder、reviewer、tester），lead 自己的帳號用於 gh；合併由 `lead_run` 內部呼叫（`lead_io`），lead 的 Bash 不自己下 `gh pr merge`（政策只對 admin 放行，#254）。
- 重跑安全：driver 以任務內容 hash 記錄，同一任務不會重複交派；每輪審查的任務帶輪次，退回修正後會重新審。
- **續跑偵測（#210）：** 重跑時先從 GitHub 的既有狀態判定階段，不依賴本機記憶。
  - 沒有對應 PR，或有 PR 但沒有 builder 的成功交接（`role=builder`、`phase=build|fix`、`status=ok`）→ 從頭開始。
  - 有 builder 的成功交接且 PR 仍開著 → **不得再啟動 builder**，直接進入閘門與審查（verify）。
  - PR 已合併 → 不再驗收、不再合併，只補收尾（清理、最終交接留言、回報）；最終交接留言已存在就不重貼。
  - PR 已關閉但未合併 → **不再 blocked 保留（#243）**，與 PR 已合併一樣由 lead 自動整組關閉 issue team（`lead.close_team`，順序見 `cleanup.md`），留言記錄原因與結果後以 `done` 結束（最終交接留言）；合併途中 PR 被關閉（例如移出 merge queue，`ClosedUnmergedError`）也走同一條路徑。同一個 issue 要重做時，先以 `--ignore-pr <n>` 放棄舊 PR，否則會被整組關閉；放棄後 lead 不重用該分支名，新一輪改用下一個 `-r<k>` 分支（#521，規則同 #504），因為遠端仍保留舊分支，同名分支推送不是快轉。
  - **上一輪已收尾時開新一輪（#504）：** 已關閉未合併的 PR 若在 issue 上已有帶該 PR 編號的完成回報（交接區塊 `phase=report`、`status=ok`），視為已收尾的上一輪，不再整組關閉；lead 改用下一個分支 `<type>/<n>-<slug>-r2`、`-r3`…（每個候選分支以 `gh pr list --head <分支> --state all` 查，不受最近 PR 筆數限制；取第一個沒有已收尾 PR 的分支，worktree 為 `worktree/<n>/<slug>-r<k>`），重跑時同樣的規則會回到同一個分支。同名分支不重用，因為遠端仍保留舊分支，新提交推送不是快轉。換分支時上一輪的 `<box>/lead-<n>.state.json` 改名為 `lead-<n>.before-r<k>.state.json` 保留，新一輪的修正輪數與審查輪次從零開始。「已回報」只認帶本輪 PR 編號的完成回報；`--abandon` 也以同一規則找本輪分支。`--dry-run` 不查 GitHub，顯示的仍是 `<type>/<n>-<slug>`。
  - **只認同一次工作的 PR（#216）：** PR 必須內文有 `Closes #<n>` **且** head 分支名等於本次分支（`<type>/<n>-<slug>`）才算。舊 PR 已關閉未合併、分支名不同（例如換 slug 或改用乾淨分支重做）→ 視為可新開，不 blocked；合併時同樣只認同分支名的未關閉 PR。
  - **`--ignore-pr <n>`（可重複）：** 同分支名的舊 PR 已關閉未合併、仍要重做時，明確放棄它；被放棄的 PR 所在分支視為已用過，lead 依 #504 的規則改用 `<type>/<n>-<slug>-r2`、`-r3`…（取第一個沒有已收尾或被放棄 PR 的分支，worktree 為 `worktree/<n>/<slug>-r<k>`，重跑回到同一個分支），不重用同名分支（#521）。只允許已關閉未合併的 PR（開著或已合併的拒絕，結束碼 1）；會在 issue 留言記錄並附機器標記 `<!-- herdr-tracks:ignore-pr:<n> -->`，同一個 PR 不重複記錄；之後重跑讀取標記，不必再帶參數。
  - 同一 issue 同時有兩個以上未關閉的 PR → 無法判定，記為 blocked，不猜。
  - 退回修正才會重啟 builder，而且一律以新增 commit 修正，不改寫、重排或刪除既有 commit（含紅綠對），不 force push。`<box>` 預設是 `<ws>/.box`（`herdr_drive.default_box(ws)`，`--box` 可覆寫；不再是 `<cwd>/.cache/agents`，lead 在 `src` 啟動時也不會弄髒 `src`，#214）。已用掉的退回輪數存在 `<box>/lead-<n>.state.json`，重跑時計入上限，不會因重跑而重置。
- **合併後收尾（#210，#466 修訂）：** 合併成功後依序關閉 agent、執行清理掛鉤、清理、貼最終交接留言、輸出回報行。每一步失敗都記錄並繼續做完其餘步驟。清理或掛鉤失敗時不以 `done` 結束、不貼 ok 的最終交接，改上報 blocked（`ready-for-human`，留言列出未完成步驟與原因），coordinator 因此不會關閉 lead；關閉 agent 或貼留言失敗時仍以 `done` 結束，結果的 `incomplete` 欄位列出未完成項。重跑只補做收尾，不會再嘗試合併。
- 開工前 issue 必須有完整的「## Test seams」（純文件的 issue 加 `--no-behavior` 略過）；缺漏時不會啟動 builder，而是上報 `needs_decision`（留言含具體錯誤、`介面：<檔案路徑或指令>｜抓得到：…｜抓不到：…` 的格式範例與兩個預設選項；格式見 `issue-scope.md`）。
- 開工前的 issue 格式檢查（`body_lint.check_issue`，#228）只套用新 issue：編號小於 `issue_lint_since`（由 init 寫入 `<ws>/.herdr-tracks/settings/`，#242）的既有 issue，Test seams 檢查（#121）與格式檢查一併豁免，與 `body_lint` 共用 `body_lint.is_exempt` 這一個判斷函式；缺設定就不豁免（stderr 警告，請使用者執行引導式設定），agent 不得自行宣告豁免或修改門檻；豁免時 lead 在 issue 留一則留言記錄（機器標記 `herdr-tracks:lint-exempt:<門檻>`，同一門檻不重複留言，dry-run 不留言）；舊設定檔的 `[gates] issue_lint_since` 會被拒絕；`--skip-issue-lint [原因]` 明確略過，並在 issue 留言記錄原因（機器標記為原因雜湊，同一原因不重複留言）。掛 research 標籤的 issue 不要求 Test seams（與 `body_lint`、03-research 表單一致）。`--skip-issue-lint` 不略過 Test seams。`--dry-run` 的計畫列出 `issue_lint`（門檻、是否套用、是否豁免、是否略過、警告）。
- `--base` 可省略：沒給就取 repo 預設分支（#176）——設定檔 `[workspace] default_branch` 優先，其次以 admin 帳號查 `gh repo view`（與預檢同一個 `resolve_default_branch`）；兩者都查不到就報錯結束（結束碼 1），不猜 `main`；`--dry-run` 不做 `gh repo view` 查詢，沒有 `--base` 也沒有 `default_branch` 時計畫的 `base` 為 null（#475）。明確給 `--base` 時以指定為準。worktree、PR 目標與合併檢查都用同一個解析結果。
- `--dry-run` 只印出計畫（分支、worktree、各 agent 與帳號），不啟動任何 agent、不碰 GitHub；需要查 GitHub 才能確定的項目列在計畫的 `unchecked`（`research`：未查 research 標籤，步驟以非研究 issue 列出；`base`：未解析預設分支）（#475）。

| 結束碼 | 意義 | lead 要做的事 |
|---|---|---|
| 0 | done | 結束 |
| 2 | blocked（角色啟動失敗或已上報） | `reason=start_failed` 由 lead 處理，不轉送。其餘由 coordinator 監看 forge 留言與標籤，舊隊伍若有常駐 lead 才由它轉送上報 |
| 3 | 需要決定，或 GitHub 連續失敗達到等待上限 | 查看標準輸出的原因。GitHub 逾時時程式依序排入上報留言與 `needs-coordinator` 標籤，連線恢復後由既有佇列補送 |
| 4 | 短暫重試後仍無法取得同一 issue 的執行鎖 | 保留原程序，由它繼續工作。狀態刷新時的短暫鎖定解除後，重試即可取得鎖 |
| 1 | 參數或設定錯誤 | 回報使用者 |
| 6 | use 預檢未過：`<ws>/.herdr-tracks/init.json` 不存在、損毀、缺項或未完成（#251；`--dry-run` 也受管，沒有略過旗標） | 不啟動；stdout 的 JSON 列出缺項與修正指令，回報使用者，由使用者執行 init（見 `preflight.md`「use 預檢」） |
| 7 | 沙箱預檢擋下（`[sandbox]` 已啟用但預檢未過，#280；`--dry-run` 也受管，沒有略過旗標） | 不啟動。`report` 是本機診斷（`blocked #<n> <issue 連結>`），不符合 coordinator 接收的 session message 的標籤與留言連結格式。lead 在 issue 記錄遮蔽後的失敗原因，不轉送該欄位 |

起始留言遇到 GitHub 暫時錯誤時，程式保留待送項目，核對留言標記後補送，送達才派工。額度用盡時依重置時間等待。進入共用重試流程後，程式持有執行鎖，每隔 60 秒從已保存的進度接續，不啟動 lead。連續等待上限為 `RATE_LIMIT_TIMEOUT`（3660 秒）。

每項操作取得有效回應後，程式清除該項的累計等待時間。GitHub 回報沒有必要 CI 也算查詢成功。必要 CI 確定失敗時立即上報，即使檢查名稱含有 `network` 也不重試。合併回應遺失時先核對 PR，確認已合併後清除合併計時，再接續收尾。帳號與權限錯誤維持原有處理。

## 只審查已完成的 commit（#844）

程式與測試都已寫好，只缺兩份獨立審查時使用。不需要 PR，也不啟動 builder 與 tester。

```
python3 -I .herdr-tracks/app/use/lead_run.py --config <設定檔> --issue <n> --slug <slug> --ws <ws> --cwd <cwd> --review-only <完整 SHA 或分支> --review-from <起點完整 SHA> [--dry-run]
```

- 分支在開始時解析成完整 SHA，先找本機分支，再找 `origin/<分支>` 的本機紀錄，不會先 fetch。短 SHA、不存在的 SHA、起點與對象相同、起點不是對象的祖先，都以結束碼 1 拒絕，不啟動 agent。
- 只派 `reviewer-spec` 與 `reviewer-standards`。agent 種類、帳號、名稱、唯讀限制與核准政策由設定檔的角色解析，與一般流程相同。
- 結果寫在 `<box>/review-only/<n>/<識別>/`，每次執行各有一個目錄。`reviewer-spec.json` 與 `reviewer-standards.json` 含 `role`、`head_sha`、`base_sha`、`status`、`blockers`，`summary.json` 是合併結果。標準輸出附 `summary_file` 路徑。
- 兩份結果都是 `pass`、SHA 相符且沒有阻擋項目，合併結果才是 `pass`。任一位失敗、沒有結果或需要人處理時為 `fail`，原因列在 `blockers`。
- 審查期間分支移動時，結果仍只對原 SHA 有效，`branch_moved` 為 `true`。
- 結束時只關閉這次開的 pane，關不掉的列在 `unclosed_panes`。開始前已有同一 issue 的 reviewer pane 時拒絕執行，不關閉也不沿用。

限制：

- 不修改程式、不推送、不開 PR、不合併，也不在 issue 或 PR 留言。不能與 `--abandon`、`--decision`、`--ignore-pr`、`--skip-issue-lint` 併用。
- 結果不寫入一般流程的審查輪次，不能當成已通過驗收。之後走一般流程仍要重新審查與把關。
- 不執行完整測試。沒有本機分支指向審查對象時無法重跑紅綠，reviewer 會在 `summary` 註明。
- 與一般流程共用同一個 issue 的執行鎖，不能同時執行。

結束碼 0 為通過，1 為不通過或參數錯誤，4 為同一 issue 已在執行。預檢與沙箱的結束碼 6、7 與上表相同。

## 寫測試的 tester 與 builder 從綠燈開始（#426）
`[forge.accounts] test_writer` 必填（#428）：`lead_run` 一律走新鏈路（#413 第一步）；沒有這個帳號時結束碼 1 拒絕執行（含 `--dry-run`），不退回 builder 自寫紅燈的舊流程。

- **先紅：** builder 之前依 `[roles] test_writers`（#414，依序，預設 codex → claude）逐位派出寫測試的 tester。名稱 `i<n>-<cli>-test-writer`，第二位起加 `-r<序號>`；每位都是全新 agent，版面在 tester 欄的 `tester#<序號>`。第一位依 Test seams 寫測試，之後每位確認前一位的測試、必要時補寫，確認結果寫在交接留言。每位都以 `commit_tdd.py` 提交紅燈 commit，作者是 `test_writer` 帳號的 noreply 身分（身分記錄比照 #408，記錄標 `role=test_writer`）。任一位回報受阻就停下上報，不派 builder。
  - **純同步退回（#976）**。決定須為 `return`，驗收條件不變。決定文字只接受「只併入 origin/main 並同步測試文件」或「只合併 origin/main 並同步測試文件」。分支名稱換成設定的基底。句尾可加「。」。其他寫法或有額外要求時照常派下一位。
  - 第一位完成後，lead 核對本輪每筆提交均為 premise。新增測試檔須由基底新增且內容與模式完全一致。既有檔案逐一將修改區間映回共同祖先，核對基底實際改動的位置與內容。保留相鄰的分支斷言或其他檔案有衝突，都不影響這項核對。有文字差異但內容與基底不同的檔案可用工作區設定檔選填的 `[sync] command` 重產，例如 `command = ["python3", "-I", "tools/sync.py"]`。參數格式與檢查同 `[test] command`，兩者獨立。指令在本輪開始時的拋棄式快照根目錄執行，限時 30 秒，須完整比對檔案。請使用可信任、只寫入目前目錄內的指令。
  - 刪除測試檔、變更檔案模式、移除分支自有斷言或無法核實變更時，照常派下一位。分支與本輪的差異都要檢查。若檔案已變更但 Git 未提供可解析的 `@@` 文字區塊，即使重產結果相同，也派下一位。讀不到基底、需要重產但未設定指令、重產失敗、逾時或內容不符時也照常派工。
  - 核對通過後，lead 在 issue 記錄略過依據。留言送達或同一則依據已進入該 issue 的待送佇列，才略過後續測試撰寫者。併入後的審查與完整測試照常執行。
- **後綠：** builder 的任務改為不得修改紅燈 commit 的測試檔、寫最小實作提交綠燈（`Red:` 指向對應紅燈；一個實作讓多個紅燈通過時，一個綠燈可帶多行 `Red:`，#555），之後可做（REFACTOR）整理。派 builder 前身分記錄改標 `role=builder`。
- **收掉已完成的寫測試 tester（#566）：** 寫測試的 tester 完成後不會再被沿用，`Runner.retire_writers` 以 `team_layout.retire_finished` 收掉它們的位置（`tester#2` 起）與同名 agent：一輪寫測試全部完成、寫入 `writers_done` 後、派 builder 前；新一輪寫測試開始前（收前幾輪）；每次 `verify` 依狀態檔的 `writers_done` 先收第 1..`writers_done` 輪（不論 builder 是否已完成，例如 PR 已建立、review 退回後又回到寫測試的重跑；進行中的那一輪不動），再派 builder、寫測試或 review。builder（修正輪沿用）、lead 保留。`Runner.finish_reviewers` 用 `team_layout.mark_finished` 立即回收完成的審查位置。已被取代的寫測試 tester 即使停在 `blocked` 也會回收，工作中的位置留待重試。
- **測試有誤：** builder 不自行修改測試，結果檔回報 `tests_wrong` 並填 `needs_decision` 與說明；續派與上報一律依 [達上限後的續派與上報表](#達上限後的續派與上報852) 判定，任何續派前先檢查 `needs_decision`（非 `none` 或缺少分類時第 1 次即上報，經白名單驗證加強測試後直接續派也計次，第 3 次一律上報，新的 coordinator 決定生效後次數歸零）。續派時 lead 以全新的寫測試 tester 重跑一輪（序號接續），第一位的任務附 builder 的說明，第二次交回原 test_writer 後須通過前提驗證再派 builder。builder 的說明與輪次記在 box 狀態檔（`writer_feedback`、`writer_cycle`）；寫測試的一輪中斷（例如等候核准）後重跑，接續同一輪、同名同任務的 tester，不退回第 1 輪（#514）。
  - 每輪派寫測試的 tester 前，lead_run 都走同一套檢查，包括首輪、退回測試、達上限後以 `return` 重開及中斷續跑。新一輪若有未提交的實作，程式先把暫存區與工作樹的差異（含未忽略的新增檔）分別存為 `<box>/i<編號>-builder-*/index.patch` 與 `work.patch`，確認工作樹回到 HEAD 才派 tester。全部 tester 完成後，程式依序還原兩份變更再派 builder，同一檔的暫存與未暫存內容也會分開保留（#682）。
  - 每輪只檢查一次是否需要存檔。起初乾淨也會記錄輪次，同輪重跑保留 tester 尚未提交的修改。若有 `MERGE_HEAD`，程式保留現場並上報，先依合併流程處理完再重跑。
  - 存檔或還原失敗時停止派工並上報。保留現場及兩份 patch，核對 `git status --porcelain -uall`、`git diff --cached`、`git diff` 與上報的存檔目錄。由獲授權的人員依 `writer_backup.phase` 處理，勿手改狀態檔。
    1. `saving` 時先確認兩份 patch 完整涵蓋實作，再人工完成隔離，使暫存區和工作樹回到 HEAD。續跑會沿用存檔，待 tester 完成後還原。
    2. `restoring` 時逐檔比對已套用的部分，人工補齊實作並保留測試修改。確認新增、刪除與暫存內容正確，且 `git ls-files -u` 沒有輸出。續跑會直接交回 builder，不再套用 patch。
    3. 完成上述對應步驟後，請 owner 或 coordinator 以新的 `--decision` 記錄人工處理結果，再重跑原指令。程式依可信決定確認復原，無法代替人工核對內容。若 tester 已回報無法完成，排除原因後也須帶新的決定，直接重跑會沿用舊結果。
- **白名單（#685）** 只採用政策檔 `lead_whitelist` 列出的完整類別。兩類都用 `use/lead_decision.py`，要求可還原、限本 issue 範圍、不碰閘門、對外最多推送與留言。新增或放寬工作區授權須經人類核准。
  - `strengthen_tests` 只接受 PR 已有的 Python 測試檔與乾淨的 HEAD。前提驗證以狀態檔記錄的寫測試開始前 HEAD 為比對基準，不要求分支已推送；其餘情況比對本機 origin 追蹤分支。測試數不能減少，不能刪斷言或加 skip，已提交紅燈的失敗名稱須保留，並通過 `accept.py --replay`。沒有可比對的基準或紅綠配對時上報。成功後只續派一次 builder。
  - `stash_builder` 用 `--before` 與 `--after` 比對原檔和套回 patch 的快照。從 stdin 讀取範圍、可還原性、對外操作、issue 與 worktree 編號和推送狀態。檔案清單與內容須逐位元組一致，限同一 issue 且不得推送未提交內容。腳本只驗證，暫存操作由 #682 處理。
  - 程式檢查修改種類、既有敘述與兩版實跑結果。既有測試方法內可在任何位置新增敘述，只有賦值、import 與 pass 可修改或刪除。其餘敘述須保留原內容、順序與所在區塊，包含 with、for、if 各分支及 try 各區塊。兩版各自以獨立子程序執行 unittest，逐項核對探索與成功識別碼，無法驗證就上報。
  - 既有案例只有輸入資料改變時另外處理（#1219）。程式追蹤改變的字面值，確認只流向受測呼叫的引數，且預期值、斷言、案例數與略過設定都沒有變，才派一位全新的 tester 核對。核對通過後在 issue 留紀錄並續派 builder。不通過就留下原因並停止續派。字面值流到斷言或略過設定，或無法確認只是輸入時，一律拒絕，賦值中的字面值也適用。拒絕訊息列出提交、檔案、案例與不符的項目，結構無法判讀與執行結果不符分開回報。兩版仍須各自全部通過。
  - 呼叫的引數要算輸入，呼叫結果須流到斷言、比較或另一個呼叫，且同一處的其他運算元只由字面值、純計算或這次呼叫自己的結果組成。屬性讀取、匯入的名稱、匯入函式的結果與來源不明的值一律拒絕。例外是以模組名稱呼叫的結果放在斷言第一個引數時，可與只用字面值建立的匯入物件比對。結果沒有被使用時視為無法確認，例如只準備資料的呼叫，`assertRaises` 區塊內的呼叫除外。呼叫同檔 `skip` 開頭的輔助函式，內部沒有略過時不算新增略過。
  - 重播以結束碼判定，已由 premise 撤回的配對不計入。不通過時列出預期與實際組數及不通過的配對。工作樹有變動時列出檔案。
  - 決定前在 issue 留類別、各項檢查的指令與結果，結尾加 `[decision:lead-<雜湊>]`。最後把關時 reviewer 須逐項核對 lead 紀錄及對應測試差異，檢視斷言是否變弱、賦值語意（含別名改指向與右側呼叫替換）、既有 import 來源變更，以及測試是否改寫 unittest 或偽造結果。
- **tests_wrong 上報後的決定（#514）：** 上報時記下 `tests_wrong_hold`（輪次與當時的決定雜湊）。之後以 `--decision` 記下新的可信決定（lead／admin 留言、`[decision:owner-…]` 或 `[decision:coordinator-…]`，雜湊與上報時不同）再重跑：先開新一輪寫測試（序號接續），重開時清除 `premise_pending` 並歸零狀態檔次數，寫測試 tester 的任務附決定全文與最新的 builder 說明，寫完再派 builder。從這一輪重新計算退回次數（`writer_base`）。再次回報 `tests_wrong` 時，依 [達上限後的續派與上報表](#達上限後的續派與上報852) 判定。沒有新決定、作者不可信，或決定不是接在 `tests_wrong` 上報之後（例如 builder 回報 `blocked_real`）時不開寫測試輪次，決定只進 builder 任務。寫測試 tester 的任務一律附已記錄的決定。
- **修正輪也一樣（#570）：** 寫測試階段依狀態檔判斷，不看 PR 是否已建立。修正輪（review 退回、PR 已存在）上報後重跑，`resume_state` 會把 builder 視為已完成，但只要有 `tests_wrong_hold` 且帶新決定就照上條重開；`writers_done` 小於 `writer_cycle`（例如寫測試 tester 因 `TeamLayoutError` 沒建立就中斷）時，先執行該輪寫測試，再由待修正的那一輪派修正 builder；沒有待修正輪次（最後一輪的 fix 已完成或沒有紀錄）時直接派 builder 接手新紅燈，再進 review。沒有 `writers_done` 紀錄的已建立 PR 不補派寫測試。
- **文件與研究 issue（#447）：** `--no-behavior` 或掛 research 標籤（派工前一律以 forge 標籤判定，不受既有 issue 豁免影響）的 issue 不派寫測試的 tester，dry-run 計畫的 `red_by_test_writer` 為 false；builder 任務不要求紅燈，PR 閘門以 `require_red=false` 略過 `commit_chain`、`red_by_test_writer`、`builder_no_red_test_change`、`red_tests_only`，spec 也不要求紅綠重跑；但 PR 改到程式檔（.py、.sh 等，測試檔除外）時 `commit_chain` 失敗，須拆出行為 issue（#455）。驗收 tester 與兩段審查（含最後把關）照常。
- **驗收 tester：** 綠燈之後沿用現行事後驗證（重跑紅綠、以錯誤輸入打程式；重跑紅綠只經任務帶入字面值的 `accept.py --replay`，spec、standards、最後把關同樣用它，#572），agent 取 `[roles] acceptance`、帳號取 `[forge.accounts] acceptance`（沒設定時沿用 tester）。審查見「兩段審查（#429）」。
- **程式把關（新鏈路由 commit_tdd、PR 閘門與政策強制，#426）：** `commit_tdd` 依身分記錄的角色拒絕 builder 的紅燈、寫測試 tester 的非紅燈與測試檔以外的暫存檔。PR 閘門的 `red_by_test_writer`、`builder_no_red_test_change`、`red_tests_only` 由 `lead_run` 帶入帳號後生效。政策角色 `test_writer` 的檔案編輯只放行測試檔與 `<box>`。動作當下即拒絕（#428）：政策不讓 `test_writer` 執行 `git reset`、`checkout`、`restore`、`rm`、`mv`、`stash`、`clean`、`switch`、`merge`、`pull` 等指令（只留 `git add`、執行測試與 `commit_tdd.py`）；claude 寫測試者以 `hooks/edit_scope_guard.py` 啟動（`herdr_drive --edit-guard`、`--shell-guard` 併入 `--settings`；遠端改上傳設定檔，#433），Write／Edit 套用與 codex 編輯提示相同的判定，Bash 的寫檔目標只能是測試檔或 `<box>`（#433）；builder 以 `commit_tdd` 提交時，暫存檔與身分記錄 `base` 以來紅燈 commit 的檔案重疊就拒絕，不等 PR 閘門。

## 兩段審查（#429）
設定檔有 `[forge.accounts] final_reviewer` 時，審查分兩段；沒有這個帳號時維持單段（spec、standards 用 `[roles] review`）。dry-run 計畫以 `two_stage_review` 標示。

- **第一段：** spec、standards 改用 `[roles] code_review`（預設 codex）、reviewer 帳號，與驗收 tester 同時派出（#317 不變），照現行 `review_outcome` 判讀；不通過照舊退回 builder，不派最後把關。
- **第二段（最後把關）：** 第一段通過後才派 `[roles] final_review`（預設 claude）、`final_reviewer` 帳號的全新 agent，名稱 `i<n>-<agent>-review-final`（第 2 輪起加 `-r<輪次>`），識別 `final-r<輪次>`，版面槽位 `reviewer-final`。任務附第一段與驗收 tester 的結構化結果，看整個 PR（diff、紅綠鏈、驗收結果、第一段結論），結果檔 `verdict` 為 `pass` 或 `fixes`。
- **退回原因（#857）**　最後把關必填 `return_reasons`。通過填空陣列，退回至少一項，依 `fixes` 順序逐項填寫。筆數不同時要求重寫，重寫後仍不同就將所有修正列為 `defect`，保留每項全文供跨輪比對。
  - `behind_base` 表示分支落後。lead 先用 `git fetch` 更新 `origin/<base>`，再用 `git rev-list --count <head>..origin/<base>` 確認落後筆數大於零。更新失敗會記入 `stages.base_fetch`。核實的落後不列入跨輪問題清單。
  - `full_suite` 表示完整測試失敗。lead 核對本輪 head 與指定帳號的完整測試狀態，須為失敗且結束碼非零。
  - `defect` 包括其他問題、原因不明及上述核對失敗的項目。lead 逐條將回饋交給 builder，依 `--max-failures` 限制修正次數，達上限時依 [達上限後的續派與上報表](#達上限後的續派與上報852) 判定續派或以 `coordinator_decision` 上報。
- **程式把關（兩段審查由 lead_run 與合併閘門強制，#429）：** 開輪前使用者設定的 `final_review` 與 `coding` 同廠牌且沒有 init 同廠牌記錄就停下上報、不派任何 reviewer；依額度自動換人後，沒有不同家可用時可以同廠牌（#1147）。最後把關派出後比對 builder、寫測試的 tester、本輪第一段與驗收 tester 的 session，相同（沿用參與過本 PR 的 agent）就不採用並上報。兩段結果分別寫入狀態檔該輪的 `stages`（寫入後不可改），合併前 `lead.run_issue` 呼叫 `Runner.merge_guard`：驗收對象 head 最近一輪（沿用的輪次追到來源）的 `verdict`、`code_review`、`final` 都是 `pass` 才合併，否則以 `coordinator_decision` 上報。最後把關仍在跑時重跑接續同一輪，不重派第一段，閘門保持關閉。
- **核准與交接：** 最後把關列在 `steps()`，停在核准畫面時一樣帶自己的 `approve_cmd`（#422）；交接區塊不合格時依內文 `final-r<n>` 退回該輪最後把關補交接。
- #308 的 `coding≠review` 已退場：第一段可與 builder 同廠牌，廠牌分離由 `final_review≠coding` 負責（`config.md`）。

## 每輪重啟（#247）
reviewer（Spec、Standards 各一）與 tester **每一輪 review 都是全新 agent**（新 session，不帶上一輪對話，避免被上一輪判斷錨定）；包含退回修正後的下一輪。builder 沿用同一個 agent 與 session（續跑，保留實作 context）。這由 `lead_run.py` 的程式強制（`use/round_restart.py`），沒有續用上一輪 reviewer 或 tester 的路徑，不靠文字約定。
- **重啟檢查（`round_restart.start_round`）：** `Runner.verify` 在每輪閘門通過後、派工前呼叫。依序：① 檢查 issue 上的輪次標記沒有倒退或重複；② 對 tester、reviewer-spec、reviewer-standards 各自先呼叫 `team_layout.retire_slot` 關閉舊 pane，再依 `herdr agent list` 以 pane id 關掉該角色殘留的 agent（失敗重試一次），驗證 agent 與 pane 都不在；③ 寫入本輪記錄；④ 之後 `herdr_drive` 以 `ensure_slot` 在同一位置啟動新 agent（位置表順序不變，見 `team-layout.md`）。**派工前**：該角色所有還活著的 agent 一律先關閉（不判斷它新舊，所以舊 agent 不可能被沿用）；agent 名稱沿用先前任何一輪的記錄就拒絕派工；herdr 呼叫失敗（無法確認舊 agent 已關）一律不派工；仍關不掉就丟 `RestartUnavailable`，保留隊伍，停給 lead 檢查角色與 pane 後重跑。重啟檢查訊息只寫角色與 pane，不含 CLI 名稱（#24）。
- **角色啟動失敗（#977）**：初派或換輪重啟失敗由該 issue 的 lead 查看 `detail` 中的角色和原因，沿用同一決定與任務重跑，或換用設定中的另一家。只有 `detail` 列出候選時才換家。在本 issue 原先使用的專用設定檔 `[roles]` 指定候選，保持 `--config` 路徑不變重跑同一任務。寫測試者用 `test_writers`，只替換失敗者所在的項目，保留順序、供應商不得重複，並遵守與 builder 的隔離規則。驗收用 `acceptance`，規格或標準審查用 `code_review`，最後把關用 `final_review`，builder 用 `coding`，研究用 `research`。兩個審查角色共用 `code_review`，換家只套用到失敗的角色。保留 init 記錄、帳號與角色隔離，換家後仍失敗或同輪其他角色停住時可沿用同一指令與設定接續，該輪完成後還原設定。同一 PR 同一輪會記住換家後完成審查或驗收的供應商，沿用已完成的結果，不要求新決定。同一任務跨次累計嘗試次數與原因，已耗盡的供應商不再列為候選。只有 lead 無法處理時才上報，附已試次數與原因，例如登入失效交給人、額度耗盡且沒有其他家可用才交 coordinator。coordinator 只介入 lead 本身停住的情況。
- **同時派出（#317）：** 每輪的 tester、reviewer-spec、reviewer-standards 同時派出：`Runner.verify` 先以 `herdr_drive --poll-s 0` 逐一交派（只交派不等；交派依序以免同時改 issue team 版面），三位都在跑之後才等結果：以 10 秒為單位輪流查看仍在工作的角色，合計最多 480 秒（`ROUND_SLICE_S`、`ROUND_POLL_S`）；任一角色停在核准畫面就立即連同其他停住的角色回報，不等其他角色完成（#665）。某一位仍在跑（結束碼 4 等待中）時其他位已在工作，重跑只繼續等待，不重複交派。
- **名稱與識別：** 第 1 輪沿用 `i<n>-<agent>-review-spec`、`-review-standards`、`-tester`；第 2 輪起加 `-r<輪次>`（例如 `i7-claude-review-spec-r2`）。識別是 `spec-r2`、`standards-r2`、`tester-r2`（不含 agent 或模型名稱，#24），寫入審查任務、狀態檔與 issue 留言。**派工後** `confirm_fresh` 再確認新 agent 的 session 不同於先前任何一輪，且（herdr 有提供啟動時間時）不早於本輪開始；不符就不採用這一輪的結果並上報（herdr 目前沒有啟動時間欄位，所以主要靠 session 與本輪開始時間記錄）。
- **狀態檔：** `<box>/lead-<n>.state.json` 的 `rounds` 記每輪的開始時間、各面向的識別、名稱、pane、session，以及被取代的上一輪 agent 與關閉結果；與 `fix_rounds` 合併寫入，互不覆蓋。重跑（結束碼 4 處理後以相同指令重跑）時輪次不變：本輪已重啟過就**不再動任何 agent**，不會關掉正在工作的 reviewer。
- **交接留言：** 每輪開始時 lead 在 issue 留一則留言（交接區塊 `phase=review`、`role=supervisor`（交接協定保留的舊別名），內文列出新 agent 的識別與名稱、被取代的舊 agent 與關閉結果，結尾機器標記 `<!-- herdr-tracks:review-round:<輪次> pr=<PR> spec=spec-r<輪次> … -->`，綁定 PR；同一輪不重貼）。輪次以 GitHub 為準（#210）：狀態檔遺失時，同一個 PR 的標記已到第 N 輪，這一輪就不低於 N（不會因為狀態檔不見而倒退被擋）；換 PR 重做（`--ignore-pr`）時舊 PR 的標記不算。驗證（輪次與 agent 識別不得與上一輪相同）：標記的識別必須與輪次相符、輪次不得倒退或重複，狀態檔相鄰兩輪同一面向的名稱、識別、session 不得相同（`round_restart.marker_problems`、`sequence_problems`）；違反就不派工並上報。
- **輪次上限不變：** 沿用既有的 `--max-failures`（`lead.MAX_FAILURES`，預設 3）；重啟不重置 `fix_rounds`。連續失敗超過上限時先依 #852 核對原因。
- **整組關閉的關係：** 每輪取代關閉是 `cleanup.md`「完成即關閉、整組一次關閉」（#233）唯一的例外；PR 關閉後的整組關閉仍關閉最後一輪的 agent 與 builder，並一起刪位置表。

## 審查結果綁定 patch-id（#307）
由 lead 程式判定哪些審查結果可沿用（`Runner.reuse_round`、`round_restart.patch_id`／`reusable_verdict`）。新 head 一律不沿用退回結果。修改內容改變時照「每輪重啟（#247）」重審。
- **計算：** 每輪在 worktree 以 `git merge-base origin/<base> HEAD` 取 merge-base，算 `git diff <merge-base>..HEAD | git patch-id --verbatim`（`--verbatim` 隱含 `--stable`，另外不忽略空白：Python 縮排或行尾空白改了都算內容變更）。只計算：不 rebase、不 fetch、不改任何 ref。commit 訊息、commit 的切法、空 commit 與 merge-base 的移動都不影響結果；改一行空白、新增檔案、改二進位內容會改變結果。
- **記錄：** 每輪審查結果收齊後，把 PR、`patch_id` 與 `verdict`（通過或退回與回饋）合併寫入 `<box>/lead-<n>.state.json` 該輪的 `rounds` 記錄。
- **比對通過結果**　閘門通過後，只比對最近一輪有結果的記錄。PR、patch-id 與決定相同且來源可信時，可沿用通過結果。兩段審查仍須核對新 head 的最後把關交接與完整測試狀態，必要時重派最後把關。整輪沿用時記錄 `reused_from`，並在 issue 留交接留言（`phase=review`、`role=supervisor`），附機器標記 `<!-- herdr-tracks:review-reuse:<輪次> pr=<PR> from=<沿用輪次> patch=<patch-id> -->`。內容改過又改回原樣仍要重審。
- **用過豁免的結果（#803）**　第一段有檢查項靠 `approve` 決定豁免時，該輪的 `first_stage` 以 `waived` 記下使用時的 head 與檢查項。head 改變後不沿用該輪，也不只重跑最後把關，一律從第一段重審。有決定但沒有用到豁免的結果照上一條沿用。
- **退回後的重審（#857）**　同一 PR 換 head 後，只有決定與 patch-id 不變、第一段已通過、沒有審查發現，且最後把關的退回原因全是核實的 `behind_base` 或 `full_suite`，才沿用第一段，只重跑完整測試與最後把關，該次同步不計入 `fix_rounds`。其他退回從第一段重審並計次，包括有 `defect`、修改內容改變及舊紀錄缺少 `return_reasons`。PR 不同、patch-id 算不出來或狀態檔遺失時也重新派工。

## 審查結果綁定 head（#355）
輪次由狀態檔決定，不靠 lead_run 行程內的計數（重跑是新的行程）。由 lead 程式判定（`Runner._pick_round`、`round_restart.last_round`／`same_target`／`mark_fix`）。
- **記錄：** 每輪開始時把審查對象（PR、`head`、`patch_id`）寫入該輪記錄；審查任務文字帶 head 與 patch-id，herdr_drive 的任務 hash 隨之改變，舊結果檔不會被回傳；輪次與沿用的交接區塊 `head_sha` 填該 head。
- **開新一輪：** 最近一輪的 PR、head、patch-id 任一與目前不同（含沒有 `head` 的舊記錄）就開新一輪（最近一輪 + 1），舊結果一律視為過期。
- **同一個 head 重跑：** 對象相同且已有結果，回傳該輪結果但不開新一輪、不再計失敗；builder 在同一行程已依該輪回饋回報修完卻沒有新 commit，上報 blocker，不空轉。
- **失敗次數：** `fix_rounds` 每輪審查結果最多計一次，符合上述免計次條件時在 builder 完成後扣回暫計次數（記在該輪的 `fix`），閘門或證據不齊的退回照舊每次計一次；`lead.run_issue` 依 `fix_rounds` 的實際增量計算上限。builder 的修正任務帶「第 N 次退回修正」（N＝已計的 `fix_rounds`），新一輪的回饋即使與上一輪逐字相同也會重新交派。
- **重跑接續：** 該輪的修正已交給 builder 但未完成（`fix.done` 為假），重跑時先以同一份回饋接續 builder，不重建、不重審；狀態檔已有同一個 PR 的審查輪次時續跑從驗收接。

## 沿用條件與決定重審（#358）
由 lead 程式判定（`round_restart.reusable_verdict`／`verdict_trusted`／`record_verdict`／`decision_key`、`Runner._pick_round`）。
- **缺 head 不沿用：** 與 `same_target` 一致，上一輪記錄沒有 `head`、或沿用來源（`reused_from` 一路往回）有缺 head 的輪次，一律不沿用、開新一輪；patch-id 相同也一樣（修正前的記錄可能已被改寫）。
- **既有輪次不可變：** `record_verdict` 只寫當輪；該輪已有結果只能寫入完全相同的內容，開輪時寫下的 PR、head、patch-id、決定不得改值，違反丟 `RoundImmutable`（不寫入，`verify` 上報）。
- **新決定開新一輪：** `--decision` 記下的 owner 或 coordinator 決定以內容雜湊記入輪次。一般情況下，雜湊不同，同一個 head 也開新一輪審查，同一組決定重跑不重開。lead 自己記錄的決定不算。
- **閘門或審查達上限後（#714）**，上報時保存 PR 編號、決定雜湊與最後回饋。請先用 `coordinator.py decide` 在 issue 記錄帶有 `--kind` 的決定，再重跑 lead。若要用 `--decision` 轉述，決定者與文字要和原留言一致，才能沿用原標記。只轉述一般文字會產生無類型留言。
  - 重跑時讀取最新可信的 owner 或 coordinator 決定。新決定須有唯一一行 `類型：return` 或 `類型：approve`。缺少、重複或其他類型都停止上報，不沿用舊決定的類型。
  - `return` 以派工前的 PR head 為準，先交給寫測試的 tester，再交給 builder。未啟用紅燈鏈路時直接派 builder。兩者都收到決定全文與最後回饋。中斷時接續未完成的修正。builder 回報完成後，head 未變就停止，同一決定不重派。之後推送新 head 可直接進入閘門與審查流程，另給新的 `return` 則再派一次修正。
  - 修正期間若寫測試受阻或兩次 `tests_wrong` 後上報，仍先檢查最新決定的類型。新的 `return` 會開一輪寫測試，解除 `tests_wrong_hold` 時一併交付 builder 指出的測試缺口。
  - `approve` 取消待續的寫測試與修正工作，解除 `tests_wrong_hold`，直接檢查閘門。閘門通過後可重審同一個 head。要讓某個未通過的檢查項不再退回，記錄決定時加上 `--waive-check`（#803，見 `decisions.md`）。
  - builder 證據不齊而再次上報時，保留修正前的 head，以證據缺口更新最後回饋。同一個 `return` 重跑時仍須確認 head 已變更才開審查。
- **審查任務：** 有 owner 決定時附上決定全文與 PR 最新 5 則留言，讓 reviewer 判斷不改程式碼的處理；這份內容在開輪時記入狀態檔，重跑接續同一輪時沿用（任務 hash 不變）。

## 啟動（全部用 herdr）
一個 issue 開啟的所有 agent 稱為「issue team」：同一個 `i<n>` tab，左欄依序放 lead、reviewer-spec、reviewer-standards，右欄放 researcher（研究類）、builder、tester、reviewer-final 與額外 tester；重啟時補回原位（`references/team-layout.md`）。
coordinator 呼叫 `use/lead.py` 的 `launch(issue, 設定檔, workspace, cwd, lead 帳號)`：
1. 以 `use/team_layout.py`（`ensure_slot(tab, "lead")`）建立 `i<n>` tab，取得 lead 的根 pane；整個 issue team 的版面由它決定，見 `references/team-layout.md`，agent 不得自己 `herdr pane split`／`tab create`（政策擋下）
2. `herdr pane run` 以 lead 專屬帳號設定 `GH_TOKEN`（`gh auth token --user <lead>`；不用 `gh auth switch`，token 不落地）
3. `dispatch` 傳入 `cmd`，由 `herdr pane run` 直接執行 `lead_run.py`。有分配測試主機時，程式透過 `--test-host` 接收代稱，按需啟動 lead 時附在任務中。
4. `status --refresh` 先查 forge。未有結論時，舊隊伍依 lead agent 狀態判斷，程式派工依 `lead-<n>.lock` 是否持有判斷。程式重啟取得鎖後，下一次刷新可恢復「進行中」。

僅在舊入口未傳入 `cmd` 時，`launch` 才啟動常駐模型並傳送以下提示。

> 你是 issue #<n> 的 lead。依 tdd-workflow skill 的 references/lead.md，用設定檔 <路徑> 全權負責這個 issue 到完成：驅動 builder／tester、請 reviewer 審、依閘門判斷通過或退回、經 lead_run 合併（--merge；不自己下 gh pr merge，政策會擋）、清理。只有需要使用者決定或核准、需 coordinator 拆分 issue、自己處理後仍無法解決才傳訊上報（issue 依原因加 needs-decision／needs-info／ready-for-human／needs-coordinator 並留決策請求）；完成時留最終交接留言。lead_run 上報時 stdout 第二行是固定格式 `<標籤> #<n> <留言連結>`：以 SendMessage 原樣送給 coordinator session `<名稱>`，不加其他內容；done 不送；不得以 herdr 傳訊給 coordinator 或其他 lead。

lead 帳號是專屬帳號（設定鍵 `lead`，至少 WRITE，不與 builder、reviewer 共用，見 #142）。workflow 只是薄層；builder、tester、reviewer、researcher 也都是 herdr agent。

## 流程（`run_issue`）
1. 驗收（`io.verify`）：閘門（#126）與 reviewer 的 Spec／Standards 結論；blocker／major 缺重現證據或證據 SHA 不屬本 PR 的降為建議、不擋，base 已重現的記為既有問題，合併後列在最終交接留言待開後續 issue（#306，規則見 `gates.md`）
2. 通過 → 記錄 lead 能做的決定（批准、拒絕、退回、合併）→ `--merge` 走 merge queue（目標分支沒有 merge queue 時由程式自動排隊，見 `config.md`，#1153）→ 清理（#114）→ 留最終交接留言（#122）→ 回報 `done #<n> <交接留言連結>`。**合併不等使用者（#305）：** `lead.judge` 在閘門通過且審查 `pass` 時直接回傳 merge，`run_issue` 呼叫 `LeadIO.merge`（`gh pr merge <PR> --merge`）；`lead_run.py` 沒有另外的合併旗標，也沒有等待人核准的步驟。人只核准 milestone → main（#46），閘門（CI、hook、測試設定）歸人所有。
3. 未通過 → 把回饋交給 builder 修正再驗；達上限（預設 3 次）依 #852 處理，不無限重試

## 上報（只有四種，見 `escalation.md`）
非重大的事不上報（#305）：核准提示中政策未涵蓋的指令由程式分類，本機可還原者自動放行並記錄、違反 contract 或非重大者拒絕（送 `esc`，agent 自行改做法），只有固定的重大清單（推送到預設分支、刪除遠端資源、repo 設定、對其他 repo 留言、花費或憑證、系統權限、寫入工作區外）才上報；清單見 `boundaries.md`「未涵蓋指令的程式分類」。

| 情況 | kind |
|---|---|
| 需要使用者決定：範圍、seam、跳過、不可逆操作（lead 無權，#124） | `needs_decision` |
| 真正需要人處理的阻礙：重大清單、權限不足、登入、人工測試 | `unrecoverable` |
| 與其他 issue 的改動衝突 | `cross_issue_conflict` |
| lead_run 內建停止點：達上限且無法依 #852 續派、head 未變、沒有其他家可用且額度耗盡 | `coordinator_decision` |

上報動作：在 issue 留決策請求留言（結尾有交接區塊）、依原因加標籤（`needs-decision`、`needs-info`、`ready-for-human`、`needs-coordinator`，對應表見 `escalation.md`，程式用同一張表 `report.REASON_LABELS`）；決策請求留言寫好後，`lead_run.py` 在結果 JSON 之後多印一行 `<標籤> #<n> <留言連結>`，lead 以 Claude Code 的 SendMessage 把這一行原樣送給 coordinator session（設定檔 `[coordinator] name`，派工時必填），不加其他內容；done 不送（session message 固定格式（#380，程式強制），見下方「session message」）。套用時 `LeadIO.add_label` 一併移除同一 issue 的其他狀態標籤（含 `needs-triage`），同一 issue 只留一個狀態標籤。使用者決定後由 lead 以同一個指令加 `--decision "<決定>"` 重跑（見下方「上報後接續」），記錄決策、移除 label 與重新派工都由程式完成。

**上報後接續（#296）：** builder 回報 `blocked_real` 等上報後，使用者或 coordinator 的決定經 coordinator 轉述給 lead：
- coordinator 以 `lead_run_command(..., decision=...)` 組好指令轉給 lead（決定原文已加引號），lead 照原樣執行；也就是原本的 `lead_run.py` 指令加上 `--decision "<決定>"`。程式在 issue 留決策留言，標明實際決定者（#377）：預設「coordinator 決定」、標記 `[decision:coordinator-<hash>]`；只有加 `--decided-by owner`（使用者親自決定）才是「owner 決定」、`[decision:owner-<hash>]`。owner 與 coordinator 的決定都會讓同一個 head 重開審查（`round_restart.decision_key`），lead 自己記錄的決定不會；lead 帳號已留過同一個標記就不重貼，空白或含個資的內容會被拒絕（結束碼 1）。
- 決定的判定只認 lead 與 admin 帳號留下、含 `[decision:<id>]` 標記的留言（`decisions.trusted_decisions`）。builder、reviewer、tester 或其他人留下的標記不算，沒有標記的一般留言也不算。
- 重跑時，若最新的決定比最新的上報留言還新（`decisions.resume_due`），`Runner.resume_state` 先移除上報標籤（`needs-decision`、`needs-info`、`ready-for-human`、`needs-coordinator` 與舊標籤），由程式執行。
- 所有決定依時間附在 builder 任務文字中。task hash 因此改變，`herdr_drive` 會重新交派，不再沿用快取的 blocked 結果。沒有新決定的重跑任務文字不變，照舊沿用結果並維持上報（冪等）。
- 決定之後再上報同一個問題時，會留新的上報留言並重新加標籤。上報去重 `LeadIO.has_comment` 只算最新信任決定之後的上報，所有上報路徑都適用。builder 受阻時，問題文字另外帶上決定 id。之後沒有新決定的重跑不會再移除標籤。
- 不要手動刪 `<box>` 的結果檔或狀態檔，也不要手動移除標籤。

**重複上報去重（#218）：** 同一個 issue 重跑 lead 又遇到同一個阻礙時，不重複洗版。上報前先查 issue：

- 交接區塊的 `task_hash` 為 `esc-<上報類別與問題的 hash>`；issue 已有 `status=blocked` 且 `task_hash` 相同的上報留言，就不再貼留言
- issue 已有該原因對應的標籤（舊標籤視為 `needs-decision`）就不再呼叫加標籤
- session message 照常輸出（沿用既有上報留言的連結，`LeadIO.escalation_comment_url`），coordinator 要知道這次仍是 blocked
- 阻礙內容不同（類別或問題不同）仍貼新留言；查詢失敗時退回保守行為（照舊貼留言與加標籤），不中斷上報
- 去重由 `LeadIO.has_comment`、`LeadIO.has_label` 提供；io 沒有這兩個查詢時維持舊行為

## io 介面
`verify、fix、record_decision、merge、cleanup、comment、add_label、issue_url`（#371 起沒有 `notify`：lead 不回傳 coordinator）。io 的真實實作是 `use/lead_io.py` 的 `LeadIO`（#151）：
- 帳號：`gh auth token --user <lead 帳號>` 取得 token，只放進子行程環境的 `GH_TOKEN`；不用 `gh auth switch`，token 不進 argv、不寫檔、不出現在錯誤訊息。登入帳號與設定不符時丟 `AccountError`，拒絕執行。
- 合併：只用 `gh pr merge <PR> --merge`（走 merge queue，沒有時輪到順位才直接合併），輪詢到 `MERGED`；被拒、PR 關閉未合併（被移出 queue）、等待逾時（預設 900 秒，可用 `[merge]` 的 `merge_timeout` 調整）都丟 `MergeError`，由 lead 當作「無法恢復的阻礙」上報。PR 仍在 queue 時繼續等待，不算逾時（#1170）。PR 以內文的 `Closes／Refs #<n>` 找，必須唯一。
- 合併前檢查與確認排入（#579）：比對驗收對象後、等必要 CI 前，以一次 `gh api graphql` 讀 PR 的 `mergeable`、`mergeStateStatus`、`mergeQueueEntry` 與 base 的 `mergeQueue`。`CONFLICTING`、`DIRTY`、`BEHIND` 不下 `gh pr merge`、不等待，丟 `MergeConflictError`（base 有 merge queue 且 `queue_runs_tests = true` 時，`BEHIND` 不算衝突，#1168）；`lead.run_issue` 據此派 builder 修正輪（`git fetch origin` 後以固定入口 `merge_base.py --worktree <worktree>` 合併 `origin/<base>`（#582，等同 `git merge --no-edit origin/<base>` 並以 merge commit 提交；修正輪文字帶入 `Runner.merge_base_command` 的實際指令），跑測試後 push；不 rebase、不 force push。結束碼 3 且狀態為 `red_conflict` 時，builder 保留 merge，將 `files` 填入 `blockers` 並回報 `red_conflict`。lead 派寫測試的 tester 只解開並暫存指定紅燈檔，驗證交接成功才回派 builder 重跑固定入口（#755）。一般衝突由 builder 解開、`git add` 後重跑，提交時核對交接版本。固定入口拒絕時（例如無衝突刪改紅燈檔）才 `git merge --abort` 後回報 `blocked_real`，由 lead 上報）。同步上限只計對同一個目標分支 head 連續同步失敗的次數，目標前進後從零計算，與審查退回次數分開（#1174），達上限依 #852 比對同步前後的 patch-id；head 改變後依 patch-id 與每輪重啟規則重審，builder 沒改 head 時由既有檢查停下。`mergeable` 是 GitHub 延遲計算的值，第一次常讀到 `UNKNOWN`：此時每隔一輪輪詢間隔重讀，最多 3 次；仍為 `UNKNOWN`，或為 `BLOCKED`、`UNSTABLE`、`CLEAN`、讀不到狀態時照舊合併，由合併後的狀態確認接手。`gh pr merge` 之後（含結束碼非 0 但印出「merge strategy … is set by the merge queue」）再讀狀態：已合併或已有 queue 項目就等待；PR 仍 OPEN、base 有 merge queue 而沒有項目時以 GraphQL `enqueuePullRequest`（帶 `expectedHeadOid` 綁定驗收的 head）排入，排入失敗帶 GraphQL 錯誤上報。等待中曾排入而項目消失、或項目為 `UNMERGEABLE`（PR 仍 OPEN）時立即上報「已被移出 merge queue」（衝突時改走上述修正輪），不等到逾時；剛排入時給一次輪詢的寬限。合併方式由 queue 設定決定，預檢 `check_merge_policy` 確認為 MERGE（#75）；合併後確認 `Closes` 的 issue 已關閉沿用 #500。
- 合併綁定驗收對象（#313）：`verify` 在閘門與審查前記下 repo、PR 編號、base、完整 head SHA（base 須為設定的 base、head 分支須為本 issue 的分支），合併時全部比對並帶 `--match-head-commit <sha>`；缺綁定一律拒絕。任一不符（驗收後新 commit、改 base、同分支名的另一個 PR、排隊中被 push）丟 `StaleVerificationError`，lead 回到驗收（計入失敗上限）；合併後的 head 不是驗收版本則上報。milestone → `main` 須人類核准，不由 agent 合併。預檢 `check_merge_policy` 另檢查目標分支 ruleset 要求 merge queue（MERGE）且 pull_request 只允許 merge。
- label：缺少的 label 先建立再重試，已存在不算錯；其他失敗丟 `GhError`。狀態標籤（`needs-triage`、`needs-decision`、`needs-info`、`ready-for-human`、`needs-coordinator`）只留一個：`add_label` 先讀現有標籤，在同一個 edit 移除其他狀態標籤並回傳原因；`needs-triage` 不得套在已有決定狀態的 issue 上、舊標籤不得再套用（`ValueError`）。
- 留言一律用 `--body-file` 暫存檔，用完即刪。決策記錄只接受 lead 能決定的類別（批准、拒絕、退回、合併），其餘拒絕。
- `verify`、`fix`、`cleanup` 由 `lead_run.py` 的 `Runner` 實作並注入（`Runner.bind(io)`）；`lead_io.gh()` 是唯讀查詢的公開入口，PR 快照經它取得。合併或清理失敗（`GhError`）一律上報為 `unrecoverable`，不中斷。
- Test seams：`lead.load_seams(issue, io)` 經 `io.issue_body` 讀 issue 內文並解析「## Test seams」，不再由呼叫端手動帶入。

## 試跑步驟（尚未執行，由統籌者以真實小 issue 進行）
1. 準備：設定檔 `lead` 帳號至少 WRITE；本機與遠端 `gh` 皆已登入該帳號；跑預檢全綠（除已知項目）。
2. 開一個只改文件的小 issue（宣告 `lite` 前先用完整模式），影響範圍一個檔案。
3. coordinator 以 `coordinator.dispatch(<n>, …)` 開 `i<n>` tab 與 `i<n>-claude-lead`，用 `watch` 等待。
4. lead 以 `LeadIO(repo, <lead 帳號>, verifier=…, fixer=…, cleaner=…, coordinator=<coordinator agent 名稱>)` 跑 `lead.run_issue`。
5. 檢查：PR 為 merge commit、issue 有最終交接留言、tab 與 agent 已關閉、coordinator 狀態表為「完成」，且 coordinator 在派工以外沒有讀 issue 內文，也沒有讀 PR diff。
6. 另跑一次故意讓閘門連續失敗，確認上報（`ready-for-human` label 加決策請求留言）。


## 設定檔路徑的傳遞（#174）
- `coordinator.py dispatch` 啟動 lead 時，指令前綴 `HERDR_TRACKS_CONFIG=<設定檔路徑>`（路徑經 shlex.quote，只傳路徑、不傳 token），lead 的 pane 內即可使用。前綴是 POSIX shell 語法；Windows 遠端的 lead 尚不支援（`lead_run.py` 本身不支援 `--machine`）。
- `lead_run.py` 以自己的 `--config` 為準：呼叫 `worktree-add.sh` 時以 `env HERDR_TRACKS_CONFIG=<--config>` 帶入（`WT_DIR_NAME` 已不再支援，目錄固定為 `worktree/<issue>/<slug>`），不讀取環境中的其他值，也就不會被環境變數覆寫成別的檔案。
- 清理時 `cleanup.py` 帶 `--trust-script .herdr-tracks/app/shared/trust.py`（以 trust 模組的實際位置解析，#373），移除該 worktree 的信任記錄；沒給 `--config` 就不帶。
- `[trust] auto_worktrees` 未開啟時，`trust.py --auto-config` 不寫任何信任記錄，只提示「此路徑尚未信任」。
- 信任分權（#180）：lead 只能對自己建立的 worktree 寫入與移除信任記錄（`worktree-add.sh`、`cleanup.py` 以 `--role lead` 呼叫）；`src` 與工作區根由 owner 的 init 信任。`lead_run.py` 啟動前檢查 `src` 已信任，沒信任就回報 `blocked`（`reason=trust_folder`，結束碼 2）並指向補法，lead 不得自行寫入、也不代按信任提示。

## 最終回報狀態檔（#206）
`lead_run.py` 結束（done、blocked、needs-decision）時，stdout 第一行是結果 JSON，回報行在 `report` 欄位；上報且決策請求留言已在 issue 上時，第二行是 session message（`<標籤> #<n> <留言連結>`，#380），done 沒有第二行；不寫回報檔（#371：狀態以 forge 為準，見 `coordinator.md`「狀態來源：forge」；`--report-file` 只剩警告）。`--coordinator` 已不使用，給了只警告。

## 完成即關閉（#188、#233）
- 審查、驗收與寫測試的角色完成並保存結果後即回收位置。每輪取代關閉（#247）仍會檢查殘留位置。等待與退回修正時沿用同一個 builder，PR 合併或關閉後整組收尾，由 coordinator 關閉 lead 與 `i<n>` tab。暫停單一 issue 是例外（#939）。`pause` 遇到工作中的 agent 或 lead 鎖會延後關閉，監看與 `sweep --close` 會重試。位置記入 layout log，保留 worktree、分支、狀態與結果檔。`resume` 在 lead 執行鎖釋放後沿用或重建位置，以原命令接續。位置表無法判讀或啟動失敗時保留暫停，修復後可重試。
- 退回修正沿用同一個 builder：任務文字帶回饋後再次呼叫 `herdr_drive`，它對仍存在的 agent 以 `herdr agent prompt` 送回新任務，agent 已不在才重新啟動；builder 的 agent 由 `herdr_drive` 啟動，`lead_run.py` 不關閉它。reviewer 與 tester **不沿用**：每一輪都是全新 agent（見下一節），第 N 輪審查的任務文字帶輪次與新識別，要求獨立檢查、不參考其他面向的結論。
- 收尾順序：整組關閉 agent 與 pane（先關，避免占用 worktree）→ `cleanup.py` 刪 worktree 與信任記錄 → 清理留言 → 最終交接留言，由 coordinator 依 forge 判定完成後關閉 lead 與 `i<n>` tab（lead 無法關閉自己）→ 驗證 `herdr agent list`、`tab list` 無 `i<n>` 殘留。`cleanup.py` 整組關閉時不關 lead，也不關 lead 所在的 tab，清理留言有說明。
- 只有 blocked、needs-decision、needs-info、ready-for-human 這四種情況 issue team 不關閉、保留 builder 與 tab；PR 關閉（合併或關閉未合併）一律整組關閉。放棄 issue 的做法見下方與 `cleanup.md`。
- **放棄 issue：`lead_run.py ... --abandon "<原因>"`（#243）。** 只允許 PR 已關閉未合併或尚無 PR；PR 開著或已合併時拒絕並說明（結束碼 1，不留言、不關閉任何東西）。通過後先在 issue 留記錄（機器標記 `<!-- herdr-tracks:abandon:<hash> -->`，同一原因不重複），再呼叫與自動路徑共用的 `close_team`（agent 與 pane → 掛鉤 → worktree、信任、位置表 → 清理留言 → 最終交接留言，由 coordinator 依 forge 判定完成後關閉 lead 與 tab）。重跑冪等；任一步失敗停在該步、記錄並加 `ready-for-human`。agent 不得自行 `gh pr close`、`gh issue close` 或 `herdr tab／pane close`（政策 deny，訊息附本指令範例）。
- **整組關閉的掛鉤點：** `lead.register_cleanup_hook(<名稱>, fn)`；docker 資源清理（#248）之後掛在「關閉 agent 之後、清理 worktree 之前」，本 issue 不實作。
- 詳見 `cleanup.md` 的「完成即關閉、整組一次關閉」。

## 上報與例外不中斷（#186）

- 上報缺欄位不丟例外：`report.fill_escalation_defaults` 補上缺漏的問題、選項（`needs_decision` 至少兩個）與 lead 的建議；已完整的欄位原樣保留。`seam_change` 缺選項時用 Test seams 專用的兩個選項。
- 上報內容先遮蔽再檢查（#448）：`herdr_drive.redact` 把 token 改為 `<REDACTED>`、Linux／Windows 家目錄改為 `~`，套用在上報的所有欄位、`stderr_tail` 與 `DriveFailed` 訊息；遮蔽後通過就照常上報原因。
- 遮蔽後仍未通過格式或隱私檢查時，改貼泛用訊息（不貼原文）；原文（只遮 token）與檢查結果寫到 lead 的標準錯誤，並追加一行到 `<box>/escalation-<n>.jsonl`（本機、不上 forge）。
- 留言、加 label 兩步互不影響：任一步失敗只記入回傳的 `incomplete`，其餘照做。失敗原因（已遮蔽 token）寫到標準錯誤。沒有通知步驟：lead 不回傳 coordinator（#371，程式強制，見 `coordinator.md`「狀態來源：forge」），不寫 `<box>/notify.jsonl`、不 `herdr agent prompt` 給 coordinator（政策擋）。上報只多一行 session message 給 lead 原樣轉送（#380），完成不送。
- `lead_run.py` 以 `lead.run_issue_safe` 執行：任何未預期的例外都記為 `blocked`（`reason: unexpected_exception`、結束碼 2），盡力留下上報留言與 `needs-coordinator`（工具缺陷由 coordinator 從 forge 讀到後分流，#367、#371）；例外細節只寫標準錯誤，不貼到 GitHub。「等待中」（結束碼 4）的信號會原樣放行，不算例外。不會再出現沒有任何記錄的靜默 exit 1。


## 核准提示（#205）

- `lead_run.py` 在程序內呼叫 `approvals.handle`，重新比對畫面後依政策回應。拒絕時送出 `esc`，等待下層改用其他做法。重大指令不送鍵，先留言記錄角色、遮蔽後的指令與原因，再加 `ready-for-human` 標籤。
- 核准或拒絕後再看到相同提示，程式等待畫面更新，不重送按鍵。準備核准時提示已更換，程式不送鍵，重讀新提示並依政策重新判斷。這些情況若持續 90 秒，啟動一次 lead，仍未解決就上報。模型禁止代按或代為核准。
- `UNRECOGNISED_GRACE_S` 只累計程式主動等待的秒數。畫面變化不重設計時，agent 工作時間不計入。無法辨識的畫面等滿 90 秒就直接上報。其他未列出的停止點交由 lead 判斷一次，仍未解決就上報。
- **不得手動對 pane 送按鍵**（政策 deny）、不得迴圈無條件批准、不得替 agent 選「永遠允許」。政策未涵蓋的指令由 `approvals.py` 依 `shared/uncovered.py` 分類（#305）：自動放行（結束碼 0）、違反 contract 或非重大拒絕（結束碼 2，含解析不出的指令）、重大清單上報（結束碼 3）。政策要求上報的指令、信任或登入提示立即交給人（`ready-for-human`），不等待也不啟動 lead。
- 政策判定的上報不是「請人手動核准這一次」（#295）：上報內容引用理由，並指出政策檔（預設 `.herdr-tracks/app/policy.default.toml`，或設定檔 `[policy] file`）要補或改哪一條規則。流程必經的動作已有固定入口：builder 推送用 `push_branch.py --config <設定檔> --worktree <worktree>`、開 PR 用 `open_pr.py --config <設定檔> --worktree <worktree> --title-file <標題檔> --body-file <描述檔>`（#563）、reviewer 與驗收 tester 重跑紅綠用 `accept.py --replay --worktree <worktree> --branch <分支> --base origin/<基底> --box <box> [--head <SHA>]`（#572）、commit 用 `commit_tdd.py --worktree <worktree> --message-file <ws>/.box/<檔名>`（任務文字已帶入實際路徑，#303），開發時只跑相關測試，收尾由程式使用最終驗證者帳號執行 `full_suite.py --pr <編號> --head <SHA> --worktree <工作樹> --config <設定檔>` 或由 CI 寫入 `full-suite` 提交狀態；隱藏警告的測試變體、builder 的 `accept.py --pr`、reviewer 與 tester 自拼快照重跑紅綠（`mktemp`、`git worktree add`、`git archive`）、builder 直接 `git commit`、`sed -i`／`perl -i` 改檔、輸出導向 `<ws>/.box` 以外（例如 `/tmp`）都是明確拒絕（送 `esc`，理由指向替代做法），不會上報。
- 指令中的長字詞（#547）：任務共同規則與交派訊息提醒 agent 避免超過換行寬度的單一字詞（gh api 改用 `-f`／`-F` 或環境變數）；仍被硬切時 approvals 先暫時加寬 pane 重讀（見 `boundaries.md`「核准提示與按鍵」），讀不出完整指令才上報。
- codex 檔案編輯提示（#346）：寫入路徑全部位於本 issue 的 worktree 或 <box> 才放行（選 1，不選 don't ask again）；任一路徑在外、`..` 跳出、符號連結指向外部或無法解析一律拒絕（送 `esc`）。提示辨識與 `lead_run.py` 的 blocked 歸類共用 `use/approval_prompt.py`，lead 拿到 `approve_cmd` 的畫面 approvals 一定認得。Destination 路徑折行時，不以 `/` 開頭的續行接回前一段；以 `/` 開頭的續行只在接回後完全等於問句上方「• Added／Edited／Deleted <路徑> (+N -M)」標頭列出的路徑時才接回（#523），沒有佐證就當成另一個路徑（寧可誤拒，不把工作區外的第二個路徑接成工作區內路徑）。
- 多檔編輯提示（#553）：codex 一次寫多個檔案時，編輯提示的每個 `Destination:` 行各算一個寫入路徑（路徑在同行、下一行或折行皆同），各自判定；agent 一次寫自己本輪的留言檔與結果檔會放行，夾帶其他檔案仍以 role 拒絕。
- 新任務取代舊提示（#535）：帶新的 `--decision` 等使任務內容改變後重跑時，若同一位 agent 還停在上一個任務的指令或檔案編輯核准提示（含收合提示），`herdr_drive` 先送 `esc` 拒絕（只送 esc，絕不批准），等 agent 離開 blocked 後把新任務交派給同一位 agent，並以規則 `superseded` 記入稽核檔（角色與 `approve_cmd` 相同，由 lead_run 以 `--audit-role` 傳入）；任務沒變、第一次交派或非核准畫面（信任、登入等）不送鍵，照原流程回 blocked。`herdr agent prompt` 被 herdr 以 `agent_blocked` 拒絕時回 blocked、不把新任務記成已送出，下次重跑會再交派。
- 交派前先記 hash（#550、#807）：`herdr_drive` 在交派前把新任務的 hash 寫入 `<box>/<agent>.state.json`。遇到 `agent_blocked`、輸入框清不掉或送出前已有核准提示時，還原舊狀態。若回報 `agent_prompt_stalled`，只有在狀態為 `idle` 或 `done`、輸入框仍完整顯示本次派工且沒有核准提示時，才補送 Enter。每次補送後等待 5 秒（每 0.5 秒查詢一次），草稿仍在就再補送，上限由環境變數 `HERDR_PROMPT_RETRIES` 設定，預設 3 次。claude 與 agy 的草稿開頭被截掉時，改為清空後重送完整任務，與補按 Enter 共用同一個上限。遇到 `working` 或 `blocked` 就停止輪詢，`working` 視為已開始並照常等待結果。輸入框沒有本次草稿時只等待、不補送，agy 的狀態為 `default_known_agent_idle_fallback` 時直接改等結果檔（#906）。用完次數才回報失敗，訊息寫明首次交派或補寫結果、agent 名稱、補送次數與等待秒數。此時若草稿仍在，就還原舊狀態，讓重跑能重新交派。以 `prompt_agent` 送訊息給 lead 時沒有帶 `--wait`，herdr 不回報 `agent_prompt_stalled`，因此送出後會重讀輸入框。收到該代碼或本次文字仍在輸入框時，固定只補送一次，仍未開始就回報未送出。遇到核准提示不送按鍵，回報 blocked，若確認本次草稿尚未送出也還原舊狀態。無法確認未送出或在 `--wait` 期間被中止時保留本輪 hash，讓 approvals 放行 agent 寫自己的結果檔與留言檔（#411、#530）。
- codex 回合啟動失敗（#604）：交派後畫面出現 codex 的「■ Failed to start turn: …」時，`herdr_drive` 以 reason `codex_turn_start_failed` 回報，錯誤訊息帶 codex 的原因，不再回報「交派後 agent 沒有開始動作」。idle 時也不重送，避免最後誤報「結果檔仍不合格」。codex 以啟動當下的權限設定比對，重送不會成功，要重新啟動該 agent。重跑角色的成因與預防見 `boundaries.md`「重跑紅綠的角色只授權 `<box>/replay`」。
- 每次判定都追加到本機 `<box>/approvals-<issue>.jsonl`（含分類與規則 id）。最終交接留言的「## 核准紀錄」只列批准、拒絕、上報的總數與各角色次數，以及自動判定各分類與規則的次數。逐筆依據和指令摘要留在本機（#305、#1005）。讀取紀錄失敗不影響完成。`approve_cmd` 帶 `--repo <repo>`，讓 `external_repo` 判得出其他 repo。
- 預先授權：builder 啟動帶 `--add-dir <ws>/src/.git` 與 `--add-dir <ws>/.box`（commit 訊息檔與記錄，#303），commit 不必逐次核准；本機 claude 已帶 `--add-dir <ws>`，位於其下的目錄由 herdr_drive 略去（#660）；細節與限制見 `boundaries.md`「核准提示與按鍵」。reviewer 與驗收 tester 只帶 `--add-dir <box>/replay`，供 `accept.py --replay` 建快照（#600）。

## 上報清單（#986）

lead 的職責與界線以 `rules.md`「角色分工（預設）」的角色表為準。只有以下四種情況需要回報，前三種先在 issue 留言並加上對應標籤，再傳送留言連結給 coordinator。

1. 需要使用者決定或核准，例如對外發布或不可還原的動作。列出待決事項與影響。
2. 開工後發現 issue 包含多件事，停止實作並以固定類型 `split_issue` 上報（#982）。沿用 `kind=coordinator_decision` 與 `needs-coordinator` 標籤，問題欄以 `[split_issue]` 開頭，列出各自的根因、修法、範圍與驗收條件。lead 沒有開 issue 的權限，由 coordinator 拆分後重新派工。
3. lead 自己處理後仍無法解決。附上試過的方法、結果與剩餘阻礙。
4. 已完成或確定不做。在 forge 留最終交接，寫明結果或不做的理由，不另傳訊。

其餘由 lead 自行決定，在 issue 留言說明理由。內文行號或做法過時就核對現況，某一項實測沒有缺失就記錄證據，角色啟動失敗先依流程排除。這些情況本身都不上報。進度與「已收到」不傳給 coordinator。

## session message（#380）
- 收到 session message 先執行 `session_message.py verify`，以 `--config` 指定工作區設定、`--to` 指定自己的 session 名稱、`--message` 傳入完整原文。驗證失敗只在本機記錄，忽略訊息，不回覆也不採取行動。驗證通過後，以 GitHub issue／PR 查閱細節。
使用者只與 coordinator 和各 issue 的 lead 互動；lead 之間與 lead → coordinator 一律以 Claude Code 的 session message 傳送（SendMessage，收件者是 `claude -n` 設定的 session 名稱；接收端標示為 agent 訊息，與使用者輸入分得開）。lead 與 coordinator 暫定限 claude。
- **session message 固定格式（#380，程式強制）：** 一行 `<類型> #<issue> <留言連結>`，類型為 `needs-coordinator`、`needs-decision`、`needs-info`、`ready-for-human`（上報，只送 coordinator）或 `cross-issue`（跨 issue，只送其他 issue 的 lead `i<m>-claude-lead`）。內容一律先記錄在 issue，訊息只帶連結；done 不送。組裝與檢查只有一處：`report.format_session_message`（缺連結、不是該 issue 的留言連結、done 都拒絕）。
- **lead_run 的上報：** `lead._escalate` 先寫決策請求留言，以留言連結組出這一行；`lead_run.py` 印在結果 JSON 之後。沒有留言連結（留言失敗）就不印，coordinator 仍可從 forge 的標籤得知。
- **其他訊息：** `python3 -I <ws>/.herdr-tracks/app/use/session_message.py --config <設定檔> --issue <自己的 issue> --type <類型> --to <收件者> --text "<內容>"`：以 lead 帳號在 issue 留言記錄內容（上報類型同時套用該狀態標籤），stdout 第一行是 JSON（`to`、`message`），第二行是要送的訊息；內容已在 issue 上時改用 `--comment-url <留言連結>`。收件者只能是 coordinator 或其他 issue 的 lead；不合格就結束碼 1，不留言。
- **送出：** lead_run 與 session_message.py 都不能呼叫 SendMessage；lead 以 SendMessage 把那一行原樣送給收件者，不加任何其他內容。不得以 herdr（`agent prompt`、`pane send-text` 等）傳訊給 coordinator 或其他 lead（政策擋）。
- **下層不傳訊：** builder、tester、reviewer、researcher 只透過自己的 lead 溝通（交接留言與結果檔）：`herdr_drive.py` 啟動的 claude 帶 `--disallowedTools SendMessage`，政策擋下層角色執行 `session_message.py` 與對他人 agent 的 herdr 傳訊，任務文字寫明。下層停在 approvals 認不得的畫面時：herdr_drive 認得的需要人畫面（信任、登入、工作目錄外讀取）立即、其他畫面同一畫面（只差行尾空白視為相同）跨輪詢持續 `UNRECOGNISED_GRACE_S` 秒後，lead_run 以 `coordinator_decision`（`needs-coordinator`）上報（`WorkerNeedsHuman`；記錄在狀態檔 `blocked_screens`），之前回結束碼 4；不請使用者操作下層 pane。

