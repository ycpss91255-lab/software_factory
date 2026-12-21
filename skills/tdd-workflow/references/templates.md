# issue 與 PR 模板（#228）

模板是 herdr-tracks skill 的交付物：來源放在 `.agents/skills/tdd-workflow/templates/`，由 init 在**目標 repo** 建立；不直接放在 software_factory 或 org 的 `.github`。

## 來源檔

| 檔案 | 用途 |
|---|---|
| `.agents/skills/tdd-workflow-init/templates/github/ISSUE_TEMPLATE/01-feature.yml`、`02-bug.yml`、`03-research.yml` | 網頁用的 YAML issue forms；欄位對應 `issue.md`：任務目標、內容、Test seams、驗收標準、相關，**feature、bug 表單的五個都是必填 textarea；research 表單的 Test seams 免填**（`required: false`，其餘四個仍必填） |
| `.agents/skills/tdd-workflow-init/templates/github/ISSUE_TEMPLATE/config.yml` | `blank_issues_enabled: false`，不允許空白 issue |
| `.agents/skills/tdd-workflow-init/templates/github/pull_request_template.md` | PR 描述範本（與 `pr.md` 相同）：事件、Commit 對照表、Test seams、未涵蓋、檢查結果 |
| `.agents/skills/tdd-workflow/templates/issue.md`、`pr.md` | 給 `--body-file` 用的 markdown 版（`##` 標題），也是 `body_lint.py` 失敗時印出的範例 |
| `.agents/skills/tdd-workflow/templates/commit-red.txt`、`commit-green.txt`、`commit-refactor.txt`、`commit-msg.sh` | commit 範本與 commit-msg hook 範本（#226） |

`commit-msg.sh` 檢查 commit 訊息格式，有錯誤時結束碼 1，commit 會被中止。安裝由使用者自己做：把 `<ws>` 換成工作區的實際路徑，複製為 `.git/hooks/commit-msg` 並 `chmod +x`；也可用 `git config core.hooksPath` 指到放有本檔（檔名 `commit-msg`）的目錄。

## 建立前的格式檢查：`gates/body_lint.py`

issue forms 只作用於網頁介面；`gh issue create --body-file` 與 `gh pr create --body-file` 不會套用任何範本（見下方實測），所以要在建立前自己檢查：

- `python3 -I <ws>/.herdr-tracks/app/gates/body_lint.py issue <body 檔> [--kind feature|bug|research] [--labels <標籤,…>]`
- 修復分支 `fix/` 開單用 `--kind bug`，有標籤時帶上 `--labels`。修復分支或標有 `bug` 的 issue 必填 `## Root cause` 與 `## 最小範例`，每段各附指令輸出區塊、`檔案:行號` 或連結。網頁表單在「內容」說明後加入這兩段（#712）。
- 標題寫在圍欄外。指令區塊用 `$ ` 開頭，下一行列出實際輸出。檔案行號使用含副檔名或路徑的 ASCII 檔名，例如 `src/demo.py:17` 或 `./Makefile:12`。連結使用 HTTP 或 HTTPS。
- `python3 -I <ws>/.herdr-tracks/app/gates/body_lint.py pr <body 檔>`

缺必填段落就結束碼 1，並印出缺漏與範例。

- **research 類免填 Test seams：** 研究不改行為。`--kind research`，或 `--labels research,…`（issue 掛了 `research` 標籤，標籤優先於 `--kind`）時，Test seams 缺段落、`_No response_`、任意內容都通過、有填也不檢查格式；其餘四段仍必填。feature、bug 維持必填。lead 啟動前的檢查對有 `research` 標籤的 issue 同樣略過 Test seams（含 `seams.parse_seams` 那一關），與表單、body_lint 一致。
- **既有 issue 豁免：** 閘門只套用新 issue。門檻 `issue_lint_since` 由 init 的引導式設定寫入 `<ws>/.herdr-tracks/settings/issue_lint_since.json`（建議值＝repo 目前最大的 issue／PR 編號加一，使用者確認，#242）；編號小於它的 issue 不套用，等於或大於照常檢查。`body_lint.py issue <檔> --issue <編號> --ws <工作區>` 編號小於門檻就結束碼 0 並註明豁免；建立前還沒有編號，不給 `--issue` 就一律檢查。**缺設定＝不豁免**（stderr 警告並指向 init）。lead 啟動前的 Test seams 檢查與格式檢查一併依編號豁免，與 `body_lint` 共用同一個判斷函式 `body_lint.is_exempt`；`--skip-issue-lint` 只略過格式檢查，不略過 Test seams。
- **明確略過：** `lead_run.py --skip-issue-lint [原因]`（`coordinator.py dispatch` 也接受並原樣轉給 lead）略過 lead 的格式檢查，並在 issue 留一則留言記錄原因（機器標記是原因的雜湊，同一原因不重複留言）；沒給原因用預設原因。接受 `##` 與網頁 forms 渲染的 `###` 標題；`seams.py` 同樣接受。接進流程的位置：lead 啟動前檢查 issue 內文（不合格回報 `scope_change` 決策）、builder 開 PR 前檢查描述、`pr_gates` 的 `pr_description_format` 在 PR 上再檢查一次。**admin 手動 `gh issue create` 前也要先跑**；coordinator 本身不開 issue 或 PR，所以沒有接線，這一步要靠流程紀律（或另外的 hook）。

## gh 的實測行為（gh 2.106.0，2026-12）

| 項目 | 結果 |
|---|---|
| 公開 repo 用 YAML forms（kubernetes）查 GraphQL `repository.issueTemplates` | 回傳空清單；同一個查詢對 markdown 範本的 repo（cli）回傳 3 個。**gh 看不到 YAML forms**，forms 只在網頁生效 |
| `gh issue create --template <名稱>` 搭配 `--body` 或 `--body-file` | 拒絕：``--template` is not supported when using `--body` or `--body-file``。所以 `--body-file` 一定繞過範本 |
| `gh issue create --template <名稱>` 非互動（沒有 `--title`、`--body`） | 拒絕：``must provide `--title` and `--body` when not running interactively``；非互動時 `--template` 不能單獨用 |
| `gh pr create --dry-run --body-file <檔>`，目標 repo 有 `.github/pull_request_template.md` | 描述就是該檔內容，**範本沒有套用** |
| `gh pr create --template <檔> --body-file <檔>` | 拒絕，同上的 `--template` 不支援訊息 |
| `gh pr create --template <檔>` 非互動 | 拒絕：必須提供 `--title` 與 `--body`（或 `--fill`） |

結論：agent 與腳本走 `--body-file`，範本一定不會自動套用，必須靠 `body_lint.py` 與 `pr_gates`；網頁開 issue 才有 forms。

**未驗證**（環境是非互動的，沒有試）：互動模式下 `gh issue create`、`gh pr create` 的範本選單是否列出 YAML forms（上面的 GraphQL 結果顯示列不出來）；`gh issue create --web` 是否帶出 forms；`gh pr create --fill` 與範本的交互（本機缺遠端分支的 ref，指令在建描述前就失敗）。實測只用唯讀查詢與 `--dry-run`，沒有建立任何 issue 或 PR。

## 與 org 標準的關係

- 這組模板屬於 herdr-tracks，不屬於 software_factory 或 org；init 只寫到**目標 repo**，且要使用者同意（見 tdd-workflow-init skill 的 `references/init-settings.md` 的「init 建立 issue 與 PR 模板」）。
- GitHub 支援在 org 的 `.github` repo 放預設模板，沒有自己模板的 repo 會繼承。是否把同一組模板提供給 software_factory、或放進 org 的 `.github` repo 當預設，由使用者決定；本 skill **不自行套用**，也不修改 org repo。建議（只是建議）記在 PR 說明與一個建議 issue：org 預設放同一組，各 repo 自己的模板優先；之後只維護一份來源。
- 已存在的模板一律不覆蓋，init 只列差異。
