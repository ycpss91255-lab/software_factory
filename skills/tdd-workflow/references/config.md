# 設定檔（herdr-tracks.toml）

範例：`config.example.toml`。設定檔只存名稱與路徑，不存任何 token，可放進 git。

### 排除放在 test 或 tests 下的執行程式與文件（#885）

由使用者在目標 repo 外的工作區設定檔加入下列內容。已有 `[test]` 時只加入鍵，保留原本的 `command`。

```toml
[test]
not_tests = ["script/test/", "doc/test/"]
```

每項都從 repo 根目錄起算，區分大小寫，以 `/` 結尾，不能含空路徑段、`.`、`..`、反斜線或萬用字元。使用前檢查會列出有效的 `not_tests`，格式錯誤時以結束碼 6 擋下。省略此鍵沿用原判定。

宣告涵蓋子目錄。檔名符合 `test_*`、`*_test.*` 或 `*.bats` 的檔案仍受保護，例如 `script/test/drivers/test_name_backtick.sh`。不能單獨豁免檔案。

- **宣告後新增的 PR** 由寫測試的 tester 在紅燈提交測試，builder 在綠燈修改 `script/test/test.sh` 或同步 `doc/test/unit.md`。目標分支刪改清單的其他段落時，`merge_base.py` 可直接合併。若同一段落發生文字衝突，會回報 `conflicts`，由 builder 解決。
- **宣告前已修改清單的 PR** 若紅燈提交已包含 `doc/test/unit.md`，新增宣告不會解除鎖定。合併因清單刪改遭拒時，仍由寫測試的 tester 以 `premise` 提交同步清單，再由 builder 重試合併。

`refactor_check.py` 回傳 0 表示通過，1 表示重構修改了測試檔。若 `HERDR_TRACKS_CONFIG` 指向不存在或無法讀取的設定檔，會在標準錯誤輸出說明原因並回傳 2。請確認路徑與讀取權限後重跑。

只列出已核對的最小目錄。若混有檔名不符合上述規則的測試，builder 也能修改它們。請先分開存放，避免用符號連結或改名搬移測試。

### Go 測試包裝指令（#946）

目標 repo 使用 Go、但執行環境未安裝 `go` 或需經工作區腳本執行單一 Go 測試時，可在工作區設定檔的 `[test]` 區塊指定 `go_command`（可為指令前綴或絕對路徑腳本）：

```toml
[test]
go_command = ["just", "test", "go-path"]
# 或：
# go_command = ["bash", "<workdir>/.track/go_test.sh"]
```

- **來源與參數**：`go_command` 僅由設定檔載入，不接受紅燈訊息直接指定包裝腳本；紅燈訊息仍寫 `go test ...`（Go module 不在根目錄時可以 `cd <repo 內相對目錄> &&` 開頭）。重跑時將 `go test` 之後的參數原樣附加於 `go_command` 後方，目前目錄為受測 worktree／重跑快照根目錄或 `cd` 指定的子目錄。
- **允許範圍**：僅允許 repo 內相對套件路徑（`.`、`./...`）與 `-run`、`-count`、`-v`、`-timeout`、`-race`、`-tags`（支援等號寫法）；`-exec`、`-toolexec`、`-o`、環境變數前綴與 repo 外套件路徑一律拒絕。政策只對 `test_writer`、`builder`、`tester` 放行合法的 `go test` 與設定檔指定的 `go_command`。
- **輸出與重跑**：包裝指令須原樣保留 `go test` 的結束碼與輸出（`--- FAIL: TestX`、`--- FAIL: TestX/子案例`、`*_test.go:行:欄: undefined: 名稱` 搭配 `[build failed]`）。未設定 `go_command` 時直接執行 `go test`；環境找不到 `go` 且未設定 `go_command` 時，重跑不通過並回報缺少執行檔。
- **與其他語言隔離**：`go_command` 與 `[test] command` 各自獨立；只設 `go_command` 不影響 Python 與 Bats 重播，同時設定 `[test] command` 時 Go 重播仍使用 `go` 或 `go_command`。

```toml
[roles]                 # 誰負責什麼：claude / codex / agy
coding    = "codex"     # 實作
supervise = "claude"    # 監督實作中的 agent
review    = "claude"    # PR review
triage    = "claude"    # issue / PR 審核
research  = "agy"       # 研究查詢
# test_writers = ["codex", "claude"]   # 新鏈路角色（#414），可省略；說明見「新 TDD 鏈路的角色」
# acceptance   = "claude"
# code_review  = "codex"
# final_review = "claude"

# [agents.review]       # 可省略；各角色的 model／effort，沒寫或空字串 = 該 agent 的預設值（#117）
# model  = "opus"
# effort = "high"

# [language]            # 可省略；產出語言由使用者指定，沒寫就是 zh-TW（#127）
# default         = "zh-TW"
# external        = "en"               # 寫到組織外 repo 時使用；空字串 = 同 default
# internal_owners = ["<org>"]          # 屬於自己的 repo owner；清單為空就一律用 default

[forge]
type = "github"         # github | gitlab（gitlab 尚未實作）
host = "github.com"
repo = "owner/repo"
# full_suite_command = "python3 -I -m unittest discover -s tests"
# final_timeout_s = 3600  # 沒有 merge queue 時，占住最後把關順位的秒數上限
# full_suite_ci_check = "full-suite"  # 有 CI 負責完整測試才啟用，commit status 的 context 固定為 full-suite
# full_suite_ci_account = "github-actions[bot]"  # CI 寫入 commit status 的帳號
# separation = [["admin", "builder"]]  # 可省略；只能加嚴：與預設相對組合併，不能移除預設配對

[forge.accounts]        # 角色 → 帳號
admin      = "..."      # 開 issue、設 sub-issue、驗收、合併
lead       = "..."      # issue lead 專用帳號（write 以上；supervisor 為舊別名）；不回退到其他角色
builder    = "..."      # 實作、push feature branch 到主 repo、開 PR（write）
test_writer = "..."     # 必填（#428）：寫測試的 tester（#414）；與 builder 不同帳號；沒設定時 lead_run 拒絕執行（含 --dry-run）
acceptance     = "..."  # 必填（#432）：驗收 tester（#414）；與 builder 不同帳號；沒設定時 use 預檢擋下
final_reviewer = "..."  # 必填（#432）：最後把關（#414）；與 builder、lead 不同帳號；沒設定時 lead_run 拒絕執行（含 --dry-run）
# tester     = "..."    # 可選：獨立測試；必須與 builder 不同帳號
# reviewer   = "..."    # 可選：PR review；未設定時回退到舊欄位 supervisor
# researcher = "..."    # 可選：研究留言；未設定時回退到舊欄位 supervisor

[forge.min_permission]  # 可省略；各角色對 repo 的最低權限（NONE<READ<TRIAGE<WRITE<MAINTAIN<ADMIN）
# admin      = "MAINTAIN" # 預設
# lead       = "WRITE"    # 預設；reviewer、tester、researcher 預設 TRIAGE
# builder    = "WRITE"    # 預設；直接推 feature branch 到主 repo，不使用 fork

[workspace]             # 可省略；有填 ws_dir 預檢才檢查佈局（唯讀）
# ws_dir       = "<name>_ws"  # <name>_ws/src 只放 main；每個 issue 一個 <name>_ws/worktree/<issue>/<slug>
# （舊的 worktree_dir 設定已不再生效，寫了預檢與 trust.py --auto-config 會警告：目錄固定為 <ws_dir>/worktree/<issue>/<slug>，見 worktree-tools/README.md，#238、#267）
# default_branch = "main"     # 可省略；src 應在的預設分支。沒填就用 admin 帳號查 repo 的預設分支（#165）
# 暫存（任務檔、結果檔、狀態檔）預設放 <ws_dir>/.box（herdr_drive.default_box），不放 src 或 worktree（#211）

# 既有 issue 豁免門檻 issue_lint_since（#228、#242）不在設定檔：由 init 的引導式設定寫入 <ws>/.herdr-tracks/settings/issue_lint_since.json
#（建議值＝repo 目前最大的 issue／PR 編號加一，使用者在終端機確認；agent 不得修改，政策 deny 寫入 <ws>/.herdr-tracks）。
# 編號小於它的既有 issue 一併豁免 Test seams 與格式檢查；缺設定就不豁免，程式內沒有預設門檻。設定檔若留著舊的 [gates] issue_lint_since 會被拒絕。

[policy]                # 可省略；操作邊界政策檔（#161），沒填就用隨 skill 提供的預設政策
# file = "<路徑>/policy.toml"  # 格式與預設值見 boundaries.md
# 可用 ~ 與相對路徑（相對於執行時的目錄）；預檢、lead 給的核准指令（approvals.py --policy）都用同一份（#311）

[machine]               # 可省略；要在遠端跑才填
label       = "Windows"                 # herdr machine add 時的 --label
ssh_target  = "user@host"
ssh_key     = "~/.ssh/id_ed25519_herdr"   # 可省略（#199）：省略時預檢不檢查私鑰檔，登入與遠端指令不帶 -i，交給 ssh config
remote_home = "C:/Users/<user>"
```

## 遠端測試的同意紀錄（#1258）

設定 `[remote_test]` 後，使用者同意一次傳送範圍，各 issue 共用。紀錄放在 `<ws>/.herdr-tracks/settings/remote_test_consent.json`，政策禁止 agent 寫入。內容是 JSON 物件，四個欄位都必填：

- `date`：同意日期，格式 `YYYY-MM-DD`。
- `ssh_target`：與設定檔 `[remote_test]` 的 `ssh_target` 相同。
- `scope`：固定為 `worktree-v1`，代表各 issue 工作目錄的程式與測試，包括未提交的新檔案，不含被 git 忽略的檔案，只送到設定的主機，執行後不留檔案。
- `source`：記錄這次同意的連結。已有 owner 決定時沿用該連結。

紀錄有效時，`herdr_drive.py` 在派工訊息寫明授權、範圍與紀錄位置。紀錄缺漏、主機或範圍不符時不寫授權，`lead_run.py` 在派工前於 issue 留言請使用者同意，同一主機與範圍只提示一次。

## 角色分配

- 預設：codex 實作、claude 監督與 review／issue 審核、agy 研究。
- 使用者可改，例如 agy 實作、codex review、claude 審核 issue／PR；沒寫的角色用預設值。
- 角色名只能是 `coding`、`supervise`、`review`、`triage`、`research`；agent 只能是 `claude`、`codex`、`agy`，否則 `use/roles.py` 的 `load_roles` 丟出清楚的錯誤。agent 名稱先去頭尾空白、轉小寫並解析別名（`claude-code`、`anthropic` → `claude`；`codex-cli`、`openai` → `codex`；`antigravity`、`google` → `agy`）；空值與非字串一律是設定錯誤（#308）。
- **#308 的 `coding≠review` 已退場（#429）**：廠牌分離改由下節的 `final_review≠coding` 與 `test_writers≠coding` 負責；`final_review` 沒寫時沿用 `review`，所以只有舊鍵、`review` 與 `coding` 同廠牌的設定仍被拒（違規改報 `final_review≠coding`）。`roles.py` 不再輸出 `vendor_violations`，預檢的「角色分配」只驗設定。
- `herdr_drive.py --kind <claude|codex|agy>` 依角色啟動對應 agent（預設 claude，行為不變）；各 agent 的啟動參數、批准按鍵與 blocked 特徵見 `agents.md`。
- 預檢只檢查被設定用到的 agent CLI（加上 claude）。
- `lead_run.py` 依解析結果以 `herdr_drive.py --kind` 啟動各角色的 agent。
- **lead 與 coordinator 限 claude（#380，暫定）**：`supervise`（lead 的 CLI）與 `[coordinator] cli`（可省略，預設 claude）不是 claude 就是設定錯誤（`roles.load_roles` 丟出原因：兩者以 Claude Code 的 session message 溝通，其他 CLI 不支援），lead_run、coordinator dispatch、預檢都拒絕。日後支援其他 CLI 再放寬。
- `[coordinator] name`：coordinator 的 session 名稱（以 `claude -n <name>` 啟動；lead 的 session message 收件者）。工作區有代號時固定使用 `<代號>-coordinator`，可省略 name。**無代號時派工與啟動 lead 必填 name**；英數開頭、只能有英數與 `. _ -`、不得以 `i<編號>` 開頭（那是 issue team 的名稱），否則是設定錯誤。dispatch 把名稱寫進 lead 的任務文字。`[coordinator]` 只收 `name`、`cli`。

## 新 TDD 鏈路的角色（#414）

依 #141 owner 決定（2026-12-07）重組的鏈路：寫測試的 tester 提交紅燈 → builder 綠燈與 refactor → 驗收 tester → code reviewer → 最後把關 → lead 合併。`test_writers` 與 `acceptance` 一律生效（#426；`test_writer` 帳號必填，#428）；`code_review` 與 `final_review` 一律生效，審查分兩段（#429，見 `lead.md`「兩段審查（#429）」；`final_reviewer` 帳號必填，缺少時 lead_run 拒絕執行、不退回單段審查，#432）。三個新鏈路帳號 `test_writer`、`acceptance`、`final_reviewer` 都由 use 預檢檢查存在、已在 gh 登入且不與相對角色共用（見 `preflight.md`「use 預檢（#251）」）。

- **鍵**（`[roles]`，皆可省略）：`test_writers`（清單，依序、1 位以上、不可重複）、`acceptance`、`code_review`、`final_review`；agent 名稱規則同上（別名、去空白、轉小寫），不合法時 `roles.load_chain` 以鍵名說明錯誤。
- **預設**：`test_writers = ["codex", "claude"]`、`acceptance = "claude"`、`code_review = "codex"`、`final_review = "claude"`（#141 的預設鏈路）。
- **舊設定的對應**：只有 `coding`、`review` 等舊鍵時照常讀取；`acceptance` 與 `final_review` 沒寫時沿用 `review` 的 agent（`review` 預設 claude，所以什麼都沒寫就是預設鏈路），`test_writers`、`code_review` 用預設值。不沿用 `review` 鍵當 code reviewer：`review` 仍是現行流程的 reviewer／tester，改它的預設會直接改變派工。
- **廠牌規則**：`final_review` 與 `coding` 不得同廠牌；`test_writers` 至少一位與 `coding` 不同廠牌。違反時預檢「廠牌分離：final_review≠coding」「廠牌分離：test_writers≠coding」為 ✗ 並附 `[roles]` 補法；`roles.py` 輸出 `chain_vendor_violations`，非空時結束碼 1，`lead_run.py` 拒絕執行（連 `--dry-run`）。這裡檢查的是使用者設定的人選。執行中依額度換人時，沒有不同家可用才由同一家擔任，見「依每週剩餘額度選派角色（#919、#1147）」。#308 的 `coding≠review` 已退場（#429）。
- **init 記錄**：設定檔有 `[roles]` 時，init 的 `role-chain` 項目在一次確認中列出四個角色的建議值（由設定檔算出），使用者按 Enter 採用或輸入修改，答案寫到 `<ws>/.herdr-tracks/settings/role_<鍵>.json`。有工作區時（`roles.py --ws`、`lead_run`、預檢的 `[workspace] ws_dir`）以記錄為準；記錄與設定檔**明確寫的**鍵不同時是設定錯誤（不猜哪個對：移除設定檔的鍵，或刪除記錄後重跑 init），記錄不合法也拒絕。
- **同廠牌例外（owner 決定，token 不足等）**：使用者把角色固定為同一家時，例外**只由 init 記錄**生效。依額度自動換人不需要這份記錄。使用者明確需要時，**在終端機**執行 `python3 -I <clone>/herdr-tracks/init/init.py --ws <ws> --config <設定檔>`：有角色組違反廠牌分離時，`same-vendor-override` 項目以白話說明情況與後果，使用者親手輸入原因（Enter、y、yes 不算），或確認畫面上由 agent 撰寫的草稿（#1146，見 tdd-workflow-init 的 `references/init-settings.md`），init 寫入 `<ws>/.herdr-tracks/settings/allow_same_vendor.json`（政策禁止 agent 寫入），內容為原因、被放行的違規清單（`waive`，例如 `final_review≠coding`）與 `[roles]` 表的指紋。`roles.same_vendor_override` 在記錄格式正確時放行，之後改變 `[roles]` 仍然有效，不必刪除或重填（#1147）；記錄損壞是設定錯誤（請刪除記錄後重跑 init）；沒有記錄就照常以同廠牌拒絕。設定檔的 `[roles] allow_same_vendor` 不論值為何都是設定錯誤：旗標永遠不能開啟例外，agent 加回旗標即被拒。生效時違規照列，另有 `vendor_warnings`：`roles.py --ws` 結束碼 0、預檢違規列改為 ✓ 並附「⚠ 使用者經 init 明確允許同廠牌（原因：…）」、`lead_run` 在 stderr 與 dry-run 輸出（`same_vendor`）警告，實際執行時在 issue 留一次警告留言。例外涵蓋本節的廠牌規則（舊記錄的 `waive` 含 `coding≠review` 仍視為格式正確）。讀得到記錄的入口：`lead_run.py`、`coordinator.py dispatch`（皆以 `--ws`）、`roles.py --ws`、預檢（`[workspace] ws_dir`）；預檢沒有設定 `ws_dir` 時讀不到記錄，同廠牌違規照常列為 ✗。

## 依每週剩餘額度選派角色（#919、#1147）

自動換人預設開啟，不需要使用者同意或填寫。沒有設定時採用以下內建規則。

- 每個角色先用原本設定的人選，其次依 codex、claude、agy 的順序。
- 保留值為 codex 10%、claude 5%、agy 15%。
- `allow_unknown` 為 agy，因為它沒有本機額度來源。
- 任一家有額度數字或用完標記時，就依規則選派。例如 codex 用完而 agy 額度未知時，由 agy 接續。
- 三家都沒有額度數字，也沒有用完標記時不換人，沿用設定的人選。先前已換人時，例如標記剛到期，下一次派工換回設定的人選。設定的人選未登入或無法核准時，維持目前的人選。

使用者要關閉或調整時，在終端機執行 init 並加上 `--only role-switch`，輸入一行 JSON 並確認。再次指定同一項即可修改。輸入 `{"enabled":false}` 會關閉自動換人，各角色固定使用設定的人選。輸入 `{"enabled":true}` 會恢復內建規則。若要調整原始人選和寫測試的人數，使用 `--only role-chain`。例如只允許程式調整第一關審查，可以輸入以下規則。

```json
{"priority":{"code_review":["codex","agy","claude"]},"reserve":{"codex":10,"agy":15,"claude":5},"allow_unknown":["agy"]}
```

`priority` 可列出 `coding`、`test_writers`、`acceptance`、`code_review`、`final_review`、`research`。每次啟動前，lead 依序找出可登入、有核准按鍵且剩餘百分比高於 `reserve` 的人選。最後審查和至少一位寫測試者優先選與寫程式者不同家的人選，沒有不同家可用時才由同一家擔任。寫測試者以設定人數為上限，人選不足時至少一位。進行中的任務沿用原派工，額度恢復後，下一次派工換回優先人選。

即使由同一家擔任，最後審查仍須是全新的 agent，審查項目與通過條件不變。每次換人後，lead 在該 issue 留言列出新舊人選、原因與當時各家剩餘額度。留言失敗時，下次選派或流程結束前會再試。

除了上述三家都沒有額度資訊的情況，現任額度未知時沿用並記錄。其他候選人額度未知時，只有列入 `allow_unknown` 才能選用。自訂規則省略此欄代表沒有例外。上例允許 agy 在額度未知時接替審查。若已因沒有合格人選停下，lead 只上報一次，等待期間讀取失敗會繼續等待。

### 預設資料來源

程式從本機讀取資料，不讀登入憑證，也不向廠商查詢。box 預設是 `<ws>/.box`，可由 lead 的 `--box` 指定。各家先檢查 box 的 `quota-<kind>.json`，若 `reset_at` 尚未到，一律視為剩餘 0%。否則依下表讀取。

| 廠牌 | 本機來源 | 計算方式 |
|---|---|---|
| codex | 家目錄 `.codex/sessions` 下最近更新的 JSONL，最後一筆 `payload.rate_limits.primary` | 只採用 `window_minutes = 10080`，剩餘為 100 減 `used_percent`，重置時間為 `resets_at` |
| claude | 家目錄 `.cache/ccstatusline` 最近更新的 `usage-*.json` | 超過 24 小時視為未知。剩餘為 100 減 `weeklyUsage`，重置時間為 `weeklyResetAt` |
| agy | 只使用 box 的額度限制紀錄 | 限制已過或沒有紀錄時視為未知 |

前兩家的有效資料若已過重置時間，視為剩餘 100%。讀不到資料的廠牌各自標為未知。執行檔須在 PATH，且 box 沒有 `login-required-<kind>`。啟動停在登入畫面時會留下該標記，成功啟動後清除。核准能力依 `use/approvals.py` 的 `APPROVE_KEY` 判定。

當用盡紀錄的 `reset_at` 為空時，程式以該檔案的修改時間為用盡時間，暫按剩餘 0% 處理。選派、換回優先人選及等待期間都使用下列規則，符合任一項就解除限制。

- 用盡後取得新的週額度資料，且剩餘大於 0%。codex 採用該筆事件的 `timestamp`，缺少時採用檔案修改時間。claude 採用快取檔修改時間。
- 週額度的重置時間晚於用盡時間，且已經到達。
- 用盡已滿一小時。即使來源沒有記錄時間，也可依原本的保留值、未知額度授權及分工規則重試。

用盡前的舊資料無法提前解除限制。查詢指令與快照也適用上述規則，可在各家資料中提供 `recorded_at` 和 `reset_at`（Unix 秒數）。重試仍用盡時，程式更新用盡紀錄並重新計時，同一次等待只上報一次。

等待狀態依角色分別保存。重試的角色開始執行後，程式只結束該角色的等待，並刪除啟動時已到期的用盡紀錄。同一角色的同一次等待只上報一次，全部角色都不再等待時才移除上報標籤。之後再次用盡時視為新的等待，會另外上報。

用盡紀錄只影響之後的選派。已啟動的任務照常輪詢並收取結果，不因其他角色寫入的紀錄停下或改派，也不會刪除該紀錄。任務自己回報額度用完時，才改派下一個合格的人選。審查者啟動後，同一輪沿用相同的名稱。

採用自訂規則時，不在 `priority` 內的固定角色若額度用完，也會等待該廠牌恢復後接續。同時有其他停止原因時，程式上報後結束，處理後須重跑 lead。

等待期間，程式記下曾受用盡紀錄限制的廠牌。之後 `reset_at` 已到、符合上述解除規則，或紀錄已被其他角色刪除，都視為限制到期。此時額度未知的廠牌仍須列入 `allow_unknown` 才會選用。規則適用所有廠牌與資料來源，重跑 lead 也相同。未曾受限制的廠牌只是讀不到額度，或用盡紀錄無法讀取時，繼續等待。

### 覆寫來源與還原

可用 `HERDR_TRACKS_WEEKLY_QUOTA_COMMAND` 指定輸出 JSON 的查詢指令。未設定時，優先讀取 `<ws>/.herdr-tracks/weekly-quota.json`，沒有快照才使用本機預設來源。兩種覆寫方式都以廠牌為鍵，每家提供 `remaining`（百分比或 null）、`logged_in` 與 `approval`（布林值）。

coordinator 可用 `roles.py switch` 搭配 `--ws`、`--config`、`--reason`、`--quota`（各家剩餘百分比的 JSON 物件）和 `--changes`（角色與人選的 JSON 物件）手動指定。指定後優先使用該人選，還原、額度降至保留值以下或等於保留值、授權範圍不再涵蓋時解除固定。用 `roles.py restore` 搭配相同參數並省略 `--changes` 還原最近一次切換，可加 `--issue` 指定隊伍。切換紀錄位於 `<ws>/.herdr-tracks/role-switch.jsonl`。

## model 與 effort（#117）

- 每個角色都可以在 `[agents.<角色>]` 指定 `model` 與 `effort`；角色名為 `coding`、`supervise`、`review`、`triage`、`research`，加上 `tester`（沿用 `review` 的 agent）。`driver`（原 JS 流程腳本的薄驅動）已移除（#316）；`[agents]` 底下沒有程式使用的鍵（含舊的 `driver`）不是設定錯誤，只在標準錯誤警告一行並忽略。
- **沒指定（沒寫或空字串）就用該 agent 的預設值，不傳任何參數**。
- 旗標以各 CLI 的 `--help` 實查（對照見 `agents.md`）：claude、agy 支援 model 與 effort；codex 只支援 model，**effort 旗標未確認，指定會被預檢擋下**，不靜默忽略。
- `use/roles.py` 的 `load_agent_settings`、`settings_for` 解析與組出參數；`resolve_all` 的輸出多一個 `agent_settings`，`lead_run.py` 依角色接到 `herdr_drive.py` 指令（`--model`、`--effort`）與 builder 的啟動參數。
- 預檢逐角色檢查設定是否被該 agent 支援；全部未指定時只顯示一列資訊「全部使用各 agent 的預設值」。
- 使用者什麼都沒輸入時的詢問流程與建議值見 tdd-workflow-init skill 的 `references/init-settings.md`。

## 語言（#127）

- 產出語言（issue、PR、留言、commit 訊息）由使用者在 `[language]` 指定：`default` 預設 `zh-TW`；`external` 是寫到組織外 repo 時用的語言，空字串或沒寫就同 `default`。
- 「組織外」的判斷：目標 repo 的 owner 不在 `internal_owners` 清單裡（清單非空時才判斷；清單為空就一律用 `default`）。沿用 #82 規則 5 的做法就是 `default = "zh-TW"`、`external = "en"`、`internal_owners = ["<自己的組織>"]`。
- 語言代碼格式如 `zh-TW`、`en`、`ja`；workflow 認得 `zh-TW`、`zh-CN`、`en`、`ja` 的名稱，其他代碼原樣寫進 prompt。
- **機器可讀區塊的鍵名與列舉值固定英文**，是協定的一部分，不受語言設定影響。
- 預檢顯示目前生效的語言；設定不合法為 ✗。`resolve_all` 的輸出有 `language`（這次實際使用的語言代碼），程式將它寫入任務提示。實際文字由撰寫者依 `rules.md` 核對並在交接留言記錄。

## init 標記落後（#251）

- `[init] outdated` 決定「標記的 `skill_version` 低於目前 `.herdr-tracks/app/VERSION`」時 use 預檢怎麼處理：`"warn"`（**預設**，沒寫就是它）只在標準錯誤警告並放行，`"block"` 擋下並回結束碼 6。其他值是設定錯誤（結束碼 1），不會默默當成 warn。
- lead_run 與 coordinator dispatch 讀同一份 `--config`；範例見 `config.example.toml`。

## 沙箱（#280，上層 #154）

可省略；沒寫就是沒有沙箱，既有流程完全不受影響。沙箱只適用於 repo 自己有 docker 環境（有 `devel` stage 的 Dockerfile）者；範例見 `config.example.toml`。

```toml
# [sandbox]
# enabled        = false              # 預設 false；true 才做沙箱預檢
# base_image     = "proj:devel"       # repo 的 devel stage 建出的本機映像；enabled = true 時必填
# extra_packages = []                 # 外包一層時額外安裝的套件名稱（不含 docker、ssh）
```

| 鍵 | 預設 | 說明 |
|---|---|---|
| `enabled` | 預設 `false` | 布林；`false` 時預檢整個略過（不呼叫 docker、不寫任何檔案） |
| `base_image` | 空字串 | 映像名稱（小寫，不含空白與選項）；預檢在這個本機映像內檢查 libc 與路徑一致性，不拉取、不建置 |
| `extra_packages` | 空清單 | 套件名稱清單（小寫英數與 `+ . _ -`，可帶 `=版本`，最多 64 個）；`docker`、`podman`、`openssh`、`ssh` 類套件一律拒絕（映像不含 docker 與 ssh） |

- **未知鍵與型別錯誤一律是設定錯誤**（結束碼 1，lead_run 與 coordinator dispatch 都是）。這同時是硬規則的強制點：**agent 容器永遠不取得 docker socket**，所以設定沒有任何掛載、socket、環境變數的鍵，也沒有 token 的鍵；**不設資源上限**，所以沒有 memory、cpus、pids 之類的鍵，也沒有資源上限的預設值，容器與 host 共用資源。
- 範圍僅限 builder、tester、reviewer、researcher；lead 與 coordinator 在容器外執行。Windows 不處理（有 WSL 者視同 Ubuntu）。本設定與預檢不含容器啟動與映像建置（見後續 issue #281 起）。
- **預檢失敗一律停止並上報，不降級為無沙箱**：已啟用但預檢未過時，lead_run 與 coordinator dispatch 在 use 預檢之後、任何 agent 與 GitHub 動作之前停下，結束碼 7；lead 寫 blocked 回報（`blocked #<n> <issue 連結>`），coordinator 把該 issue 記為被擋。沒有任何旗標或環境變數可以略過。要暫時不用沙箱，由使用者自己把 `enabled` 改回 `false`（agent 不得代改設定）。
- 預檢項目：devel stage 的 Dockerfile、docker 可連、是否 rootless、devel 映像基底是 glibc、daemon 與工作環境的路徑一致；細節見 `preflight.md`「沙箱預檢」。docker 不是 rootless 時，預檢警告，並要求使用者在 init 互動模式（TTY）輸入同意詞 `agree-non-rootless`；預檢自己讀同意記錄驗證（見 tdd-workflow-init 的 `init-settings.md`），無記錄、記錄被動過或與目前 daemon 不符都停止。

### 以 SF 本身啟用沙箱（#344）

SF 的 repo 根目錄有 `Dockerfile`，其中 `devel` stage 以 `debian:bookworm-slim`（glibc）為基底，只裝 python3、git、ca-certificates，足以跑 herdr-tracks 與 worktree-tools 的測試；不含 docker、ssh 與任何憑證。由使用者自己操作：

1. 在本機建出 `base_image`（agent 不代為建置）：`docker build --target devel -t sf:devel - < <ws>/src/Dockerfile`（Dockerfile 由標準輸入讀入，不送出任何 build context）。
2. 在自己的設定檔加入 `[sandbox]`，`enabled = true`、`base_image = "sf:devel"`（agent 不得代改設定）。
3. 執行 init（`--config` 指定該設定檔）：`sandbox-consent`（非 rootless 時需在互動模式輸入同意詞）與 `sandbox-image`（外包 claude、codex、agy 三個 CLI，缺時在互動模式經使用者同意後建置）兩個項目應判為 done，且原因不是「未啟用」或「不適用」。
4. 之後 lead_run 與 coordinator dispatch 的沙箱預檢應全數通過；任一項失敗即停止（結束碼 7），不降級。

Dockerfile 的 devel stage 與 glibc 基底由 `tests/test_sf_devel_dockerfile.py` 靜態檢查（移除 devel stage 或改用 musl 基底即失敗）；容器內實際執行行為由 Pilot 驗證。

## workspace 佈局與 worktree

一個 workflow 一個 issue、一個 worktree、一條 feature branch；佈局與用法見 `worktree.md`。`[workspace]` 只負責「預檢要不要檢查、檢查哪個 ws」；workflow 的 `ws`、`wtAdd`、`wtPrune` 由啟動時的 args 帶入（`wtDir` 固定為 `worktree`）。

## 合併前的發布確認（#985）

`[merge]` 的 `publish_paths` 可列出合併後會自動發布的檔案，例如 `publish_paths = [".github/workflows/publish-image.yml"]`。請填相對於 repo 根目錄的完整路徑，逐一精確比對。省略或填空陣列時不暫停。

審查與完整測試通過後，若 PR 改到清單中的檔案，lead 會在合併前列出命中路徑。由 `[forge.accounts]` 的 `admin` 在該 PR 單獨留言 `/approve-publish <PR 編號> <40 碼 head SHA>` 後，lead 重跑原指令即可接續。head 改變時須重新同意。

## 合併前的基底檢查（#835）

`[merge]` 的 `queue_runs_tests` 預設為 `false`，只接受 TOML 布林值。填入字串或數字會阻止合併。即使目標分支有 merge queue，預設仍會比較 PR head 與目標分支。落後時須先同步並重新驗收，無法取得有效比較結果時也會停止合併。

只有確認佇列會對合併結果執行完整測試，且測試失敗會阻止合併，才可設為 `true`。此時目標分支有佇列，PR 只是落後就不同步，直接對目前的 head 執行完整測試與最後把關（#1168）。完整測試期間只有目標分支前進時，仍照測試結果發布成功或失敗，沒有佇列、無法確認或設定不是 `true` 時發布 `error`（#1187）。有衝突、沒有佇列或無法確認時，最後把關前落後仍會先同步，衝突交給 builder。合併時有佇列就略過比較，沒有佇列仍會比較。程式信任這項宣告，不查核工作流程。若測試停用或只驗證 PR head，請將設定改回 `false`，避免未驗證的合併結果進入目標分支。

同一個 repo 與目標分支一次只有一個 PR 進行最後把關。設為 `true` 時，lead 查到 PR 已在佇列中，就讓下一個 PR 開始把關，再繼續等待合併（#1167）。PR 被移出佇列後要重新把關時，須重新排隊。設為 `false` 或目標分支沒有佇列時，要等 PR 合併或退回，下一個 PR 才能開始。

### 沒有 merge queue 時的自動排隊（#1153）

`lead_run.py` 以 GraphQL 讀取目標分支的 `mergeQueue`。有 merge queue 時不啟用本節的行為。讀不到時每 30 秒重讀，確認沒有之前不提前測試，也不計時。

- **提前測試**：排隊中的一個 lead 會自動執行 `merge_pretest.py`，把持有順位的 PR 與等待中的 PR 依序疊在最新的目標分支上測試。持有者自己會跑完整測試，只在後面的 PR 失敗且原因不明時才重測。目標分支、PR head 或前面的 PR 改變時，停止進行中的測試並重新計算。執行測試的 lead 中斷時，由下一個等待者接手。平行數取自主機負載，本機負載過高時一次測試一個。
- **失敗或衝突**：自動移出排隊，並在該 issue 留言。單獨疊在目標分支上就有問題時，退回 builder，修好並通過審查後排到隊尾。只有疊上前面的 PR 才有問題時，等那些 PR 離開後再處理。
- **占住順位逾時**：`[forge]` 的 `final_timeout_s` 設定上限，單位為秒，須為正數，預設 3600。逾時就讓出順位、留言並排到隊尾。等待 GitHub 恢復的時間不計入。已開始合併的 PR 不會因逾時移出，由合併等待上限處理。

提前測試通過後，輪到該 PR 且內容相同時，`full_suite.py` 會沿用結果。審查與合併閘門不變。

## 合併的等待時限（#1170）

`[merge]` 的 `merge_timeout` 設定 lead 合併時的等待秒數，預設 900，只接受正整數。填入其他值時 lead 不啟動，結束碼為 1。這個時限用在兩處：

- 合併前等待必要 CI 跑完。
- 送出合併後等待 PR 合併。每次讀到 PR 仍在 merge queue 就重新起算，所以排隊再久也不算逾時。連續這段時間讀不到排隊項目，PR 也沒有合併，才回報逾時。PR 被移出佇列時會直接回報失敗與原因。

## 留言與審查的禁用字詞（#1005）

在工作區設定檔的 `[privacy]` 下，用 `blocked_words` 列出不得公開的字詞。每項須為非空字串。省略此欄或填入 `[]` 表示沒有自訂禁詞。

```toml
[privacy]
blocked_words = ["internal-project", "private-script.sh"]
```

流程送出 issue 留言、PR 留言或審查前會重讀設定，補送佇列中的舊留言也一樣。比對範圍涵蓋全文與 JSON 區塊，忽略大小寫。字詞出現在較長的字串中也會阻擋整則留言。例如 `run_PRIVATE-SCRIPT.SH` 會命中第二項，本機訊息顯示 `privacy.blocked_words[1]`（索引從 0 開始）。預設 gh 執行器缺少設定檔來源時會停止送出。

## forge 帳號

- 無 CI 時，`[forge] full_suite_command` 應涵蓋 repo 的全部測試。腳本從 `--config` 讀取設定，省略時使用 `HERDR_TRACKS_CONFIG`。預設測試目錄為 `tests`，其他佈局請指定完整指令。腳本在工作樹根目錄拆分引數後直接執行，不經 shell。多個測試目錄可由 repo 提供一支腳本彙總，任一失敗就回傳非零。測試數取自 stderr 最後一筆符合 `Ran N tests in …` 的摘要，沒有摘要時取 stdout 最後一筆獨立的 `tests=N`。只有退出碼為零且測試數為正才會寫入成功。
  - 本機執行時，`full_suite_timeout` 設定整套上限（預設 1800 秒），`full_suite_test_timeout` 設定單一測試上限（預設 120 秒）。兩者均以正秒數設定。可用 `full_suite_log` 指定紀錄檔。
  - 單一測試計時支援 `test-all`（例如 `python3 -I test-all`）、`python -m unittest` 與其短選項組合（例如 `python3 -Imunittest discover`）。前面可加 `env`、`env --` 或 `env 名稱=值`。
  - 其他寫法如 `env -u`、`env -i`、透過 shell 或其他包裝程式啟動時，仍會即時記錄輸出，整套逾時或中斷時會清理行程群組。輸出與紀錄檔首行會提示「單一測試上限沒有啟用」並列出支援寫法，整套逾時時會再次提示。
- 帳號角色對應的最低權限（預檢會檢查，可用 `[forge.min_permission]` 覆寫）：依 #53：admin 需 MAINTAIN 以上（連結 sub-issue、合併）；builder 需 WRITE（直接推 feature branch 到主 repo、開 PR，**不使用 fork**）；lead 需 WRITE 以上（建立 branch、更新 issue／PR 狀態與回報；須是獨立帳號，不得與 builder、reviewer 共用）；reviewer、tester、researcher（含舊別名 supervisor）需 TRIAGE 以上（管理 issue 與 sub-issue、留言、review）。**agent 帳號（admin 以外的角色）不得是 repo 的 admin，也不得放進 ruleset 的 bypass 名單**。token 還需要 `repo`（或 `public_repo`）scope。無 CI 時，寫入 `full-suite` 的帳號至少須具 WRITE，`min_permission` 只能提高此門檻。兩階段由 `final_reviewer` 寫入，單階段由 `acceptance` 寫入，舊流程使用 `tester`。
- **每個角色都能指定帳號**：`admin`、`lead`、`supervisor`（lead 的舊別名）、`builder`、`tester`、`reviewer`、`researcher`。只設 `supervisor`、沒設 `lead` 時，lead 沿用該帳號；`lead` 不回退到其他角色。未設定時，`reviewer`、`researcher` 回退到 `supervisor` 的帳號；`admin`、`lead`、`builder` 不回退；`tester` 沒設就不啟用。
- **立場相對的角色必須用不同帳號**（例如 test 對 build、review 對 build、批准者不能是被批准者）。預設相對組：`builder≠tester`、`builder≠reviewer`、`builder≠supervisor`、`builder≠lead`、`lead≠reviewer`，以及新鏈路（#414）的 `builder≠test_writer`、`builder≠acceptance`、`builder≠final_reviewer`、`lead≠final_reviewer`（三個新帳號鍵不回退，皆必填：test_writer（#428）、acceptance 與 final_reviewer（#432）；寫測試的 tester 不論幾位共用 `test_writer`，code reviewer 沿用 `reviewer`），`[forge] separation = [[角色A, 角色B], …]` **只能加嚴**：自訂配對與預設合併，不能移除預設配對（空清單也一樣）；角色名稱不分大小寫，未知角色、自己配自己都是設定錯誤。帳號比對不分大小寫（GitHub 帳號不分大小寫）。回退與舊別名造成的相同也會被偵測（例如 supervisor 與 builder 同帳號，reviewer 回退過去；或只設 supervisor、沒設 lead 與 reviewer 時，lead 沿用、reviewer 回退成同一帳號，`lead≠reviewer` 違規，需另設 reviewer 或 lead）。tester 與 reviewer 都是檢查 builder 的一方、彼此不批准，不是相對角色，可以共用帳號。lead_run 啟動時執行同一檢查，違規即結束碼 1。預檢逐組輸出「帳號分離：A≠B」，違規為 ✗ 並說明哪兩個角色共用了哪個帳號。
- **可 import 的介面**（供 workflow 使用）：`use/roles.py` 的 `resolve_accounts(cfg)` 回傳 `{角色: 帳號}`（含回退，未解析到的角色不在結果內）；`check_separation(cfg)` 回傳違規清單 `[(角色A, 角色B, 共用帳號)]`；`ACCOUNT_ROLES`、`DEFAULT_SEPARATION` 為常數。未知的帳號角色丟 `ValueError`。workflow 以 `GH_TOKEN=$(gh auth token --user <resolve_accounts 的帳號>)` 為各角色取 token。
- agent 在 herdr pane 的帳號：啟動前在 pane 內 `export GH_TOKEN=$(gh auth token --user <角色帳號>)`（遠端為 PowerShell：`$env:GH_TOKEN=(gh auth token --user <角色帳號>)`，由遠端自己的 gh 取得）。
- 目前只支援 GitHub。GitLab（`glab`）需抽象層、每角色以 `GITLAB_TOKEN`／`GITLAB_HOST` 在單一行程內指定、PR 改稱 MR、sub-issue 為 work item／epic（#91，尚未實作）。

## 給 workflow 的解析結果

workflow 不自己實作角色與帳號規則，只讀 `use/roles.py` 的輸出：

```
python3 -I .herdr-tracks/app/use/roles.py <設定檔> [--ws <ws>]   # 輸出 JSON：roles、chain、accounts、separation_violations、vendor_violations、chain_vendor_violations、same_vendor_override、vendor_warnings、start_args
```

- 結束碼：0 正常、1 有相對角色共用帳號或同廠牌違規（`chain_vendor_violations`，#414；`same_vendor_override` 生效時不算）、2 設定有誤（stdout 為 `{"error": ...}`）。`--ws` 讓角色記錄與同廠牌覆寫的 init 記錄生效。
- 把輸出整份放進 workflow 的 `args.resolved`；`separation_violations` 非空時 workflow 會拒絕執行，連 dry-run 也一樣。
- `start_args` 內的 `{name}` 由 workflow 代入 agent 名稱。
