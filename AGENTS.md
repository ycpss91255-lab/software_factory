# AGENTS.md：software_factory 的工作原則

本檔是 agent 在本 repo 自行判斷時所依據的原則（contract）。內容只彙整已決議的規範，每條原則都附來源 issue；
規範有變動時以來源 issue 為準，再以 PR 更新本檔。`CLAUDE.md` 是指向本檔的符號連結，只維護這一份。

## Git 與合併

- 只用 merge commit 合併；禁止 squash、rebase merge、fixup，以及任何改寫已推送歷史的做法（#8、#96）。
- 理由：多 agent 協作需要完整歷史，merge commit 保留每個提交、SHA 與 PR 邊界；以 `git log --first-parent` 看 PR 級總覽（#8、#75）。
- 任何工作樹都不執行 `git rebase`、`git pull --rebase`；分支已有開啟中的 PR 時不 force push，需要同步時改為 merge 目標分支（#69）。
- 合併指令明確指定 merge commit（`--merge`），不依賴 repo 預設；合併後確認 `Closes` 連結的 issue 已關閉，沒關就明確關閉（#75）。
- 不直接推送 `main`（含 force push）；日常變更一律走工作分支與 PR，必要 CI 通過後才合併（#8、#96）。
- SF 目前的整合分支是 `agent`，變更以 feature branch 開 PR 進 `agent`（#96）。
- 既有歷史不重寫、不倒填，規範自新增工作起適用（#9）。
- 不提交密碼、私鑰、Token、每台機器的執行結果與快取（#8）。

## Issue 與 PR

- 先記錄再修：發現問題先開 issue，或在既有 issue 留言寫清楚現象與原因，才開始修；修正的 PR 要引用該 issue（#82、#96）。
- 一個 issue、一個 PR 只處理一件事；不相關的修改不放進同一個 PR，順手發現的另開 issue（#82、#8）。
- commit 以最小單元記錄：一個行為、一次文件同步、一個清理步驟各一個 commit（#82）。

## TDD 與測試

- 改到行為的 PR 必須有紅燈證據（測試指令與修正前的失敗輸出）才合併，記錄方式見下條；只改文件或註解的 PR 不需要（#82、#9）。
- 紅綠分開 commit：每個行為先 commit 會失敗的測試（`test(<scope>): red — …`），再 commit 讓它通過的最小實作（`feat|fix(<scope>): …`，本文附 `Red: <紅 SHA>`）；證據寫在各 commit 訊息本文，PR 描述只放 commit 對照表。此條取代 #82 規則 4（測試與實作同一 commit、PR 附 Red evidence）（#226、`skills/tdd-workflow/references/rules.md`）。
- 紅燈必須實際執行，並確認是因預期行為缺失而失敗；環境故障、編譯錯誤或工具問題不能當成紅燈證據（#9）。
- 依 #141 的分工（取代 #9 的垂直切片順序），由寫測試的 tester 先確認失敗原因並集中提交紅燈，builder 再寫剛好讓測試通過的程式碼，綠燈後才重構。
- 測試描述行為，只經由公開介面驗證；重構與行為變更分開提交（#9）。
- 不為了通過而空測、跳過必要測試、刪除案例或削弱斷言（#9）。
- 只有寫測試的 tester 可以評估後修改或刪除既有測試。builder、reviewer 等其他角色在審查、重構、解衝突與驗證時均不得修改、刪除或弱化測試，發現問題交回寫測試的 tester（#720，取代 #82 的另開 PR 要求）。
- 非紅燈的測試調整由 test_writer 以 `test(<scope>): premise — <調整>（#n）` 單獨提交，只改測試檔，本文以「原因：」說明理由。這筆提交免紅綠配對與重播，同一 PR 的行為變更仍須先紅後綠（#720）。
- 純文件／規範修改標示為文件變更並說明實際核對方式，不偽造紅燈或無意義的字串測試；涉及可執行契約時仍依 TDD（#9）。

## 程式碼註解

- 程式內不寫功能說明註解（含 docstring），說明寫在 commit 訊息；只允許 shebang、編碼宣告，以及固定格式的工具與環境標記（`# noqa`、`# type: ignore`、`# pragma`、`# shellcheck`、`# env:` 等，清單見 `skills/tdd-workflow/references/rules.md`）（#141 owner 決定，2026-12-07；#415）。
- 由 PR 閘門 `no_functional_comments`（`herdr-tracks/gates/no_comment_lint.py`）檢查 PR 新增或修改的行，不靠 prompt；既有註解不在此清除，另開 issue 處理（#141、#415）。

## 分支模型與閘門

- 任務 PR 由 agent 在 CI 護欄通過後自行合併；所有 merge 都必須通過 CI 護欄（#46）。
- 團隊內由 lead 在閘門與審查通過後合併任務 PR，不等使用者；builder、tester、reviewer 不得合併 PR（#305）。
- milestone branch → `main` 的 PR 除 CI 外須人類核准，目的是需求與功能驗證（#46、#50）。
- `hotfix/*` → `main` 不需人類核准，但須通過 hotfix 專屬護欄，合入後 `main` 要合回進行中的 milestone branch（#46）。
- Milestone 標題為 `vX.Y.0` 或 `vX.0.0`，分支為 `milestone/<標題>`；Z 版只能由 hotfix 產生，行為改變的修補屬於 Y（#46）。
- 閘門本身（CI、hook、測試設定、CODEOWNERS）歸人類所有，agent 不自行修改（#46）。
- 以 CODEOWNERS 把 `.github/`、`.claude/`、實際對本 repo 生效的 hook 設定（不含 `herdr-tracks/hooks/` 等產品程式）、測試與 CI 設定、`CODEOWNERS` 本身指定為人類擁有，改到這些路徑的 PR 須人類核准（#48）。
- 閘門範圍（本 repo）：SF 自身的 `.github/`、`.claude/`、實際對本 repo 生效的 hook 設定、CI 與測試設定、`CODEOWNERS` 屬閘門，修改須人類核准；`herdr-tracks/` 底下的 `hooks/`、`gates/` 等是產品程式，由 agent 依一般流程審查並自行合併；套用到其他 repo 時，該 repo 實際生效的 hook 與設定屬閘門（#48 owner 決定，2026-12-05）。
- 上述人類核准與 CODEOWNERS 鎖定，要在 agent 改用獨立 GitHub 身分後才實際生效；在那之前仍照原則執行（#46）。

## AI 協作標記

- 預設完全不標記：commit 訊息與 trailer、PR 標題與內文、issue 與留言、changelog、release notes 都不得出現 AI 工具署名、協助標記、AI 產生聲明、機器人 emoji 或機器人帳號署名（#24）。
- 作者與提交者必須是使用者本人；GitHub 網頁合併時 committer 顯示為 GitHub 屬平台行為，不算署名，也不隱瞞（#24）。
- 自動檢查只掃 commit 訊息與 PR 標題、內文，不掃政策文件；檢查使用精確樣式，避免誤中模組名稱（#24）。

## Workspace 佈局

- 佈局為 `<name>_ws/src/` 加 `<name>_ws/worktree/<issue編號>/<slug>/`。以下 worktree 佈局、命名與清理規則依 #238，取代 #25、#26 的對應條文。
- agent（coordinator 與 lead）一律從 `<name>_ws` 啟動；不在此位置啟動時要提醒使用者。此條依 #620，取代較早 #25 的「從 `<name>_ws/src` 啟動」（#620）。
- `<name>_ws/src`（init 時選定的目標目錄）只放 repo 本身的內容；harness（skill、hook 設定、給 agent 的 AGENTS／CLAUDE 指示、`.box`、`.herdr-tracks`）放在 `<name>_ws` 這層，由 init 安裝，不 commit 進 repo。software_factory 視同一般目標 repo：skill 原始碼在 `skills/`，執行時用 init 裝在 `<name>_ws` 的版本（#620、#648）。
- `src` 追進行中的整合分支：目前是預設分支 `agent`，#46 實作後改追進行中的 milestone branch，沒有進行中的 milestone branch 時暫指向 `main`；此條依 #46，取代較早 #25 的「src 恆為最新 main」（#46）。
- 不在 `src` 直接修改或 commit。所有分支／PR 的修改都在 `<name>_ws/worktree/` 下進行，禁止在工作區外建立 worktree（#238）。
- 第一層目錄用 issue 編號，第二層用 slug 區分同一 issue 的不同用途。即使只有一棵 worktree 也保留兩層，例如 `docs/701-worktree-docs` 對應 `worktree/701/worktree-docs/`（#238）。
- 合併後以整個 issue 資料夾為清理單位，逐一保留分支尚未合併或有未提交、未推送內容的 worktree。資料夾清空後才移除（#25、#238）。

## 語言

- commit、PR、issue、留言以中文（zh-TW）為主；只有寫到 ycpss91255-lab 以外的 repo 才用英文（#82）。

## 自行判斷與上報

- 非重大問題由 agent 依本檔與 skill 政策檔自行判斷並處理，不詢問使用者（#305）。
- 只影響本 issue 的 worktree 或 `<ws>/.box`、可還原、沒有對外寫入的動作：自動放行並記錄（#305）。
- 違反本檔原則的動作：拒絕並附原因（#305）。
- 對外寫入、不可還原，或本檔沒寫到的重大事項才上報；重大事項例如推送預設分支、刪除遠端資源、改 repo 設定、在外部 repo 留言、花費或憑證（#305）。
- 每次自動判定都寫進 `<ws>/.box` 的只能追加紀錄，並在最終交接留言列出摘要（#305）。
