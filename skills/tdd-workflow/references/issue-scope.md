# 「夠小」的標準：何時直接跑、何時先拆

一個 workflow 只負責一個 issue。啟動前先判斷這個 issue 夠不夠小。

## 先確認要維護的產品（#691）

開 issue 前先指出要修的 skill 文件、腳本、hook 或設定。Test seams 的介面填產品的公開介面或內容，例如 `use/lead_run.py` 的結束碼或 `lead.md` 的內容。若檢查文件的掃描器本身就是測試，由寫測試者在紅燈加強掃描，builder 只修被掃描的文件。不為掃描測試另寫測試。

只有使用者明確要求時，才可開以修改測試工具為目標的 issue。請在 issue 本文另起一行寫「使用者核准：」並直接貼上使用者核准留言的完整連結，格式為 `使用者核准：https://github.com/<owner>/<repo>/issues/<編號>#issuecomment-<留言編號>`。純文字、一般 issue 網址及其他段落中未標為核准的連結都不能作為核准紀錄。核准只適用於修改範圍，Test seams 仍須指向產品。

`gates/body_lint.py` 在建立 issue 與 lead 啟動前強制檢查每條 seam 的介面欄，遇到 `tests/` 目錄或 `test_*.py` 就拒絕。「內容」裡辨識出的路徑全是測試時，必須有上述本人核准或下列委託核准。路徑比對不分大小寫。判斷修改對象時只排除「使用者核准：」欄與網址，無副檔名的產品路徑須含斜線與英文字母。三項依據若寫在「內容」段落，其中的產品路徑仍算修改對象，此時兩種核准都沒填也會通過閘門。請把委託欄位與依據寫在「內容」以外的段落。本人核准只驗連結格式，reviewer 須確認實際修改對象、留言作者與核准內容。

### 純測試 issue 的委託核准（#1084）

只有使用者本人可在工作區的 `.herdr-tracks/upgrade-delegation.json` 加入 `"test_approval": {"repo": "org/demo"}`，repo 須與 `sf.toml` 的 `[forge].repo` 相同。首次只委託測試時，記錄另填 `workspace`（工作區絕對路徑）、`date`（當日 ISO 日期）及 `allowed`（空陣列）。已有升級委託時保留原欄位。移除 `test_approval` 即撤回測試委託。升級指令重新授權會覆寫整份記錄，撤回升級會刪除整份記錄，兩者都會使測試委託失效。agent 不得建立或修改記錄。

僅 coordinator 可在確認三項條件後逐行填寫以下欄位，並以 `body_lint.py issue <內文檔> --ws <工作區>` 檢查。任一條件不符就請使用者本人核准。兩種欄位不可混用。委託欄位須寫在程式碼圍欄外，圍欄內的只視為範例。reviewer 須核實每項依據，閘門只驗證欄位、執行角色與現行委託。

```text
委託核准：coordinator
委託記錄：.herdr-tracks/upgrade-delegation.json
現有行為：說明一般使用者會用到的現有行為及使用情境
未涵蓋：附上改壞該行為後現有測試仍通過的輸出或其他依據
測試範圍：列出新增的產品案例，確認不刪除或弱化既有測試，也不為測試工具另寫測試
```

介面欄單獨填 `tests` 也算指向測試目錄。若 `unittest`、`pytest` 或 `discover` 的參數指向測試目錄或測試模組，例如 `pytest -q tests` 或 `python3 -m unittest tests.test_scan`，請改填被測產品的路徑或指令。產品介面的敘述仍可提及 tests 數量。

## 夠小（直接啟動 workflow）

同時符合：

1. **單一事件**：現象與目標能用一句話說完，不含「順便」。
2. **單一 PR**：一個 PR 就能完整交付，PR 描述裝得下 red→green 的 commit 對。
3. **最小單元 commit**：能拆成數個各自只做一件事的 commit（一個行為、一次文件同步、一個清理步驟）。
4. **可獨立驗收**：有明確的驗收標準，不依賴同一批其他未完成的 issue。

例：
- 「預檢要檢查遠端 gh 帳號登入」：一個檢查項、一組測試、一份文件。
- 「`herdr_drive.py` 新增 `--poll-s`」：一個參數、一個行為。
- 「移除誤 commit 的 `__pycache__` 並加 `.gitignore`」：一個清理。

## 太大（先拆成 parent／sub-issue）

任何一項成立：

- 驗收標準超過一組彼此獨立的條目，或需要不同人／不同 agent 各做一塊。
- PR 會同時動到互不相干的模組，或要同時改行為與搬檔。
- 內文出現「以及」「同時」「順便」串起兩件以上的事。
- 預估 commit 超過一個 PR 能清楚審查的量。

例：
- 「角色可設定、預檢強制分離、workflow 參數化」：三件事，各一個 sub-issue（#88、#94、#89）。
- 「支援 GitLab」：要拆 forge 介面、`glab` 帳號、MR 名詞對應等多個 sub-issue。

## 拆的做法

1. 由 admin 帳號先在 parent issue 列出子任務，為每件事開一個 sub-issue（先開 issue 再動手；開立遵守 `--label` 與 `--body-file`）。
2. 以 API 連結 parent／sub（agent 帳號無法連結，見 `rules.md`）。
3. 對每個 sub-issue 各派工一次（`coordinator.py dispatch --issue <sub-issue 編號> …`，參數見 `coordinator.md`）。
4. parent issue 本身不派工；要不要拆由 admin 在派工前依本頁標準判斷。

## 怎麼先看計畫

用 `lead_run.py … --dry-run`：只印出分支、worktree、各 agent 與帳號，不啟動 agent、不碰 GitHub。確認角色與帳號正確再實跑。

## Test seams 欄位格式（#121、#186）

implement 類 issue（有行為變更）開立時必須有「## Test seams」，lead 才會啟動 builder。**格式固定**，工具以 `shared/seams.py` 解析：

```
## Test seams
- 介面：hooks/policy_guard.py｜抓得到：允許與拒絕的指令判定錯誤｜抓不到：hook 在真實環境是否被載入
```

- 每個 seam 一行，三個欄位都必填，用全形或半形的 `｜`／`|` 分隔：`介面：<檔案路徑或指令>｜抓得到：…｜抓不到：…`
- 寫成自由文字、少了「抓得到」或「抓不到」、整個欄位缺漏，都會被判為不完整；純文件 issue 用 `--no-behavior` 略過。
- 不完整時 lead 不啟動 builder，而是上報 `needs_decision`：留言會列出具體錯誤、格式範例，以及兩個選項（補齊 Test seams 後重跑／同意本 issue 不設 Test seams）與 lead 的建議。補上欄位後，用同一個指令重跑即可接續。

