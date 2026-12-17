# issue team 版面（#271）

一個 issue 開啟的所有 herdr agent 稱為「issue team」，放在同一個 `i<n>` tab。版面固定，**只由 `use/team_layout.py` 建立**；agent 自己決定位置或自己 `herdr pane split`／`tab create` 會被政策擋下。

```
i<n> tab
+------------------+----------------------------+
|                  | researcher   (研究類才有)    |
|                  +----------------------------+
|                  | builder                    |
|                  +----------------------------+
|      lead        | tester                     |
|   (佔滿高度)      +----------------------------+
|                  | reviewer-spec              |
|                  +----------------------------+
|                  | reviewer-standards         |
|                  +----------------------------+
|                  | tester#2 …（額外槽位，往下追加）|
+------------------+----------------------------+
```

worker 超出單欄容量（見「最低高度」）時改排多欄，例如 54 行的 tab（每欄最多 3 個）放 5 個 worker（每欄仍須至少 60 寬，見「最小欄寬」；欄寬不足時 lead 自動縮窄，例如 184×54 放 6 個 worker 時 lead 縮為 60、每欄 62）：

```
i<n> tab（54 行）
+------------------+--------------+--------------+
|                  | builder      | tester       |
|                  +--------------+--------------+
|      lead        | reviewer-spec| reviewer-    |
|   (佔滿高度、     +--------------+ standards    |
|    寬度 --ratio)  | tester#2     |              |
+------------------+--------------+--------------+
```

## 規則
| 項目 | 規則 |
|---|---|
| 左側 | lead，佔滿高度，是 tab 的根 pane（`herdr tab create` 的 root pane） |
| 右側順序 | researcher（`--research` 才有）、builder、tester、reviewer-spec、reviewer-standards、reviewer-final（兩段審查的最後把關，#429），由上到下固定 |
| 額外槽位 | 同角色多實例（例如不同輪次或並行的 tester）以 `<角色>#<序號>` 往下追加在最底，不重排既有 pane；`--instance <序號>` 指定 |
| 數量 | 右側不限；pane 數超過警示門檻（`--warn-panes`，預設 8）印警告並記錄，仍然建立 |
| 最低高度 | 每個 worker pane 至少 16 行（#522）。每欄容量 = lead 高度（即 tab 高度）// 16；worker 數不超過容量時維持單欄，超過時欄數 = ⌈worker 數 / 容量⌉，依 `column` 順序由左而右、由上而下填（閱讀順序 = `column` 順序）；lead 保留 `--ratio` 的寬度，worker 欄等寬、欄內等高 |
| 最小欄寬 | 每個 worker 欄至少 60 寬（rect，#531）。切分前估算欄寬 =（tab 總寬 − round(lead 比例 × tab 總寬)）// 欄數，lead 比例取位置表的 `ratio`（第一個 worker 用 `--ratio`）。不足時自動縮窄 lead（#531，coordinator 在 PR #543 的要求）：lead 寬 = tab 總寬 − 欄數 × 每欄需求，新比例寫回位置表的 `ratio`，以 `pane resize` 調整，不移動 pane；多欄時每欄需求 62（`pane resize` 調整邊界時每條容許 ±1 欄誤差，一欄夾在兩條邊界之間），單欄 61。lead 下限 40（`MIN_LEAD_COLS`，另留 1 欄誤差）：lead 是 claude，以 `--permission-mode auto` 啟動，不出核准提示，只需容納輸入框與狀態列（未另行實測）。既有的窄 team 在下一次 `ensure`（含位置已存在的呼叫與 retire 後重啟）時依現有欄數重新平衡；agent 已存在時 `herdr_drive` 不呼叫 `ensure`，改呼叫 `team_layout.rebalance`（只 `pane resize`，不建立、關閉或移動 pane），所以每次重跑 `lead_run` 都會讓既有 team 套用欄寬規則（#545）。lead 縮到下限仍放不下時，先收掉位置表 `finished` 內已完成的位置再重算（#566，見「位置表」）；仍放不下才不切任何 pane，原因（含 tab 寬）寫入 `<box>/team-<n>.layout.log`，`ensure` 丟 `TeamLayoutError`（命令列結束碼 1），由 lead 上報；請放大終端機後重試 |
| 太矮 | tab 矮於 16 行（連一個 worker 都放不下）時不切任何 pane，原因寫入 `<box>/team-<n>.layout.log`，`ensure` 丟 `TeamLayoutError`（命令列結束碼 1），由 lead 上報；請放大終端機後重試 |
| 切法 | 第一個右側 pane 由 lead 向右切（`--ratio`，預設 0.5，可設定）；單欄時每個角色由上一個右側 pane 向下切，建立後以 `pane resize` 把右側各 pane 調成大致等高。多欄時新欄一律由 lead 向右切（lead 是唯一佔滿高度的 pane），欄內不足的格往下切，再以 `pane swap` 把各 agent 移到目標格、關掉多出的空 pane（不關任何既有 agent pane），最後以 `pane resize` 調整等高等寬 |
| 焦點 | 所有切出的 pane 與 tab 一律 `--no-focus`（不搶焦點）；只有 forge 上出現上報標籤（被擋或需要決定，coordinator 以 `status --refresh` 讀到）時才提示該 tab |
| 命名 | tab 標籤 `i<n>`（herdr 可能在前面加圖示，比對取最後一個字）；agent 命名維持 `i<n>-<cli>-<role>`，清理與 sweep 依賴它；lead_run 的 `review-<axis>` 對到 `reviewer-<axis>`；每輪重啟的 reviewer、tester 第 2 輪起加 `-r<輪次>`（`role_of_agent` 與位置表重建都會剝掉這個後綴） |
| 範圍 | 只處理 `i<n>` 命名的 tab；其他 tab（例如 worktool、seggpt、使用者自己的 tab）不動 |

## 位置表
`<box>/team-<n>.layout.json`（`<box>` 預設 `<ws>/.box`）記錄 `slots`（角色 key 對 pane id）、`column`（右側由上到下的順序）、`tab_id`、`machine`、`ratio`、`research`，以及 `finished`（已完成、可收掉的位置，#566）。

- `ensure_slot(tab, role)`：該位置的 pane 還在就直接回傳（冪等，不重複切）；沒有就依 `column` 順序補在原位。
- 每輪重啟（#247）：reviewer-spec、reviewer-standards、tester 每輪都是全新 agent，builder 沿用。`round_restart.start_round` 先 `retire_slot` 關掉舊 pane（並依 pane id 關掉殘留的 agent、驗證無殘留；關不掉重試一次，仍失敗不派工並上報 `needs-coordinator`，#367），再由 `herdr_drive` 的 `ensure_slot` 依 `column` 順序補回同一個位置，位置表順序不變（builder、tester、reviewer-spec、reviewer-standards）。不重用舊 pane、不在舊 pane 重新 start（舊 pane 的 agent 帶著上一輪對話）。
- 已完成的位置（#566）：位置表的 `finished` 列出步驟已完成、本輪不會再用的位置（lead、builder 永不列入）。`retire_finished(tab, box, keys, names=())` 把 keys 標為已完成並立即關掉 pane、自 `slots`／`column` 移除，names 為不在位置表的同名 agent（依名稱關 pane）；只關閉本次傳入的 keys，位置表中其他已完成的位置留給 `ensure_slot`（#588）。`mark_finished(tab, box, keys)` 只把 keys 標為已完成、不關閉（#588）；`ensure_slot` 為某個 key 建立新 pane 時把它自 `finished` 移除，每輪重複的 reviewer key 不沿用上一輪的標記；`ensure_slot` 欄寬不足時也先收掉 `finished` 內的位置再重算，空間足夠時不動。agent 狀態為 `blocked`（等人處理）的不收、留在 `finished`；每次收掉或不收都寫入 `<box>/team-<n>.layout.log`。狀態檔與結果檔不刪（`herdr_drive` 以結果檔快取，收掉的 agent 重跑仍回傳原結果、不重開 pane）。`lead_run` 以它收寫測試的 tester（`tester#2` 起），新一輪寫測試開始前以 `mark_finished` 標記上一輪 review 的位置，時機見 `lead.md`。184×54 的 tab 原本在 Pilot A（#395）累積 tester#2–#5、builder、reviewer-spec 後放不下 reviewer-standards，Pilot B（#391）累積 tester#2–#3 與一輪 reviewer 後放不下 tester#4。Pilot C（#396）在修正輪累積 builder、上一輪四個 review 位置與 tester#6 後放不下 tester#7。
- pane 自己消失：下次 `ensure` 依表補回原順序。補在最上方時，herdr 只能向右、向下切，所以先切在最上方 pane 之下再 `pane swap`。
- 位置表損毀、結構不合或不存在：不信任它，從 herdr 現況重建（agent 名稱 `i<n>-<cli>-<role>` 對到角色；沒有 agent 時 lead 取最左上的 pane），並把原因寫入 `<box>/team-<n>.layout.log`，回傳的 `warnings` 也會帶出。
- tab 已不存在：舊表作廢，重建 tab。lead 位消失（但 tab 還在）不自動重建，回報錯誤給人處理。
- 整組關閉（#233）：coordinator 的 `close_verified` 帶 `--box`（或 `--ws`）時一併刪除位置表與記錄檔；也可 `team_layout.py forget --issue <n> --box <box>`。

## 命令列
```
python3 -I .herdr-tracks/app/use/team_layout.py ensure --tab i7 --role builder --box <box> [--instance N] [--workspace W] [--machine M] [--cwd C] [--env K=V] [--research] [--ratio 0.5] [--warn-panes 8]
python3 -I .herdr-tracks/app/use/team_layout.py retire --tab i7 --role tester --box <box> [--instance N]
python3 -I .herdr-tracks/app/use/team_layout.py forget --issue 7 --box <box>
python3 -I .herdr-tracks/app/use/team_layout.py show   --tab i7 --box <box>
```
結束碼 0 成功（stdout 為 JSON，`ensure` 含 `pane_id`、`created`、`warnings`）；1 錯誤（非 `i<n>` tab、不合法角色、非研究類要 researcher、lead 位消失、tab 太矮，或 lead 縮到 40 後 worker 欄寬仍低於 60）。

## 誰呼叫它
- `herdr_drive.py --tab i<n>`（`lead_run.py` 每個階段都經它）：角色由 `--role` 或 agent 名稱推得，取代原本自己的 `pane split`；`--research` 帶研究類；agent 已存在時改呼叫 `team_layout.rebalance` 重新平衡既有版面（#545）。
- `lead.launch`、`coordinator.dispatch`：以 `ensure_slot(..., "lead")` 建立 tab 與 lead 根位置，再 `agent start --pane <根 pane>`。
- `herdr_drive.py --split-in` 是非 issue team 的通用切法，不在本版面內。

## 強制方式
`policy.default.toml` 的 deny：`herdr [--machine …] pane split`、`herdr … tab create` 一律擋（各角色皆然，含引號與環境變數前綴的寫法），reason 指向 `team_layout.py`；`team_layout.py` 本身由既有的 `(init|use|shared)/*.py` allow 規則放行。政策由 #253 的 hook 在執行前判定（#254）。測試另以原始碼掃描確保 `init/`、`use/`、`shared/` 內只有 `team_layout.py`（以及預檢與 `--split-in`）會呼叫 `pane split`、只有它會 `tab create`。

## herdr 實測與限制（0.9.5）
實測（臨時 tab，用完關閉；遠端用已存 machine，同樣只開臨時 tab）：
- `tab create --label --cwd --no-focus`、`pane split --pane --direction right|down --ratio --no-focus --cwd --env K=V` 全部可用，遠端 `--machine` 同樣可用。
- `--ratio` 是被切的原 pane 保留的比例，新 pane 拿剩下的；右側連切兩次 `down 0.5` 得 31／15／15，不是等高，所以要事後 `pane resize`。
- `pane resize --direction up|down --amount <正數>`：amount 是該分割比例的增量，負數被當成絕對值；移動邊界要用相鄰 pane 的對向（往下用上方 pane 的 `down`，往上用下方 pane 的 `up`）。
- `pane rename`、`agent rename`、`tab rename` 可設標題，但 agent 命名仍以 `i<n>-<cli>-<role>` 為準。
- `pane resize --direction left|right` 同理（#522 實測）：`right` 調整該 pane 位於左側的最近一個左右分割，`left` 調整位於右側的；由 lead 向右切出的新欄夾在 lead 與既有欄之間。
- `pane swap` 交換的是位置：pane id、terminal、畫面內容與 agent 名稱都跟著 agent 走（#522 實測），approvals、herdr_drive 由 agent 名稱查 pane id、位置表記 pane id，swap 後都仍指向同一個 agent，不需改寫位置表；swap 會改變該 tab 內的焦點 pane。
- `pane move` 在同一個 tab 內移動會回 `changed: false`、`reason: same_tab`，不會動（#522 實測）；跨 tab 移動可行但會讓 agent 暫時離開 `i<n>` tab，所以多欄排法不用它，只用 split、swap、close。
- codex-cli 0.173 的核准提示在 pane 低於約 15 行時收合成「[… N lines] ^a view all」（#513、#522 實測：一行 Reason 的指令提示在 11 行收合，長指令加短 Reason 在 15 行完整顯示，皆為可見行數），這是最低高度的依據；herdr 的 pane 高度（rect）含分隔線，位於其他 pane 下方時可見行比 rect 少一行，所以 rect 下限取 16；寬度不足時換行會吃掉更多行，所以另設最小欄寬（#531）。
- 最小欄寬的依據（#531，Pilot B #391 實測畫面，codex-cli 0.173）：rect 46 寬的 pane，codex 約在 41 欄換行，「Would you like to run the following command?」被拆成兩行、選項 2 折行、選項 3 被擠出畫面，approvals 判為 unknown 而上報。codex 指令提示最長的固定文字是「3. No, and tell Codex what to do differently (esc)」連縮排 52 欄，加上 rect 與實際換行寬度約 5 欄的差距約需 57，下限取 60 留餘裕；claude 的核准提示未另行實測。
- 限制：沒有「一次建好整排」的指令，只能逐次切，所以靠位置表保持冪等；`pane swap` 可能影響 tab 內的焦點（只用在補回最上方位置時）；均分用整數列數，約有 1 列誤差；遠端 pane id 只在該 machine 內有效，位置表記下 `machine`；遠端 Windows 的 `--cwd` 路徑格式沿用 `herdr_drive` 既有做法，沒有逐一實測。
