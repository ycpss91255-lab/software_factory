# 流程與工作規則

## 每項陳述都要有根據（#708）

coordinator、lead 與各角色每次陳述、判斷或決定時，都要附 issue、留言或官方文件連結、`檔案:行號`，或實際執行的指令與輸出。查不到就寫「沒有寫」或「未驗證」，禁止推測。未驗證的內容不得作為決定或合併依據。

送出決策、交接或審查留言前執行 `python3 -I <ws>/.herdr-tracks/app/gates/body_lint.py <模式> <留言檔>`。決策用 `decision`、交接用 `handoff`、審查用 `review`。三種模式都檢查留言寫法與逐項根據。決定與阻擋項目逐項附根據，詳見下方格式。使用 `coordinator.py decide` 時，`--basis` 須含連結、`檔案:行號` 或 issue 編號。

留言中的 JSON 物件只要含 `decisions` 或 `blockers` 欄位，就必須使用交接格式。開頭寫三個反引號緊接小寫 `json`，結尾寫三個反引號。波浪號、四個反引號或缺少 `json` 標記都會被拒絕。每個交接區塊都要逐項檢查，即使欄位不全或後面還有文字。只有文末的完整交接區塊免做段落格式檢查。

辨識段落名稱時，先移除該行的 HTML 標籤，再只保留 Unicode 類別 L 的文字，忽略數字、標點、符號與空白。若結果恰好是「決定」「決策」或「阻擋」，就必須使用一至六個井號加空格的標題，例如 `## 決定` 或 `## 1.1 決定`。底線式標題、`#決定` 和 `> ## 決定` 都要改寫成 `## 決定`。

段落內只接受清單。子標題仍在段落內，直到下一個同級或更高級標題才結束。段落內的「決定：」「決策：」「阻擋：」須另起一項，不能寫在續行。「依據：」「根據：」可接在續行。請把一般文字、表格和引用移到其他段落。段落外的單行「決定：」「阻擋：」也須附根據，引用中的同類欄位亦同。

每項以 `- ` 開頭，續行縮排。續行和緊接的指令輸出可以隔空行，會併入同一項檢查。所有程式碼圍欄都要閉合。輸出區塊首行以 `$ ` 加指令開頭，下一行起貼實際輸出。指令和輸出原文免查推測字眼，也不能替項目標示「未驗證」。其他程式碼照常檢查。

格式範例

~~~~markdown
## 決定
- 退回補測，依據見
  rules.md:12

## 阻擋
- 工作樹仍有未提交的修改

  ```
  $ git status --short
   M demo.py
  ```
~~~~

「應該是」「可能」「推定」「推測」「大概」「或許」「看起來」須在同一項標明「未驗證」。決策留言及交接的 `decisions` 欄禁止這些字眼與未驗證內容。程式只檢查形式，仍須查閱來源確認內容支持陳述。

## 每次修復的順序（#712）

1. 先找出 Root cause，說明原因如何導致現象，附指令與輸出、`檔案:行號` 或連結。
2. 用最小範例重現問題或驗證新做法，記錄指令與輸出。
3. 以同一範例寫紅燈測試，確認失敗原因後才做最小修正，再用原指令驗證。

同一問題第 2 次退回時，先對照兩輪回饋與最小範例重新檢查 Root cause。上報時列出根因與根據，避免逐案補洞。

## 流程判斷只依固定欄位（#929）

流程判斷不得依 agent 或使用者寫的自由文字，只依固定欄位與程式量得到的事實。需要分類時，由產生內容的角色或程式從固定值中選填。

欄位缺少或值不合格時，採取較嚴格的路徑。意思是選擇會停下、退回或上報的結果，不當成通過，也不從說明文字猜測原意。現有例子如下。

- 未通過的檢查項沒填 `severity` 或填了其他值，視為 `major` 並退回（#803，見 `gates.md`）。
- 測試有誤的回報缺少 `needs_decision` 分類，第 1 次即上報（#852，見 `lead.md`）。

例外只有外部工具的輸出，而且沒有結構化結果可用時才比對文字。比對須符合以下條件。

1. 只放在呼叫該工具的地方。
2. 排除傳給工具的參數內容，避免把參數裡的文字當成工具的回應。
3. 附該工具的實際輸出作為測試資料。

寫測試的 tester 與 Standards reviewer 在第一輪就要指出違反本節的做法。同一個比對樣式因漏字第二次被退回時，更換做法，不再增加字詞。`lead_run` 會把這些要求寫進任務文字。

## 一個 workflow 一個 issue

- workflow 的輸入是一個 issue 編號，只負責這個 issue。
- 夠小（單一事件、單一 PR、最小單元 commit）就直接執行。
- 大型 issue：先拆成 parent／sub-issue，每個 sub-issue 各一個 workflow、各一個 PR。判斷標準與例子見 `issue-scope.md`。
- 用詞：一個 issue 開啟的所有 herdr agent（lead、builder、tester、reviewer、researcher，在同一個 `i<n>` tab）合稱「issue team」；herdr 指令只限自己的 issue team（見 `boundaries.md`）。
- 開 issue 由 coordinator 或 admin 處理（政策只對這兩個角色放行 `gh issue create`）。coordinator 必須帶 `--label` 與 `--body-file`，建立前由 `policy_guard.py` 以 `body_lint` 檢查內文，不合格就擋下並列出缺少的項目（#1210）。triage 角色在政策角色裡沒有對應（設定檔的 triage 只是 agent 分配），對應待確認，確認前不放行。builder、lead、tester、test_writer、reviewer、researcher 不開 issue（政策 deny），發現問題在自己的 issue 留言並上報。parent／sub 連結只由 owner 帳號（admin）處理。所有 agent 帳號都不能連結 sub-issue、不能 `gh pr close`／`gh issue close`（關閉由 admin 執行，政策 deny），也不自己下 `gh pr merge`（見「合併規則」）。

連結 sub-issue（owner 帳號，REST）：

```
export GH_TOKEN=$(gh auth token --user <admin 帳號>)   # 只對本行程有效，不改 active 帳號
pid=<parent 編號>; cid=$(GH_TOKEN=$GH_TOKEN gh api repos/<owner>/<repo>/issues/<子編號> --jq .id)
GH_TOKEN=$GH_TOKEN gh api -X POST repos/<owner>/<repo>/issues/$pid/sub_issues -F sub_issue_id=$cid
```

查進度：`gh api repos/<owner>/<repo>/issues/<parent> --jq '.sub_issues_summary'`。

## issue、PR、commit

**產品範圍（#691）**　issue 以維護 skill 文件、腳本、hook 或設定為目標。Test seams 只填產品的公開介面或內容，不得指向測試檔或測試目錄。檢查工具本身是測試時，由寫測試者在紅燈加強檢查，builder 只修被檢查的產品。不得為測試另寫測試。只有使用者明確要求並在 issue 留下「使用者核准：<使用者核准留言連結>」的紀錄，才可開以修改測試工具為目標的 issue。格式與閘門判定見 `issue-scope.md`。

1. **先記錄再做**：先開 issue（或在既有 issue 留言）寫清楚現象與目標，才開始改；先開 issue 再 push。
2. **單一事件**：一個 issue、一個 PR 只處理一件事；順手發現的另開 issue。PR 以 `Closes #n` 引用 issue。
3. **commit 最小單元**：一個行為、一次文件同步、一個清理步驟各一個 commit。commit 訊息語言依下一條，結尾引用 issue，例如 `feat(herdr-tracks): ...（#90）`；不署名。
4. **語言**：commit、PR、issue、留言依 `roles.resolve_all` 的 `language` 撰寫，預設中文（zh-TW）。組織外改用英文需設定 `internal_owners` 與 `external = "en"`（見 `config.md`）。撰寫者送出前對照預檢語言逐項核對，在 issue 交接留言記錄結果。
5. **issue 與 PR 建立**：都必須帶 `--label` 與 `--body-file`（org #70、#703）。`open_pr.py` 依分支類型將 feat、fix、docs 分別對應到 enhancement、bug、documentation。其餘合法分支取對應 issue 的第一個非空標籤，沒有標籤就拒絕建立 PR。
6. **建立後不編輯（#224）**：issue、PR、留言建立後**一律不編輯**。明文禁止：`gh issue edit`／`gh pr edit` 改內文或標題（`--title`、`--body`、`--body-file`）、`gh issue／pr comment` 的 `--edit-last`／`--delete-last`、`gh api` 以 PATCH／PUT／DELETE 改 issues／pulls／comments 的內容（含 graphql 的 update／delete mutation）、編輯或刪除任何留言。寫錯就關閉另開（關閉由 admin 執行，agent 不能 `gh pr close`／`gh issue close`），補充用新的留言。基底不算內容（#231）：`gh pr edit --base <分支>`（或 `-B`）只改目標分支，允許（疊 PR 時上一個合併後把基底改到預設分支用），但不得與 `--title`、`--body` 等內容旗標混用；`gh api` 改 PR 仍禁止。標籤、狀態、指派、里程碑不在此限（`--add-label`、依 `hooks.md` 單一固定格式移除一般標籤的 `--remove-label`、`--add-assignee` 等仍允許，lead 需要）。上報標籤（含舊標籤）不得手動移除。coordinator 使用 `coordinator.py decide` 記錄決定，lead 依決定續跑，由程式移除標籤。強制方式：`policy.default.toml` 的 deny 規則與 `hooks/no_edit_guard.py`（見 `hooks.md`）。

### 程式內不寫功能說明註解（#415）

依 owner 決定（#141，2026-12-07）：程式碼內不寫功能說明註解（含 docstring），說明寫在 commit 訊息。

- 範圍：PR 新增或修改的行；刪除註解不算違規。既有註解已由 #419 清除；全量模式 `python3 -I <ws>/.herdr-tracks/app/gates/no_comment_lint.py --all [--rev <版本>]` 掃描該版本所有追蹤的程式檔（略過符號連結），用於確認全 repo 沒有違規；本 repo 全量掃描為 0，由 `tests/test_no_comment_lint.py::RepoAllModeTest` 檢查（#442）。支援 Python（`.py` 與 shebang 為 python 的檔案）與 shell（`.sh`、`.bash` 與 shebang 為 sh、bash、dash、ksh、zsh 的檔案）；其他語言未涵蓋。
- 違規：`#` 註解（整行或行尾）、docstring 與任何只有字串的運算式敘述、shell 以 `: '…'`、`: <<…`、`: "…"`（不以 `$` 開頭）夾帶說明。字串、heredoc、`$#`、`${#x}`、`a#b` 裡的 `#` 不算。
- 允許清單：第 1 行的 shebang；前兩行的編碼宣告（`# -*- coding: utf-8 -*-`、`# coding: utf-8`、`# vim: set fileencoding=utf-8 :`）；`# noqa`、`# noqa: E402, F401`；`# type: ignore`、`# type: ignore[attr-defined]`；`# pragma: no cover`、`# pragma: no branch`；`# fmt: off`／`on`／`skip`；`# pylint: disable=<名稱>`；`# shellcheck disable=SC1234`（或 `enable=`、`source=<路徑>`、`shell=sh|bash|dash|ksh`）；`# env: <詞彙>`（標明平台或環境限制，詞彙只限 `linux`、`macos`、`windows`、`wsl`、`posix`、`docker`、`ci`、`python>=X.Y`、`bash>=N`，以逗號分隔）。
- 整段註解只能由上述標記組成，可用 `#` 串接（`# noqa: E402  # type: ignore`）；標記後夾帶任何說明文字（`# noqa: E402 載入 handoff`、`# env: 讀設定檔`）即違規。
- 無註解規則由 PR 閘門強制（#415）：`lead_run` 跑的 `gates/pr_gates.py` 有 `no_functional_comments` 閘門，以 `gates/no_comment_lint.py` 檢查 PR diff 的新增行與 head 的檔案內容，取不到程式檔內容或無法解析一律失敗；本機用 `python3 -I <ws>/.herdr-tracks/app/gates/no_comment_lint.py --range origin/agent..HEAD`，Standards reviewer 也跑同一指令並確認標記沒有夾帶說明。

## TDD：先紅後綠（與 #82 規則 4 的例外）

org 的 #82 規則 4 要求測試與實作合在同一個 commit，並在 PR 附「## Red evidence」。herdr-tracks 的 agent 流程刻意不同：

- 每個行為先 commit 會失敗的測試（`test(<scope>): red — ...`），再 commit 讓它通過的最小實作（`feat/fix(<scope>): ...`）。
- 證據寫在各 commit 的訊息本文，PR 描述只放 commit 對照表（#226）。
- 理由：監督者（另一個 agent）能直接用紅 commit 驗證「測試在修正前確實失敗」，不必信任自述。
- 這已是決議規則（#226）：紅綠分開 commit 取代 #82 規則 4，與 repo 根目錄 `AGENTS.md` 一致。
- 新鏈路（#426、#428、#720）：紅燈與測試調整由寫測試的 tester 以必填的 `[forge.accounts] test_writer` 帳號提交，只能改測試檔。只有它能評估後修改或刪除既有測試。builder、reviewer 等其他角色不得修改、刪除或弱化測試。builder 從綠燈開始，認為測試有誤就回報 `tests_wrong`。流程見 `lead.md`「寫測試的 tester 與 builder 從綠燈開始（#426）」。
- 兩段審查（#429，設定了 `final_reviewer` 帳號時）：第一段 code reviewer（Spec、Standards）通過後才由最後把關（`final_review`，全新 agent、與 builder 不同廠牌，除非 init 記錄豁免或依額度換人時沒有不同家可用）看整個 PR 給 pass 或 fixes；fixes 退回 builder 後從第一段重跑；合併閘門要求本 head 兩段都有 pass 紀錄。流程見 `lead.md`「兩段審查（#429）」。

### 紅綠、整理與測試調整 commit（#120、#720）

| 種類 | 主旨 | 限制 |
|---|---|---|
| （RED）紅 | `test(<scope>): red — ...（#n）` | 只加會失敗的測試，先實際看到失敗 |
| 測試調整 | `test(<scope>): premise — ...（#n）` | 由寫測試的 tester 單獨提交，免配對與重播。其他行為變更仍須先紅後綠 |
| （GREEN）綠 | `feat/fix(<scope>): ...（#n）` | 讓測試通過的最小實作 |
| （REFACTOR）整理，可選 | `refactor(<scope>): （REFACTOR）...（#n）` | 不得改變行為，也不得新增或修改測試的斷言（不動任何測試檔），整理前後測試都要是綠的 |

只有 `premise` 的分支同步基底時，PR 閘門會比對雙親合併提交與 Git 自動合併的結果。兩者一致時仍免配對。即使雙方都改過同一個測試檔，合併時額外修改或刪除該檔仍會被拒絕。本機缺少合併提交時，建立快照會中止並指出缺少的 SHA（#720）。

- 不設獨立 refactor 角色：refactor 由 builder 做成可選的 REFACTOR commit；是否需要整理，由 reviewer 的 Standards 面向（code smell 當判斷題）提出，reviewer 不自己改，需要時回給 builder 或另開 issue。
- 大型整理另開 issue，不混在原本的 PR（一個 PR 一個事件）。
- 驗證：`python3 -I <ws>/.herdr-tracks/app/use/refactor_check.py <base>..<head>`（唯讀）檢查 REFACTOR commit 沒有動到測試檔，有違規結束碼 1。
- 為何不另設角色：agent 傾向不自己做 refactor、也容易把 refactor 與行為變更混在一起；多一個角色會增加帳號、issue 與協調成本，而「測試仍綠」的安全網已可由 CI 與 reviewer 驗證。之後若有大型架構整理的需求，再評估獨立角色（輸入為綠色分支、smell 清單與明確範圍，輸出為只含 REFACTOR commit 的 PR，帳號與 builder 不同）。

### Test seams：先約定要測的介面（#121）

issue 開立時先在「## Test seams」欄位約定要測的公開介面，builder 才能開始；範本在 `.agents/skills/tdd-workflow/templates/issue.md`。

- 格式：每個 seam 一行，`介面：<檔案路徑或指令>｜抓得到：…｜抓不到：…`，三個欄位都必填。例：`介面：demo.py｜抓得到：輸入輸出對應、空輸入｜抓不到：效能與並行`。
- 填寫者：admin 或 triage 角色，於開 issue 時填寫。
- 閘門：implement 類 issue 沒有 seam（或欄位不完整）時，workflow 不啟動任何 agent，回傳 `blocked` 與補法（#312：issue 內文不編輯，由 lead 或 admin 追加留言提供同名段落，lead 重跑時併入判定；或關閉後另開）；research issue、標示 `noBehavior` 的 issue 與大型 issue（拆分模式）不適用。
- builder 只測約定的 seam；認為不合適時不自行更改，在 issue 留言，經 admin 同意後才修改。
- Standards reviewer 檢查「測試只用了約定的 seam」。
- 解析工具：`python3 -I <ws>/.herdr-tracks/app/shared/seams.py < issue內文`（輸出 JSON，缺漏結束碼 1）。

### 測試範圍（#59、#295、#594、#696）

開發時，寫測試的 tester 與 builder 只跑 `test --changed`。以 `git diff --name-only origin/<基底>...HEAD` 從上游分支的 merge-base 找出變更，加上未提交的修改，逐檔驗證本 issue 修改的測試與相關測試。使用 unittest 時執行 `python3 -I -m unittest discover -s <測試目錄> -p <檔名> -q`。設定 `[remote_test]` 時改用 `python3 -I <ws>/.herdr-tracks/app/use/role_remote.py --file <測試檔> [-k <名稱>]` 在遠端執行，結束碼 75 表示可重試，commit 記錄的測試指令格式不變（#1227）。審查時沿用 `accept.py --replay` 重現紅綠，範圍限於紅 commit 修改的測試。

合併前，每個 PR head 只跑一次完整測試。依以下順序選擇執行者。

1. 有 CI 的 repo 在設定檔 `[forge]` 填入 `full_suite_ci_check = "full-suite"`。任何非空名稱都會啟用 CI 模式，所有角色只跑相關測試。由 CI 在 PR head 寫入 GitHub commit status，context 固定為 `full-suite`。建立者預設為 `github-actions[bot]`，其他 CI 請設定 `full_suite_ci_account`。
2. 未指定 CI 時，兩階段審查由最後把關者負責，單階段由驗收 tester 負責。最終驗證者使用任務指定的 `python3 -I <ws>/.herdr-tracks/app/use/full_suite.py --pr <編號> --head <完整 SHA> --worktree <工作樹> --config <設定檔>`。腳本使用該角色的 `GH_TOKEN`，需要讀取 PR 和讀寫提交狀態的權限。腳本核對 PR head 與乾淨工作樹，沿用同一建立者在相同 head 的最新成功結果，否則執行 `[forge] full_suite_command`（預設 `python3 -I -m unittest discover -s tests`），再次核對 head 後寫入結果。

合併前以 PR head 的 commit status 清單依建立者與固定 context 篩選，只採計最新一筆。必須為 `success`，描述格式為 `test --all (exit 0) tests=4250`，其中測試數換成實跑的正整數。查詢失敗、沒有符合的狀態、尚在執行或測試失敗均不得合併。留言、Check Run 與其他帳號的狀態均不能代替這筆紀錄。head 改變後須重新驗證。

所有角色都不得用 `-W` 或 `PYTHONWARNINGS` 隱藏警告。過濾測試輸出時，執行者在同一次呼叫中先設 `set -o pipefail`，再執行測試管線。直接核對該次呼叫回傳的結束碼，並在 commit 證據或交接留言記錄完整指令與結束碼。

### 完成前的本機測試與紅綠證據（#118、#226）

builder 宣告完成前，必須在本機實際跑過全部相關測試。TDD 證據一律記錄在 **commit 訊息本文**，reviewer 與 tester 能直接驗證，不必相信自述；`gates/pr_gates.py` 以 SHA 串成的鏈核對。範本在 `.agents/skills/tdd-workflow/templates/commit-red.txt`、`commit-green.txt`、`commit-refactor.txt`（`git config commit.template <檔>` 或 `git commit -t <檔>`），格式檢查是 `gates/commit_lint.py`，`.agents/skills/tdd-workflow/templates/commit-msg.sh` 可作 commit-msg hook。

| 種類 | 主旨 | 本文必填 |
|---|---|---|
| 測試調整 | `test(<範圍>): premise — <調整>（#n）` | 以「原因：」說明修改或刪除的理由，不帶 `Red:` 或 `Green:` |
| 紅 | `test(<範圍>): red — <行為>（#n）` | 執行的指令、失敗輸出摘要（已遮蔽）、**為何因預期的原因失敗**（避免「錯因的紅」）、對應 seam；指令要能由 `accept.py --replay` 重跑，摘要列出失敗的測試名稱（#664）；指令從 repo 根目錄執行，每條都要找得到該 commit 修改的測試檔，unittest、pytest、go test 與 Bats 都適用（可用 `cd <目錄> &&` 開頭），否則 `commit_tdd.py` 與 `commit_lint.py --range` 擋下並列出正確寫法（#798）；Bats 名稱須與暫存測試檔裡的名稱完全相同，名稱後不加附註，否則 `commit_tdd.py` 拒絕並列出可用名稱（#1182）；系統測試的指令寫 `just test system`，另以「測試檔：」段列出 `test/bats/system/` 下的檔案，重跑時以 `[test] command` 逐檔執行，每個檔案都要有摘要列出的失敗（#1029） |
| 綠 | `feat／fix(<範圍>): <行為>（#n）` | 同一指令通過的輸出，以及 `Red: <紅 commit SHA>`；同一實作讓多個紅燈通過時可寫多行 `Red:`（一行一個，#555） |
| 整理（可選） | `refactor(<範圍>): （REFACTOR）<整理>（#n）` | 整理前後測試皆綠的指令與結果、確認未改行為與未動測試檔，以及 `Green: <綠 commit SHA>` |

- pr_gates 核對：每個紅 commit 至少被一個綠 commit 的 `Red:` 行引用；綠 commit 的每一行 `Red:` 都要指向此 PR 歷史中、位於它之前的紅 commit，任何一行不合格即失敗，沒有 `Red:` 的綠 commit 也失敗（#555）；描述中的 SHA 都存在、對照表涵蓋所有紅綠整理 commit、REFACTOR 沒動測試檔。
- 紅燈若靠修改程式或 fixture 製造，在紅 commit 本文附 `diff` 證明修改確實生效；輸出先遮蔽 secret 與個資（`<REDACTED>`、`<user>`、`<host>`）。
- 每個行為都要有紅綠證據。新鏈路（#426）依 #141 的分工取代 #9 的垂直切片順序。寫測試的 tester 先確認失敗原因並集中提交紅燈，builder 再寫剛好讓測試通過的程式碼，綠燈後才重構。同一實作若讓多個紅燈通過，以一個綠 commit 帶多行 `Red:` 如實對應，不為了配對拆出空的綠 commit（#555）。
- 只改文件或註解、沒有行為變更：不需要紅綠證據，但仍要在本機跑相關檢查並回報。
- **PR 描述**在建立時一次寫好（範本 `.agents/skills/tdd-workflow/templates/pr.md`）：`Closes #n` 與單一事件說明、commit 對照表、Test seams、未涵蓋、檢查結果一行；不重貼測試輸出。**建立後不得編輯**（見「建立後不編輯」）。
- **之後的補充一律用留言**：tester 在拋棄式 worktree 檢出紅 SHA 確認失敗、再檢出綠 SHA 確認通過；Spec／Standards reviewer 的結論；退回修正新增的 commit 對照。
- lead 驗收：builder 的回報必須帶 `evidence` 欄位（`local_tests`、`behavior_change`、`red`、`green`、`red_reason`、`pairs`）。缺項時 workflow 判定未完成（回傳 `incomplete`），不進入 Review。

### reviewer 的兩個面向與測試品質檢查（#119）

reviewer 分成兩個面向，各用**全新的 context**（各自獨立的 agent），結果分開回報，不合併、不排序：

| 面向 | 看什麼 | 必答檢查項（`checks`，是／否加一句理由） |
|---|---|---|
| Spec（issue 的每個視角各一個） | 實作是否符合 issue 需求與驗收標準 | `requirements_met`、`evidence_verified`（自己重跑紅 commit 確認它會失敗，不看自述；改到行為的 PR 在此項附 `rerun`，`red`、`green` 各填 `command`、`exit_code`（紅非 0、綠為 0）、`output` 輸出摘要，缺則由 `lead_run` 轉為 major，#315）、`single_event` |
| Standards（固定一個） | repo 規範與慣例、測試與程式碼品質；以 code smell 清單當判斷題，repo 規範優先 | `seam_only`（只透過約定的公開介面）、`no_internal_mock`（不 mock 自己的模組，只在系統邊界 mock）、`independent_expected`（期望值來自獨立來源、非同義反覆）、`red_reason_match`（紅燈原因吻合）、`slice_pairs`（一個行為一組紅綠 commit；新鏈路可一個綠 commit 帶多行 `Red:`，#555） |

- 驗收 tester 的必答檢查項是 `probe`，附 `probes` 逐次列出反例的 `command`、`exit_code`、`output`。反例經 `tools/probe.py` 執行，沒有執行結果的驗收不得通過，結束碼 `124`（逾時）與 `125`（沒有執行）不算結果（#1223，見 `verify.md`）。
- **每一輪都是全新 agent（#247）：** reviewer（Spec、Standards 各一）與 tester 在每一輪 review（含退回修正後的下一輪）都由 lead 先關閉上一輪的、再啟動全新 agent（新 session，不帶上一輪對話），builder 沿用同一個 agent。由 `lead_run` 的 `round_restart` 程式強制，輪次與 agent 識別不得與上一輪相同；細節見 `lead.md`「每輪重啟（#247）」。
- 未通過的檢查項由 workflow 依 `severity` 轉成意見（沒填視為 major），`blocker`、`major` 進入 Fix 由 builder 修正，`minor` 與已豁免的項目列為建議（#803，見 `gates.md`）；缺必填檢查項時 workflow 回傳 `reviewIncomplete`，不進入 Fix。
- refactor 需求只提出，不由 reviewer 自己改。

## 命名與 herdr 配置

- init 在 herdr space 之後詢問工作區代號，寫入 `workspace_code`。代號只接受 1 至 5 個小寫英文字母或數字，可用數字開頭。預設移除工作區目錄名稱的 `_ws` 後綴，轉小寫，去除非英數字元後取前五字。例如 `3-d_ws` 取 `3d`。若其他工作區已用該代號，請另選一個。
- coordinator 以 `<代號>-coordinator` 啟動，例如 `claude -n sf-coordinator`。issue team 用 `<代號>-i<issue>-<角色>`，角色為 `lead`、`test-writer`、`builder`、`tester`、`review-spec`、`review-standards`、`review-final`、`research`。第二輪起加 `-r<輪次>`，例如 `sf-i680-review-spec-r2`。完整名稱超過 32 字即拒絕，五位數 issue 若要跑到第十輪，代號最多四字。
- 每個工作區在設定的 space 各建 `i<issue>` 分頁。派工前核對 coordinator 的 pane，團隊一律由 `team_layout.ensure_slot` 建立 pane。標籤跟隨 agent 名稱，重整版面與啟動階段時修正並記入 layout log。清理、核准、版面與掃除依建立時寫入 `<ws>/.box/team-<n>.layout.json` 的 `tab_id` 和 `slots` 內的 pane ID 操作。名稱只供顯示與唯一性檢查。缺少位置表時不依同名對象送按鍵或關閉，共用分頁保留未登記的 pane。
- 可在工作區執行 `python3 -I .herdr-tracks/app/use/name_conflicts.py --ws . --issue 680 --round 2 --writers 2` 預查。dispatch 和 lead_run 啟動前也會列出名稱，核對所有 space 的 agent 與同一 space 的 pane 標籤。若衝突或無法核對，結束碼為 8，請先處理列出的名稱與 space 再重試。

## 角色分工（預設）

各角色的職責與界線以下表為準，其他文件引用本表（#1149）。指令細節見 `boundaries.md`，決策權限見 `decisions.md`。派工 sub agent 由主 session 啟動，做法見 `coordinator.md`「派工 sub agent」（#1152）。admin 是 owner 帳號，不是 agent 角色。

lead 派出的各角色都不自行發布留言與 review，由 lead 排入佇列送出。除 researcher 外，各角色只填結果檔欄位，留言檔的內容由程式產生（#856，欄位見[交接格式](handoff.md)）。其他段落要求這些角色留言或寫入留言檔時，也依此方式。

| 角色 | 負責什麼 | 可以做什麼 | 不可以做什麼 | 範圍外的事交給誰 |
| --- | --- | --- | --- | --- |
| 主 session（coordinator） | 與使用者對話、啟動派工 sub agent、轉達決定、回報結果 | 派工時讀取 issue 內文與留言，確認單一事件、相依關係與預估改動檔案；讀取上報留言，依 contract 批准、拒絕或退回；以合格內文開 issue | 派工以外不讀 issue 內文；不讀 PR diff；不實作、測試或審查；不開 PR、不合併、不關閉 issue 或 PR；不自行變更範圍或 seam | 單一 issue 的實作、測試、審查與合併交給 lead；查根因、長時間指令與批次 gh 操作交給背景程序或 subagent；PR 合併後由 `lead_run` 關閉 issue，其餘關閉交給 admin；變更範圍、seam 與不可逆操作交給使用者決定 |
| 派工 sub agent | 派工、確認單一事件、拆分 issue、處理 lead 的上報 | 派工時讀取 issue 內文與留言；執行派工與監看指令 | 不直接詢問使用者；不處理單一 issue 內的判斷、實作與審查 | 需要使用者決定的事整理成一則問題交給主 session；單一 issue 內的事交給 lead |
| lead | 單一 issue 從開工到合併與收尾 | 驅動 issue team、核對閘門、批准或拒絕單次指令、退回修正、經 `lead_run` 將各角色的交接與 review 排入佇列送出並合併 | 不自己下 `gh pr merge`；不開 PR、不撰寫 review、不開關 issue；不修改測試；不決定範圍或 seam 變更、跳過與破壞性操作 | 實作交給 builder；測試交給寫測試的 tester；拆分 issue、需要使用者決定或無法排除的阻礙以既有標籤上報，由派工 sub agent 處理 |
| 寫測試的 tester | 確認失敗原因、提交紅燈 | 修改測試檔、評估後修改或刪除既有測試、以 `commit_tdd.py` 提交紅燈與測試調整 | 不修改測試以外的檔案；不推送、不開 PR、不合併、不開關 issue | 實作交給 builder；seam 或需求有疑問交給 lead |
| builder | 實作綠燈、整理、開 PR、依退回修正 | 在自己的 worktree 修改產品檔案、提交綠燈與整理、合併 base、推送自己的 feature 分支、開 PR | 不修改、刪除或弱化測試；不送 review、不合併 PR、不開關 issue、不 force push | 測試有誤回報 `tests_wrong`，由 lead 交給寫測試的 tester；其他交給 lead |
| 驗收 tester | 重播紅綠、驗證結果 | 以 `accept.py --replay` 重跑紅綠、以 `probe.py` 執行反例、寫入本機留言檔與結果檔；無 CI 且單階段審查時執行完整測試 | 不修改程式與測試、不 commit；不自行發布留言與 review；不開 PR、不合併、不開關 issue | 留言由 lead 排入佇列送出；發現的問題與其他事項交給 lead |
| Spec reviewer | 核對需求、驗收標準與紅綠證據 | 讀取 issue 與 PR、以 `accept.py --replay` 重跑紅綠、將審查內容寫入本機留言檔與結果檔 | 不修改程式與測試、不 commit；不自行發布留言與 review；不開 PR、不合併、不開關 issue；不自行放行 | review 由 lead 排入佇列送出；發現的問題與其他事項交給 lead |
| Standards reviewer | 檢查規範、提交歷史、測試與程式碼品質 | 讀取 issue 與 PR、以 `accept.py --replay` 重跑紅綠、將審查內容寫入本機留言檔與結果檔 | 不修改程式與測試、不 commit；不自行發布留言與 review；不開 PR、不合併、不開關 issue；不自行整理程式 | review 由 lead 排入佇列送出；整理需求、發現的問題與其他事項交給 lead |
| 最後把關 | 第一階段通過後審查整份 PR | 讀取第一階段與驗收結果、以 `accept.py --replay` 重跑紅綠、判定 `pass` 或 `fixes`、將審查內容寫入本機留言檔與結果檔；無 CI 時執行完整測試 | 不修改程式與測試、不 commit；不自行發布留言與 review；不開 PR、不合併、不開關 issue | review 由 lead 排入佇列送出；需修正的項目與其他事項交給 lead |
| researcher | 查證資料、回報研究結果 | 讀取資料、將研究結果寫入本機留言檔與結果檔 | 不修改其他檔案、不 commit；不自行發布留言與 review；不開 PR、不合併、不開關 issue | 留言由 lead 排入佇列送出；需要實作或決定的事交給 lead |

下表列出溝通對象、agent 名稱與帳號，以工作區代號 `sf` 和 issue #680 為例。帳號欄位位於 `[forge.accounts]`。

| 角色 | 溝通對象 | agent 名稱 | 帳號欄位 |
| --- | --- | --- | --- |
| coordinator | 使用者、各 lead | `sf-coordinator` | `lead`（讀取 GitHub） |
| lead | coordinator、issue team | `sf-i680-lead` | `lead` |
| 寫測試的 tester | lead | `<代號>-i<issue>-test-writer` | `test_writer` |
| builder | lead | `sf-i680-builder` | `builder` |
| 驗收 tester | lead | `sf-i680-tester` | `acceptance`（未設定時用 `tester`） |
| Spec reviewer | lead | `sf-i680-review-spec` | `reviewer` |
| Standards reviewer | lead | `sf-i680-review-standards` | `reviewer` |
| 最後把關 | lead | `sf-i680-review-final` | `final_reviewer` |
| researcher | lead | `sf-i680-research` | `researcher` |

- 研究類 issue 由 lead 派 researcher 查證，結果貼回 issue。
- 實作類 issue 由 lead 在工作區根目錄啟動流程。寫測試的 tester 先提交紅燈，builder 在 `<name>_ws/worktree/<issue>/<slug>` 提交綠燈並開 PR。若測試有誤，由 lead 退回原作者處理。
- review：每個視角一個 reviewer，同時檢查 TDD 與 commit 是否乾淨。依派工分工，reviewer 只把審查內容填入結果檔欄位，不寫 `<box>/<agent>.<hash>.comment.md`，也不自行發布。程式產生留言並排入佇列，程式確認 PR head 等於審查對象後，以該 reviewer 的帳號送出，不符就不送。
- review 的工具權限：政策只放行 reviewer 執行固定入口 `python3 -I <ws>/.herdr-tracks/app/use/post_review.py --pr <n> --head <審查對象的 40 位 SHA> --body-file <留言檔>`，這不代表派工授權 reviewer 自行發布。該入口先確認 PR head 等於 `--head`，相符才以 `gh pr review --comment --body-file <留言檔>` 送出並印出 review 網址，不符就拒絕（結束碼 2，#558）。行內 `--body`／`-b` 政策拒絕（#530）；reviewer 把 `gh pr review` 與其他指令串成複合指令（`&&`、`||`、`;`、換行、管線、`sh -c`）政策拒絕（#558）；admin 以外的角色直接執行 `gh pr review`（任何旗標、單段或複合）一律拒絕，理由指向 `post_review.py`（#615）。
- 開 PR：builder 以固定入口 `python3 -I <ws>/.herdr-tracks/app/use/open_pr.py --config <設定檔> --worktree <worktree> --title-file <ws>/.box/i<n>-pr-title.txt --body-file <描述檔>` 開 PR，描述檔為 `<ws>/.box/i<n>-pr-body.md`：它先跑 `body_lint pr`，repo 與 base 取自設定檔、head 取自 worktree 的 HEAD 分支，建立後印出 PR 網址；已有開啟中的 PR 只回報網址不重開。builder 把 `gh pr create` 與其他指令串成複合指令政策拒絕（#563）。
- 驗收 tester 與 Spec、Standards reviewer 同輪驗證。採兩階段審查時，第一階段通過後再派最後把關。遇到 blocker／major，由 lead 退回修正，修正後重新驗收與審查。
- 明顯不可行就把原因記在 issue 並停止。

## 帳號

- 每個 gh 呼叫以 `GH_TOKEN=$(gh auth token --user <帳號>)` 在該行程內指定；絕不 `gh auth switch`／`gh auth login`、不改 git 全域設定。
- token 不寫進任何檔案、不傳到遠端機器。
- 提交身分沿用角色的 noreply 設定，禁止用 `git -c user.*` 改身分。builder 透過 `commit_tdd.py` 提交（見 `boundaries.md`）。
- builder 的 commit 只用固定參數的腳本（#303）：先 `git add <paths>`，用 CLI 內建的編輯功能（codex 為 `apply_patch`）把訊息寫進 `<ws>/.box` 的檔案，再執行

```
python3 -I <ws>/.herdr-tracks/app/use/commit_tdd.py --worktree <worktree> --message-file <ws>/.box/<檔名>
```

  訊息先過 `commit_lint`，身分固定為 pane 預設的 noreply 信箱，不帶 `--amend`、`--no-verify`、`-a`；builder 直接 `git commit` 一律被政策拒絕。改檔不用 `sed -i`、`perl -i` 或 `>`、`tee` 改寫，測試記錄只寫到 `<ws>/.box`（不寫 `/tmp`）。
- builder 推送自己的 feature 分支只用固定參數的腳本（#295）：

```
python3 -I <ws>/.herdr-tracks/app/use/push_branch.py --config <設定檔> --worktree <worktree>
```

  分支取自 worktree 的 HEAD，只推 `(feat|fix|docs|chore|test|refactor)/<n>-<slug>`，拒絕 `agent`、`main` 與預設分支；一律明確 refspec，不 force、不刪除、不 `--mirror／--all／--tags`；origin 必須是設定檔 `[forge]` 的 https repo。帳號取自設定檔 `[forge.accounts] builder`，token 只放在 git 子行程的環境變數（行程內 credential helper 讀取），不寫檔、不印出、不改全域設定、不 `gh auth switch`。builder 直接 `git push`、自己拼 credential helper（`-c credential.*`、`--config-env`、`GIT_CONFIG_*`、`GIT_ASKPASS`、`git config credential.*`）一律被政策拒絕。

### 權限與不使用 fork（#112，依 #53）

- 最低權限：admin≥MAINTAIN（連結 sub-issue、合併）；builder=WRITE（直接推 feature branch 到主 repo 的 `origin`、開 PR，**不使用 fork**）；lead≥WRITE（issue lead 專用帳號，須與 builder、reviewer 不同）；reviewer、tester、researcher≥TRIAGE（管理 issue 與 sub-issue、留言、review）。無 CI 時，寫入 `full-suite` 的帳號至少須具 WRITE，`min_permission` 只能提高此門檻。兩階段由 `final_reviewer` 寫入，單階段由 `acceptance` 寫入，舊流程使用 `tester`。
- agent 帳號（admin 以外）不得為 admin、不得在 ruleset 的 bypass 名單；builder 有寫入權，所以 `main` 必須有 ruleset（需 PR、禁直接 push 與 force push）。預檢會檢查，細節見 `preflight.md`。
- 與 seggpt 原做法不同：seggpt 讓 agent 只有 pull、推到自己的 fork 再開 PR；本工具依 #53 不用 fork（fork 的 PR 會被當外部 PR，受 #83 限制）。
- 與 #53 的 `GH_CONFIG_DIR` 建議的關係：#53 建議 agent 用獨立 `GH_CONFIG_DIR`（裡面只有 agent 帳號的 token），讓 agent 沒有可切換到高權限帳號的路徑；本工具的 #99 規則是「每個 gh 呼叫都帶明確帳號」，兩者互補：#99 保證手動切換 active 帳號不會影響工作中的 agent，`GH_CONFIG_DIR` 則進一步限制 agent 能取得哪些 token。後者只是慣例層級的隔離（同一個作業系統使用者仍讀得到其他設定檔），目前不強制，要啟用就在 agent 的 pane 啟動前設定該變數。

## 合併規則（#96）

- 只允許 merge commit；不 squash、不 rebase。合併只有兩個入口：**admin** 以 `gh pr merge --merge`，與 **`lead_run`**（`use/lead_io.py` 在閘門與審查通過後由程式呼叫 `gh pr merge --merge`，不經 agent 的 Bash）。
- agent 不自己下 gh pr merge：政策 `policy.default.toml` 只對 `admin` 放行該指令，含 lead 在內的所有 agent 角色一律 deny（含 `gh api` 的 `/merge`、graphql `mergePullRequest`、`--auto`），理由訊息指向 lead_run。lead 透過 `lead_run.py` 完成合併。
- 不直接修改 `main`（或設定的 base 分支）：所有變更先有 issue，再以 feature branch 開 PR；PR 引用 issue（`Closes #n`），描述放 commit 對照表，紅綠證據在 commit 訊息。
- 預檢會唯讀檢查 repo 的合併方式設定與 base 分支保護，不符就列出補法，由 owner 決定是否調整；工具本身不修改 repo 設定。
- 空 repo 的起步：`main` 無法經 PR 建立，由 owner 放一個空的初始 commit 作為唯一一次例外，之後一律走 PR。
- workflow 的共同規則已寫入上述限制，dry-run 計畫中每個任務都會帶上。
