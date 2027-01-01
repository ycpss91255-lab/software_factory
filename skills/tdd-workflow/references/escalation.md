# lead 與 coordinator 的回報與上報（#145）

## 停止點清單（#1082）

依程式出現順序列出同名呼叫。自動模式下，none 與只新增介面的 seam 由 lead 處理。同一代碼與分類再次停止、分類缺漏或未知、目標或驗收標準變動、移除或縮小介面，交 coordinator。上報只列結論、選項與建議。花費、對外發布、刪除他人資料或產品方向由 coordinator 請使用者決定。

| 呼叫位置 | 處理者 | 理由 |
|---|---|---|
| `self._local_stop:pane_capacity` | lead | 回收閒置且有完成結果的位置並重試一次後仍不足，需安排位置 |
| `self._local_stop:red_handoff` | lead | 紅燈衝突交接失敗，需確認暫存內容後重試 |
| `self._local_stop:premise` | lead | 測試前提檢查失敗，修復後必須再驗證斷言與重播 |
| `self._local_stop:tests_wrong` | lead | builder 要求新增測試介面，保留原介面與驗收標準 |
| `self._local_stop:review` | lead | 審查要求新增測試介面，需確認未縮小範圍 |
| `self._local_stop:seam_change` | lead | 缺少 Test seams 段落，需補上介面後重新檢查 |
| `self._local_stop:handoff` | lead | 同一版本補件後交接仍不合格，需確認補件再驗收 |
| `_local_stop:self._judgment` | lead | 單題判斷先看分類與原驗收條件 |
| `_step:self._judgment` | lead | 停滯依固定代碼與分類分流 |
| `_quota_wait:Waiting` | coordinator | 沒有合格人選或固定廠牌額度用完，lead 依角色記錄等待，恢復後重試 |
| `_select:Waiting` | coordinator | 自動選派遇到資料或讀寫錯誤，需確認額度與使用者設定 |
| `_drive_step:Waiting` | coordinator | 連續核准達上限 |
| `_drive_step:Waiting` | coordinator | 等待手動核准 |
| `_drive_step:self._judgment` | lead | 可辨識的工作中斷可重試 |
| `_drive_step:Waiting` | coordinator | 重試仍卡住或無法辨識 |
| `_drive_step:Waiting` | coordinator | 需核准畫面操作 |
| `_drive_step:Waiting` | coordinator | 畫面持續無法辨識 |
| `_writer_backup:self._hold` | coordinator | 人工復原須避免覆蓋 |
| `_writer_backup:self._hold` | coordinator | 備份失敗有資料風險 |
| `_merge_blocks_writer:self._hold` | coordinator | 合併狀態不明 |
| `_merge_blocks_writer:self._hold` | coordinator | 未完成合併需保留現場 |
| `_writers:self._hold` | coordinator | 寫測試者無法完成或缺分類 |
| `_resolve_red:self._hold` | coordinator | 合併雙親不明 |
| `_resolve_red:self._hold` | lead | 紅燈衝突先由 lead 協調，重大或重複才上報 |
| `_resolve_red:self._hold` | coordinator | 無法確認衝突檔案 |
| `_resolve_red:self._hold` | coordinator | 重派後仍有衝突 |
| `_resolve_red:self._hold` | lead | 紅燈交接可重試，再失敗上報 |
| `_finish_merge_confirmation:self._hold` | coordinator | 合併確認受阻 |
| `_finish_merge_confirmation:self._hold` | coordinator | 紅燈清單與提交矛盾 |
| `_builder:self._hold_tests_wrong` | lead | 前提修復後重驗斷言，仍失敗上報 |
| `_builder:self._hold` | coordinator | 過期合併無法安全復原 |
| `_builder:self._hold` | coordinator | 實作受阻或缺分類 |
| `_hold_tests_wrong:self._hold` | coordinator | 前提檢查無法放行 |
| `_tests_wrong:self._hold_tests_wrong` | lead | 新增介面由 lead 判斷，重大或重複才上報 |
| `_hold:self._stop` | coordinator | 保留阻擋原因 |
| `_held:self._stop` | coordinator | 回傳既有阻擋 |
| `resume_cap:self._hold` | coordinator | 退回已達上限 |
| `resume_cap:self._hold` | coordinator | 缺有效續派決定 |
| `resume_cap:self._hold` | coordinator | 無法核對修正基準 |
| `_complete_sections:self._stop` | coordinator | 需求段落不完整 |
| `_complete_sections:self._stop` | coordinator | 補件角色無法完成 |
| `_complete_sections:self._stop` | coordinator | 補件涉及隱私 |
| `_complete_sections:self._stop` | coordinator | 補件文字違規 |
| `_complete_sections:self._stop` | coordinator | 補件仍不完整 |
| `_complete_sections:self._stop` | coordinator | 補件發布失敗 |
| `_complete_sections:self._stop` | coordinator | 補件留言不合規 |
| `verify:self._stop` | coordinator | 取得資料失敗 |
| `_fetch:FetchFailed` | coordinator | 認證或遠端讀取失敗 |
| `_verify:self._stop` | coordinator | 同步對象衝突 |
| `_verify:self._stop` | coordinator | 缺 PR 編號 |
| `_verify:self._stop` | coordinator | 驗收對象讀取失敗 |
| `_verify:self._stop` | coordinator | 修正後版本未變 |
| `_verify:self._stop` | coordinator | 同步後版本未變 |
| `_verify:self._stop` | coordinator | 合併確認對象不明 |
| `_verify:self._stop` | coordinator | 分支不符 |
| `_verify:self._stop` | coordinator | 同步無法安全對齊 |
| `_verify:self._stop` | coordinator | 驗收無法安全對齊 |
| `_verify:self._stop` | coordinator | 快照不可讀 |
| `_verify:self._stop` | coordinator | 合併確認未推送 |
| `_verify:self._stop` | coordinator | 重推仍缺確認 |
| `_verify:self._stop` | coordinator | 放寬白名單或無法判斷，須請使用者核准（#839） |
| `_verify:self._stop` | lead | 交接補件不合格先重驗，重複才上報 |
| `_verify:self._stop` | coordinator | 無法辨識補件角色 |
| `_verify:self._stop` | coordinator | 審查角色獨立性不足 |
| `_verify:self._stop` | lead | 畫面不足先回收有結果的閒置位置並重試一次，仍不足交 lead |
| `_verify:self._stop` | coordinator | 無法重啟角色 |
| `_verify:self._stop` | coordinator | 重啟檢查失敗 |
| `_poll_steps:Waiting` | coordinator | 政策要求上報 |
| `_collect_round:Waiting` | coordinator | 多角色仍受阻 |
| `_read_packet:Waiting` | coordinator | 審查資料不可讀 |
| `_read_packet:Waiting` | coordinator | 審查資料缺漏 |
| `_pick_round:self._stop` | coordinator | 修正後仍為同一版本 |
| `_repeat_final:self._stop` | coordinator | 最後把關角色衝突 |
| `_verdict_result:self._stop` | coordinator | 同一問題第二次退回 |
| `sync_base:self._hold` | coordinator | 同步驅動失敗 |
| `fix:self._hold` | coordinator | 補件期間 head 連續變動，留言沒有送出 |
| `fix:self._hold` | coordinator | 補件驅動失敗 |
| `fix:self._hold` | coordinator | 修正驅動失敗 |
| `run_locked:lead._escalate` | coordinator | 遠端持續失敗 |
| `run_locked:lead._escalate` | coordinator | 重大政策事件 |
| `run_locked:lead._escalate` | coordinator | 重大事件交付失敗 |
| `run_locked:lead._escalate` | coordinator | 名稱衝突 |
| `run_locked:lead._escalate` | coordinator | 其餘等待未解除 |
| `lead.py:judge:escalate` | coordinator | 已確認阻擋 |
| `lead.py:judge:escalate` | coordinator | 跨題衝突需排順序 |
| `lead.py:judge:escalate` | coordinator | 超出單題權限 |
| `lead.py:judge:escalate` | coordinator | 連續失敗達上限 |
| `lead.py:_run_issue:_escalate` | coordinator | 無法續跑 PR |
| `lead.py:_run_issue:_escalate` | coordinator | 重跑已合併 PR，收尾前確認 issue 關閉失敗 |
| `lead.py:_run_issue:_escalate` | coordinator | 同步次數已用完 |
| `lead.py:_run_issue:_escalate` | coordinator | 驗收發生例外 |
| `lead.py:_run_issue:escalate` | coordinator | 合併閘門拒絕 |
| `lead.py:_run_issue:escalate` | coordinator | 驗收後版本反覆變動 |
| `lead.py:_run_issue:_escalate` | coordinator | 合併衝突反覆發生 |
| `lead.py:_run_issue:escalate` | coordinator | 必要 CI 逾時 |
| `lead.py:_run_issue:escalate` | coordinator | 合併失敗 |
| `lead.py:_run_issue:_escalate` | coordinator | 送出已判定的重大或重複事件 |
| `lead.py:close_team:_escalate` | coordinator | 收尾前決策稽核發現缺漏、越權或格式錯誤，須先補正決策紀錄 |
| `lead.py:close_team:_escalate` | coordinator | 清理未完成 |
| `lead.py:close_team:_escalate` | coordinator | 清理例外 |
| `lead.py:_guarded:_escalate` | coordinator | 未預期失敗 |

## coordinator_decision 停止點（#852）

達上限後的續派與上報條件、各退回來源的次數上限與 `needs_decision` 分類，一律依 [達上限後的續派與上報表](lead.md#達上限後的續派與上報852) 判定，不比對失敗訊息、測試名稱或原因文字。先在 issue 留言，再加標籤，讀回確認後才能傳訊；恢復後移除上報標籤。

| 停止點 | 處理與原因 |
|---|---|
| 審查或閘門達上限 | 依 [達上限後的續派與上報表](lead.md#達上限後的續派與上報852) 判定；單一交接格式失敗由原角色補交，多閘門失敗不可當成格式補件 |
| 合併前或驗收時同步達上限 | 只計對同一個目標分支 head 連續同步失敗的次數，目標前進後從零計算（#1174）。新 head 的 patch-id 不變依 [達上限後的續派與上報表](lead.md#達上限後的續派與上報852) 續派最多 1 次，夾帶修改或無法證明相同則上報 |
| 紅燈衝突交接期間目標更新 | 還原舊合併，由 builder 重跑固定入口，再衝突交原 tester |
| tests_wrong、審查要求調整前提 | 依 [達上限後的續派與上報表](lead.md#達上限後的續派與上報852) 檢查 `needs_decision` 與次數；前提驗證以寫測試前 HEAD 為基準，斷言或重播驗證失敗停止上報 |
| cap 類型不明、缺新決定、缺 head、修後 head 未變、無法辨認 PR | 無法確認授權或修正對象，上報 |
| 補件缺資料、隱私或措辭仍違規、補件寫入或檢查失敗、角色不明、同一交接仍失敗 | 補交未解決或找不到原作者，上報 |
| 驅動審查者、補件者或 builder | pane 忙碌或任務未送達以原參數最多再試兩次，仍失敗或換輪重啟失敗交由 lead 重跑或換家，無法處理才附次數與原因上報（#977） |
| 最後把關廠商不符、合併閘門拒絕 | 無法保證獨立審查或必要驗收，上報 |
| 驗收後 PR 持續變動、必要 CI 逾時 | 已重驗或等待仍無有效結果，上報 |
| 未預期例外、啟動檢查拒絕 | 無法確認流程狀態，上報 |
| 已合併 PR 清理讀到 UNKNOWN | 等待後只重跑清理，最多再試兩次，仍失敗上報，不重複合併 |

兩層架構（#141）：coordinator 對使用者，issue lead 負責單一 issue。內容全在 issue／PR 留言，不重貼（#123）。實作在 `use/report.py`。
**lead 不回傳 coordinator（#371）：** 完成只寫到 forge（最終交接留言），不通知 coordinator；上報寫到 forge（決策請求留言、狀態標籤）後，只以 session message 送一行固定格式提醒（#380，見 `lead.md`「session message」）；不以 herdr 傳訊給 coordinator。coordinator 以 `status --refresh` 從 forge 讀取狀態（`coordinator.md`「狀態來源：forge」）。

## 白名單與上報（#685）

`tests_wrong` 的續派與上報依 [達上限後的續派與上報表](lead.md#達上限後的續派與上報852) 判定，任何續派前先檢查 `needs_decision`，經白名單驗證加強測試後直接續派也計次。狀態檔保留次數，重跑不重置，新的 coordinator 決定生效後歸零。

工作區政策明列 `strengthen_tests` 時，只有本 PR 範圍內的測試加強可例外。檢查測試數、斷言、skip、失敗名稱與紅綠重播，通過後續派一次。另一類 `stash_builder` 檢查同一 issue 工作樹、逐位元組還原及未推送，不作為測試退回的例外。

兩類都須可還原、在範圍內、不碰閘門且無推送與留言以外的對外寫入。issue 留言列出類別與逐項指令、結果，末行為 `[decision:lead-<雜湊>]`，由 final review 核對。政策缺漏、腳本失敗、證據不全、留言失敗或再次退回都上報。詳見 [lead 的操作規則](lead.md)。

對 `strengthen_tests`，程式核對修改種類、敘述保留情形與修改前後的逐項實跑結果。既有測試方法內可任意插入敘述，只有賦值、import 與 pass 可以改動或刪除。其餘敘述若內容、順序或所在區塊改變就上報。兩版 unittest 的探索與成功識別碼無法對應時也上報。

最後把關時 reviewer 須對照 lead 的決定紀錄查看測試差異，核對賦值語意（包含別名改指向、右側呼叫被替換）、既有 import 的來源，以及測試是否改寫 unittest 或偽造結果。這些語意與結果可信度問題由 reviewer 判讀，不以程式能否偵測作為退回理由，也不另開 issue。

### 修改白名單本身（#839）

PR 放寬 `[lead_whitelist.*]` 時，由 `gates/pr_gates.py` 的 `whitelist_approval` 停止合併，以 `unrecoverable` 上報並標 `ready-for-human`。上報逐項列出改了哪個類別、會放寬什麼。

| 情境 | 是否需要使用者核准 |
|---|---|
| 新增類別、移除任一檢查項、更換檢查腳本 | 要 |
| 刪除或修改白名單的既有測試，含前提調整 | 要 |
| 讀不到、解析失敗或無法判斷，含改名與搬到其他檔案 | 要 |
| 刪除類別、增加檢查項、只改註解、排版或順序 | 不用 |
| 修正檢查腳本，且白名單的既有測試沒有刪改 | 不用 |

刪除類別的同一個 PR 若在其他非測試檔新增同一個類別名稱，視為搬移，須核准。`.md` 說明文件除外。測試檔名沒有提到白名單時，從提到白名單的匯入與程式沿名稱引用，找出相關測試再判斷。這些測試所在類別的宣告、`setUp` 等掛鉤、`setUpModule` 與引用到的輔助函式，有修改或新增覆寫也須核准。測試檔有差異但無法還原修改前的內容時，不論檔名都須核准。

不需要核准的修改照一般流程，不通知使用者。核准的寫法與續跑步驟見 [lead 的操作規則](lead.md)。

## 完成回報
lead 完成、受阻或需要決定時，在自己的輸出（stdout 結果 JSON 的 `report` 欄位）留一行；這一行不送給 coordinator（上報另有 session message，見下方「上報三步」）：

```
<status> #<issue> <最終交接留言連結>
```

`status` 為 `done`、`blocked`、`needs-decision`。範例：`done #7 https://example.invalid/org/repo/issues/7#issuecomment-1`

## 上報（只有四種情況）
| kind | 何時 |
|---|---|
| `needs_decision` | 需要使用者決定 |
| `unrecoverable` | 真正需要人處理的阻礙 |
| `cross_issue_conflict` | 跨 issue 衝突（須填 `other_issue`） |
| `coordinator_decision` | lead_run 的內建停止點，由 coordinator 依 contract 決定（#367） |

其餘情況 lead 自己處理，不上報。

**非重大的事不上報（#305）。** 原則：agent 依 repo 的 contract（目標 repo 的 `AGENTS.md` 與 skill 政策檔）自行判斷並處理，不問使用者。
- 核准提示中政策未涵蓋的指令不再一律上報：由程式（`shared/uncovered.py`）分類——只影響本 issue worktree 或 `<box>`、可還原、無對外寫入 → 自動放行並追加紀錄；違反 contract 或非重大（無法判定、對外連線、本 repo 未放行的 gh、工作區外讀取、推送的其他寫法）→ 拒絕（送 `esc`），理由指向允許的做法，agent 自行改做法；只有固定的重大清單才上報：推送到預設分支、刪除遠端資源、改 repo 設定、對其他 repo 留言、花費或憑證、系統權限、寫入工作區外。清單與條件見 `boundaries.md`「未涵蓋指令的程式分類」，判定不靠 agent 自由心證。
- 重大清單的上報走 `unrecoverable`（需要人處理）或 `needs_decision`（需要選擇）；上報內容引用規則 id 與理由（#295）。帶重大清單規則 id（`rule`）的上報不得標 `needs-coordinator`：`report.label_for` 拒絕，lead 改標 `ready-for-human`（#367，程式強制）。
- 每次自動判定都追加在 `<box>/approvals-<issue>.jsonl`，最終交接留言的「## 核准紀錄」附「自動判定」摘要（自動放行、拒絕、上報的次數與各規則）。
- 合併不是上報事項：閘門與審查通過後，lead 經 `lead_run.py` 直接以 merge commit 合併（`lead.run_issue` → `LeadIO.merge`，`gh pr merge --merge`），不等使用者；只有 milestone → main 由人核准（#46）。builder、tester、reviewer 仍不得 `gh pr merge`（政策 deny）。

## 原因與標籤（#237）
標籤依**原因**套用，對應表的單一來源是 `report.REASON_LABELS`，下表須與它一致（`test_label_vocab_docs` 強制）：

| 原因 | 標籤 | 意義與例子 |
|---|---|---|
| `needs_decision` | `needs-decision` | 需要決定：選項、取捨、範圍、跳過、不可逆操作 |
| `cross_issue_conflict` | `needs-decision` | 需要決定：與其他 issue 的順序或範圍 |
| `seam_change` | `needs-info` | 規格或資訊不足，例如 Test seams 缺漏（`needs_decision` 且 `decision_kind=seam_change`） |
| `unrecoverable` | `ready-for-human` | 需要人處理：重大清單（`uncovered.MAJOR`）、登入、外部權限、人工測試、合併失敗、builder 回報的阻礙 |
| `coordinator_decision` | `needs-coordinator` | 需要 coordinator 依 contract 決定：達上限且無法依 #852 續派、builder 回報完成但 head 未變、無其他家可用且額度耗盡、lead 未預期的例外 |

規則：
- **`ready-for-human` 只留給真正需要人的事（#367）。** lead_run 的內建停止點（達上限且無法依 #852 續派、head 未變、無其他家可用且額度耗盡等工具或流程缺陷）一律以 `coordinator_decision` 上報、標 `needs-coordinator`，轉述寫「需要 coordinator 依 contract 決定」，不寫「需要人處理」。lead_run 每個停止點都要指定原因（`Runner._stop`／`_hold`，`report.STOP_REASONS`），由 `test_needs_coordinator` 掃描強制。coordinator 收到後依目標 repo 的 `AGENTS.md` 決定，以 `--decision` 轉給 lead（見 `coordinator.md`）；只有 contract 決定不了的才轉給使用者。
- **同一 issue 只留一個狀態標籤。** 狀態標籤為 `needs-triage`、`needs-decision`、`needs-info`、`ready-for-human`、`needs-coordinator`。套用上報標籤時，`LeadIO.add_label` 在同一個 `gh issue edit` 一併移除其他狀態標籤（含 `needs-triage`）並回傳原因；`needs-triage` 不得套在已有決定狀態的 issue 上。這是程式強制，不靠文字約定（測試：`test_lead_io` 的 `StatusLabelTest`）。
- 已移除 `needs-owner`（常數 `report.LEGACY_LABELS`）：程式與文件不再使用，也不得再套用。舊 issue 上殘留的 `needs-owner` 讀取時視為 `needs-decision`（去重、coordinator 轉述都如此），套用新的狀態標籤時會一併移除。全 repo 不得出現這個舊標籤，只有本檔的這段說明與 `report.py` 的相容常數例外，由 `test_label_vocab_docs` 強制。repo 上舊標籤定義本身的移除是獨立步驟，由使用者決定時機。

上報三步：
1. 留一則決策請求留言：問題、選項、各選項影響、lead 的建議（`needs_decision` 必填選項與建議）。格式依 #16 與 #122。
2. 依上表為 issue 補上缺少的標籤。即使留言失敗，lead 也會將留言步驟記入 `incomplete` 後繼續加標籤。
3. `lead_run.py` 在結果 JSON 之後多印一行 `<標籤> #7 <決策請求留言連結>`（例如 `needs-info #7 https://…/issues/7#issuecomment-…`），lead 以 SendMessage 原樣送給 coordinator session，不加其他內容（session message 固定格式（#380，程式強制））；留言失敗沒有連結就不印。done 不送。狀態仍以 forge 的標籤為準（#371），session message 只是提醒。

## 補建標籤
software_factory 缺少的 `needs-decision`、`needs-info`、`ready-for-human`、`needs-triage`、`wontfix`，用 `use/label_sync.py` 補建，描述與顏色取自 base，不自行改寫：

```
python3 -I .herdr-tracks/app/use/label_sync.py --source <org>/base --target <org>/software_factory --user <admin 帳號>            # dry-run，只列出
python3 -I .herdr-tracks/app/use/label_sync.py --source <org>/base --target <org>/software_factory --user <admin 帳號> --apply    # 真的建立
```

只新增：只執行 `gh label list` 與 `gh label create`，永不使用 `--force`，目標已有的同名標籤一律不碰。

`needs-coordinator` 不在 base，不列入 `label_sync.py` 的預設清單（列入會因 base 缺少而失敗）：lead 第一次套用時由 `LeadIO.add_label` 依既有做法先建立再重試（預設顏色、沒有描述）。要描述與顏色就由 owner 事先在 repo 建立。

## 回覆
使用者決定由 coordinator 轉述（`decided_by` 必須是 `owner`）。lead 以原本的 `lead_run.py` 指令加 `--decision "<決定>"` 重跑（#296）。程式在 issue 記錄決策留言（#124，標記 `[decision:owner-<hash>]`），移除上報標籤（`LeadIO.remove_label`），並把決定納入 builder 任務而重新派工。只有 lead 與 admin 帳號留下的標記算數。沒有新決定的重跑維持上報。細節見 `lead.md` 的「上報後接續」。

## 檢查
所有往來內容通過個資掃描（#95）與 AI 標記掃描（#24）；缺欄位、狀態或 kind 不合法時驗證失敗。`report.py` 只產生文字與計畫，不連 GitHub；label 與留言由呼叫者執行，且每個 `gh` 呼叫帶明確帳號（lead 專屬帳號，見 #142）。
