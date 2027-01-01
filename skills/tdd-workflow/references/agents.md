# 三種 agent 在 herdr 下的行為（實測）

實測日期 2026-12-03，herdr 0.9.5，本機 WSL2。方法：在臨時 tab 的三個 pane 各啟動一種 agent，只送無副作用的 prompt，用 `herdr agent start / prompt --wait / wait / read / send-keys` 觀察；測完關閉自己開的 pane。未修改任何 agent 的設定檔，批准只選「單次」。

## claude 下游工具（#853）

本機與遠端共用 `herdr-tracks/use/herdr_drive.py` 的 `CLAUDE_WORKER_TOOLS`。要讓某個角色多用一項工具，在該列的 tuple 加入工具名稱即可。輪次尾碼不影響選擇。

| 角色 | 表鍵 | 工具 |
|---|---|---|
| 實作 | builder | Bash、Read、Write、Edit |
| 寫測試 | test_writer | Bash、Read、Write、Edit |
| 驗收 | tester | Bash、Read、Write、Edit |
| 規格與規範審查 | reviewer | Bash、Read、Write、Edit |
| 最後把關 | reviewer-final | Bash、Read、Write、Edit |

表內角色以 `--tools` 指定清單，並加上 `--strict-mcp-config` 與 `--disable-slash-commands`。最後把關可用背景 Bash 等待完整測試。既有權限模式、hook 與 SendMessage 禁令維持原樣。lead 與研究角色沿用原設定，未知下游角色沿用原設定並在標準錯誤輸出警告。

## 對照表

agy 的指令提示畫面取自 #932，按鍵欄列出 `approvals.py` 的設定。實機按鍵驗證紀錄請查 PR #951。

| 項目 | claude | codex | agy |
|---|---|---|---|
| `--kind` | `claude` | `codex` | `agy` |
| 啟動參數（`herdr_drive.py` 的 `start_args`） | `--permission-mode auto -n <name> --settings {"promptSuggestionEnabled":false}` | `-s workspace-write -a on-request --no-daemon -c check_for_update_on_startup=false` | 無 |
| 啟動後狀態 | `idle` | `idle` | `idle` |
| `prompt --wait` 完成狀態 | `done` | `done` | `done` |
| 完成偵測 | `agent wait` 或 `get` 回 `done`／`idle` | 同左 | 同左 |
| 會 blocked 的情況 | ① 第一次進入未信任的資料夾（信任提示）② 讀工作目錄外的檔案 | 要在沙箱外執行指令（例如網路） | 指令待核准時仍可能顯示 `done`（#932） |
| blocked 畫面特徵 | ① `Quick safety check: Is this a project you created or one you trust?` ＋ `❯ No, exit / Yes, I trust this folder` ② `Allow this read outside the working directories?` ＋ 四個選項 | `Would you like to run the following command?` ＋ `$ <指令>` ＋ `1. Yes, proceed (y)` | `Requesting permission for:` ＋ 指令 ＋ `Run this command?` ＋ `> 1. Yes, run command` |
| 單次批准按鍵 | ② 按 `4`（Yes, but ask again next time），**不需 Enter** ① 不要代按，由使用者決定 | `y`（單次）；`p` 會變成「之後都不再詢問」，不可用 | `1`（僅執行本次指令） |
| 拒絕按鍵 | `Esc`；`3` 為「No, ask again next time」 | `Esc`（會要求 codex 改做法） | `Esc` |
| 絕對不要按 | ② 的 `1`（永遠允許）與 `2`（永遠封鎖）；Enter 預設落在 `1` | `p` | `2`（本次對話永遠允許）、`3`（寫入 settings.json） |

- 廠牌：claude 為 Anthropic、codex 為 OpenAI、agy 為 Google。**reviewer 與 builder 須使用不同廠牌**：#308 的 `coding≠review` 已由 #429 退場，改為最後把關 `final_review` 與 `coding` 不同廠牌、`test_writers` 至少一位不同（#414），第一段 code reviewer 可與 builder 同廠牌；預檢與 `roles.py` 依使用者設定強制，規則見 `config.md`「新 TDD 鏈路的角色（#414）」。依額度自動換人且沒有不同家可用時可以同廠牌（#1147）。

## 實測輸出摘要

- claude：`agent start` 在 `/tmp` 回 `agent_not_ready … blocked during startup`，畫面是信任資料夾提示；改在已信任的目錄啟動後 `idle`。`prompt "只回覆 DONE" --wait` → `agent_prompted`，狀態 `done`。
- claude 讀 `/etc/hostname`：狀態 `blocked`（讀工作目錄外）；按 `4` 後數秒內任務完成、回報 `cycdesktop`。
- codex（無旗標）：`curl -sI https://example.com` 直接在沙箱內執行，名稱解析失敗（結束碼 6），**沒有 blocked**。要讓每個指令都需批准必須帶 `-s workspace-write -a on-request`。
- codex（`-a on-request`）：同一個 prompt → `blocked`，畫面為上表特徵；按 `y` 後約 5 秒回 `done`。
- agy：`prompt "只回覆 DONE" --wait` → `done`，畫面顯示 `DONE`；讀 `/etc/hostname`、`uname -a` 皆直接執行並回報，狀態 `done`。

## 注意事項

- **按鍵一律經 `approvals.py`（#205、#932）**：lead 不得手動送鍵。程式依政策與 CLI 種類選用上表的單次批准鍵，拒絕時送 `esc`。agy 的 `1` 不可用於 claude。
- 依 [#952 的提示判讀決議](https://github.com/ycpss91255-lab/software_factory/issues/952#issuecomment-8209045089)，只處理目前 CLI 的固定欄位問句與畫面底部的選單。選單後只容許空行與已知頁尾。遇到多個同欄問句、指令內嵌問句或編號選項時，上報且不送鍵。
  - codex 的問句和 `$ ` 前有兩格空白，第一個選項的 `›` 在第一欄，其餘選項前有兩格空白。問句折行時第二行也縮排兩格。
  - claude 讀取目錄外檔案時，問句和 `❯` 從第一欄開始，選項 2 至 4 縮排兩格。有上下框線的樣本整組右移一格，見 `herdr-tracks/tests/test_approvals.py:29` 與 `herdr-tracks/tests/test_no_prompt_suggestion.py:134`。
  - agy 的三個標題與第一個選項的 `>` 從第一欄開始，指令首行縮排三格，選項 2 至 4 與導覽頁尾縮排兩格，見 `herdr-tracks/tests/test_agy_screen.py:11`。

- **claude 一律關閉提示建議（#356，程式強制）**：提示建議會在輸入框放入沒人送出的預測文字（例如像 coordinator 指示的句子）。本機的 claude 啟動路徑都帶 `--settings {"promptSuggestionEnabled":false}`，pane 初始化另設 `CLAUDE_CODE_ENABLE_PROMPT_SUGGESTION=false`（遠端 PowerShell 只設環境變數：舊版 PowerShell 會吃掉 JSON 引號，claude 收到不合法的 `--settings` 會直接結束）；對 agent 送訊息一律經 `herdr_drive.prompt_agent`：claude 先讀畫面，共用辨識器（`approval_prompt.parse_prompt`）認得核准提示就不按鍵也不送（driver 回 blocked；任務內容改變時的舊任務提示例外，只送 `esc` 拒絕後交派，#535）；輸入框有字就重複 `ctrl+u` 並重讀，清空才 `agent prompt`（實測每行要兩次：清內容、刪換行），上限內清不掉就不送（reason `input_not_cleared`）；讀畫面判斷狀態或找回報前以 `strip_input_box` 去掉輸入框內未送出的文字。不對 coordinator `agent prompt`（#368）；lead 也不回傳 coordinator，狀態以 forge 為準（#371，見 `coordinator.md`「狀態來源：forge」）；codex 的輸入框不清空也不剝除。交派後回報 `agent_prompt_stalled` 時，若最後一個 `›` 輸入列（含折行）仍是完整派工文字，且下方只有狀態列或空白，就補按 Enter 至上限，草稿仍在則還原舊狀態；文字移到對話紀錄後只等待。codex 草稿開頭被截掉時不會補送。agy 的輸入框平時不清空，只有派工文字開頭被截掉時才以 `ctrl+u` 清空並重送完整任務（#906，次數與等待見 `lead.md`）。
- **agy 閒置輸入框（1.6.6，2026-12-31，#926）**：啟動後等待 20 秒，未輸入文字時，第一欄為 `>` 的一行上下各有一條 `─`（U+2500）橫線。公告與提示文字會變，不作為辨識條件。指令核准選項也可能以 `>` 開頭，須先檢查核准與信任提示，再確認上下橫線。已有草稿的畫面尚未實測。

- **按鍵後不要立刻信任 `agent wait`**：送出 `y` 或 `4` 之後第一次 `wait` 仍可能回 `blocked`（狀態更新有延遲），要輪詢 `agent get` 直到不是 `blocked`。
- `agent prompt --wait --until blocked --until done` 可同時等待兩種結果。
- claude 的信任資料夾提示是持久的信任決定，driver 遇到只回報 `blocked`（結束碼 3），由使用者處理。
- 在跑其他 workflow 的 herdr 環境裡，`herdr agent list` 會列出所有 agent，操作時只針對自己建立的名稱。
- agy 在交派前與 `idle`／`done` 時會檢查畫面。偵測到指令核准提示就回報 `blocked` 和 `approval_prompt`，停止交派或補送任務（#932）。

## model 與 effort 旗標（以各 CLI 的 `--help` 實查，2026-12-03）

| agent | model | effort |
|---|---|---|
| claude | `--model <model>`（可用別名如 `fable`、`opus`、`sonnet`，或完整名稱） | `--effort <level>`：`low`、`medium`、`high`、`xhigh`、`max` |
| codex | `-m, --model <MODEL>` | **未確認**：`--help` 沒列出專用旗標，只有通用的 `-c <key=value>`；不臆測設定鍵名，指定 effort 會被預檢擋下 |
| agy | `--model`（`agy models` 可列出可用 model） | `--effort`：`low`、`medium`、`high`、`xhigh`、`max` |

- `herdr_drive.py` 的 `--model`、`--effort` 依 `--kind` 轉成上表的旗標，接在 `herdr agent start … --` 之後；**沒指定就不傳**。
- codex 的 effort 之後若查到可靠的設定方式，補進 `use/herdr_drive.py` 的 `EFFORT_FLAG` 與此表即可，不需改其他地方。

## 核准與沙箱旗標（以各 CLI 的 `--help` 實查，2026-12-04，#205）

| 項目 | claude | codex | agy |
|---|---|---|---|
| 核准模式 | `--permission-mode <acceptEdits｜auto｜bypassPermissions｜manual｜dontAsk｜plan>` | `-a, --ask-for-approval <on-request｜never>`；`--approve-for-me`（自動審核核准請求） | `--mode <accept-edits｜auto｜plan>` |
| 沙箱 | 未見獨立沙箱旗標 | `-s, --sandbox <read-only｜workspace-write｜danger-full-access>` | `--sandbox`（終端機限制） |
| 略過所有核准（**本工具一律不用**） | `--dangerously-skip-permissions`、`--allow-dangerously-skip-permissions` | `--dangerously-bypass-approvals-and-sandbox` | `--dangerously-skip-permissions` |
| 額外授權目錄 | `--add-dir <dirs…>` | `--add-dir <DIR>` | `--add-dir <DIR>`（可重複；1.5.25 實查，#410） |
| 本工具的啟動參數 | `--permission-mode auto -n <name>`（+ `--add-dir`） | `-s workspace-write -a on-request --no-daemon -c check_for_update_on_startup=false`（+ `--add-dir`） | 無（+ `--add-dir`） |

- codex 用 `-a never` 會讓需要沙箱外權限的指令直接失敗而不是詢問，builder 的 commit（寫共用 `.git`）與網路操作會被擋，所以維持 `on-request`，改以 `--add-dir` 預先授權 worktree 的共用 `.git`，其餘提示交給 `approvals.py` 依政策判定。
- codex 一律帶 `--no-daemon`（#417）：不帶 `-c` 也不帶 `--no-daemon` 的互動 codex 會接上機器上已在執行的共用 app-server daemon（可能由別的 shell 啟動、版本不同），工具指令繼承 daemon 的環境而不是 pane 的，`GH_TOKEN`、`HERDR_TRACKS_AGENT`、`HERDR_TRACKS_ISSUE`、`GIT_*` 都傳不進去：gh 可能以錯誤帳號執行，依環境變數判定範圍的政策也會失效（#408 查出）。`--no-daemon` 讓 codex 在本程序執行 app-server。實測（codex-cli 0.173.0，2026-12-07，丟棄式非 git 目錄，pane 先設好三個變數，只印 set／unset）：帶 `--no-daemon` → 三個都 `set`，rollout 記為 `cli_version 0.173.0`、`source cli`；不帶 → 三個都 `unset`，rollout 記為 `cli_version 0.174.0`、`source vscode`（即共用 daemon）。codex 更新後 daemon 行為若改變，測試抓不到，以此實測方式重驗。
- codex 一律帶 `-c check_for_update_on_startup=false`（#659）：有新版時啟動會先停在「Update available」選單，派工因此停住。只影響派工啟動的 codex，不改 `~/.codex/config.toml`。實測（codex-cli 0.177.3，可更新到 0.178.0，2026-12-17）：不帶時出現選單，帶了直接進入輸入畫面。codex 日後改名或移除該設定時測試抓不到，以此方式重驗。
- agy 未帶 `--add-dir` 時，寫入工作區外（例如 `<ws>/.box`）會跳「Reason: outside workspace／Allow creation of this file?」；帶 `--add-dir <dir>` 後寫入該目錄不再提示（1.5.25 實測，#410）。
- agy 指令提示（#932）的 `Command`、`Requesting permission for:` 和 `Run this command?` 必須從第一欄開始。`Command` 下方的分隔線後須有空行，理由可省略。舊格式沒有分隔線時，下一行須以 `Reason: ` 開頭。`approvals.py` 讀取後兩個標題之間的指令，略過指令前後的空行。指令中間有空行、出現省略記號、折行內容等於提示標題，或缺少 `4. No, cancel` 時，上報且不送鍵。
- 畫面顯示指令標題與問句時，即使狀態為 `done`，也停止派送或補送任務。四個選項尚未完整顯示，或游標未選中 `1. Yes, run command` 時，上報且不送鍵。
- 依 [agy 1.6.5 的兩欄畫面](https://github.com/ycpss91255-lab/software_factory/pull/951#issuecomment-8198023445)判讀縮排。首行須以三個空格開頭。後續行只要有縮排就上報，包括另起一行的指令與縮排不足三格的情況。無縮排的接續行以一個空格接回，不要求加寬 pane。若前行已達分隔線寬度、僅剩一格而接續行以全形字開頭，或前行以 `/`、`-` 結尾，無法確認是否切斷單字，上報且不送鍵。
- 完整指令依政策單次批准（`1`）、拒絕（`Esc`）或上報，並留下稽核紀錄。上報附 pane 位置、提示理由與可完整辨識的指令。實測畫面與按鍵見 [PR #951](https://github.com/ycpss91255-lab/software_factory/pull/951#issuecomment-8197453100)。

## reviewer 與 tester 的結果格式（#306）

結構化結果依 `use/lead_run.py` 的 `FIND_SCHEMA`：`axis`、`findings`、`checks`。每個 finding 有 `file`、`issue`、`fix`、`severity`（`blocker`／`major`／`minor`），`blocker` 與 `major` 另附 `repro`（`command`、`output`、`sha`，SHA 須是本 PR 的 commit），base 上也重現時填 `base`（`reproduces`、`command`、`output`、`sha`）。缺證據或 SHA 不屬本 PR 的一律降為建議、不擋；base 已重現的記為既有問題列入最終交接留言。判定規則與限制見 `gates.md`「審查發現的重現證據」。`repro`、`base` 在 schema 是選填，缺了不會讓 driver 判定結果格式錯誤，而是由閘門降級。驗收 tester 在 `checks` 填 `id` 為 `probe` 的一項，`probes` 逐次列出反例的 `command`、`exit_code`、`output`，缺少時驗收不通過（#1223）。
