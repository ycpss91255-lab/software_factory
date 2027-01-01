# PR 品質閘門（#126）

把「單一事件、最小單元、紅綠證據」這類標準變成可量測的指標，分三層。工具：`.herdr-tracks/app/gates/pr_gates.py`，唯讀，不連 GitHub，輸入是一份 PR 快照 JSON。

## 三層

| 層 | 判斷者 | 後果 |
|---|---|---|
| 閘門 | 機器，結果是布林值 | 任一項失敗，結束碼 1，不能合併 |
| 警示 | 機器量測，超過門檻 | 只提醒，結束碼不變 |
| 判斷 | reviewer 逐項回答是或否，並寫一句理由 | 任一項「否」要回給 builder |

## 閘門

| 名稱 | 判準 | 備註 |
|---|---|---|
| `closes_exactly_one` | PR 描述恰好 `Closes` 一個 issue（同一個重複出現算一個），提交訊息不得關閉其他 issue。因提交訊息拒絕時，列出違規提交的編號與該行文字（#1166） | 「單一事件」的客觀代理，不等於真的單一事件。`commit_lint.py` 與 `commit_tdd.py` 在提交時用同一套判斷先擋下，本題編號取自主旨的「（#n）」，帶 `owner/repo` 或網址的關閉寫法一律拒絕 |
| `pr_description_format` | 描述有 `## 事件`、`## Commit 對照表`、`## Test seams`、`## 未涵蓋`、`## 檢查結果` 五段且非空 | 範本見 `.agents/skills/tdd-workflow/templates/pr.md`；描述建立後不編輯 |
| `commit_chain` | 改到行為的 PR：每個紅 commit 都有綠 commit 以 `Red: <SHA>` 引用、引用的 SHA 存在於此 PR 歷史且是紅 commit、順序是先紅後綠；一個綠 commit 可帶多行 `Red:`，每一行都照此核對（#555）；REFACTOR 以 `Green: <SHA>` 引用存在且在前的綠 commit | 證據在 commit 訊息（#226）；只改白名單文件的 PR 略過：`README.md`、`LICENSE`、`.gitignore`、`skills/<名稱>/SKILL.md`、`skills/<名稱>/references/*.md`（#315）。其他路徑一律要紅綠鏈，包括 `docs/` 下的檔案、`.txt`、模板、i18n、政策檔，因為執行期可能讀取 |
| `description_shas` | 描述中的 SHA（7 到 40 位十六進位，含 commit 連結）都存在於此 PR 歷史 | 只看描述；純數字的短字串不當成 SHA |
| `commit_table` | 每個紅、綠、整理 commit 的 SHA 都出現在描述或留言的對照表 | 退回修正新增的 commit 在留言補充對照 |
| `pr_description_format`（建立前） | 同上，建立前用 `python3 -I <ws>/.herdr-tracks/app/gates/body_lint.py pr <描述檔>` 檢查，issue 用 `body_lint.py issue <內文檔>`（#228） | 缺段落就結束碼 1 並印範例；接受 `##` 與 forms 的 `###` 標題；issue 檢查只套用新 issue（`issue_lint_since` 由 init 寫入 `<ws>/.herdr-tracks/settings/`，編號小於它的既有 issue 連 Test seams 一併豁免，缺設定不豁免，#242），research 類 Test seams 免填，細節見 `templates.md` |
| `commit_messages` | 每個 commit 訊息通過 `gates/commit_lint.py`：主旨有 issue 引用，紅、綠、整理的必填本文齊全；紅 commit 的指令與失敗測試名稱以 `gates/red_message.py` 解析（與 `accept.py --replay` 同一份），解析不出來就不通過（#664） | 範本 `.agents/skills/tdd-workflow/templates/commit-*.txt`；可裝 `commit-msg.sh` 在本機提早擋下；builder 經 `use/commit_tdd.py` 提交，提交前就先跑同一個檢查（#303） |
| `refactor_no_test_change` | 主旨含 `（REFACTOR）` 的 commit 沒有動到測試檔 | 檔案層級的代理判斷；斷言層級仍由 reviewer 看 diff |
| `privacy_clean` | 標題、描述、留言、commit 主旨沒有內網 IP、家目錄路徑、非 noreply 信箱 | 規則與 `tests/test_privacy.py` 一致 |
| `no_functional_comments` | PR 新增或修改的程式行（Python、shell）沒有功能說明註解或 docstring，只有允許清單內的標記（#415，清單見 `rules.md`「程式內不寫功能說明註解」） | 由 `gates/no_comment_lint.py` 判定；快照沒有 `diff` 時略過，`lead_run` 產生的快照一律帶 `diff` 與 `sources`，取不到程式檔內容就失敗；本機可用 `no_comment_lint.py --range <base>..HEAD` |
| `handoff_schema` | 有交接留言時，每個作者與角色**最新**的 JSON 區塊都通過 `use/handoff.py` 的 `validate`（與 lead 同一套，#316：欄位齊全、型別與列舉正確、沒有未知欄位與 agent 名稱）。留言不能編輯，所以較新的合格區塊取代同一作者、同一角色較舊的不合格區塊；較舊合格、較新不合格仍失敗。`trusted_authors`（lead_run 傳設定檔 `[forge.accounts]` 的帳號）以外的作者，區塊一律忽略、不算數 | 預設沒有交接留言就略過；設定 `require_handoff = true` 才要求存在。欄位依 #122 |
| `whitelist_approval` | PR 沒有放寬 `[lead_whitelist.*]`，或每個放寬項目都有 lead、admin 留言列出並附「使用者核准：<留言連結>」（#839） | 由 `gates/whitelist_approval.py` 判定，政策檔或白名單測試有修改，但快照缺少 `diff`、`sources` 或差異不完整時，視為需要核准。情境見 `escalation.md`「修改白名單本身」。`lead_run` 產生的快照一律帶 `head_sha`、`diff` 與 `sources` |

`decision_records` 確認每個 blocker、例外、批准都有對應留言（#1052）。init 在 `.herdr-tracks/settings/decision_records_since.json` 記下本規則首次啟用的 `since`，保留原有提交與交接起算點。只有 PR 的 `createdAt` 早於此時間才豁免。舊工作區缺少此檔時沿用交接起算點。無法判定先後時照常檢查。

- lead 在審查與合併前核對 issue 和 PR 的決策留言，只採信 lead、admin 帳號。離線快照用 `decision_authors`，未設定時沿用 `trusted_authors`。
- 最新交接的 `decisions` 與 `blockers` 逐項填寫決策原文，可在末尾加空格與來源網址或檔案行號。物件形式還須符合決策編號、角色與權限。
- `blockers` 也接受 coordinator 或 owner 在該交接之後做出的 `approve`、`return` 決定，不必抄寫原因（#1186）。依據須含該交接的留言網址，或列出同一阻擋文字、且不早於該交接的 lead 上報網址。引用上報時，涵蓋其中列出的各項阻擋。阻擋原文須是上報中的一項，位於開頭、lead 上報的固定前綴或「；」之後，只在句中提到不算。交接、上報或決定缺少需要的時間或網址時不採計，訊息會列出缺少的欄位，仍須逐項填寫原文。
- 派審查前，reviewer 與 tester 對本 PR 舊提交列出的阻擋不影響重送。當前提交的縮寫仍算當前版本。決策一律核對，合併前也會重檢各角色最新交接的阻擋。
- 修改或連續改名政策檔時，決策本文須列出政策檔名，例如 `policy.default.toml`。有類型時須為 `approve`。

## 警示

| 名稱 | 量測 | 起始門檻 |
|---|---|---|
| `commit_lines` | 單一 commit 最大變更行數（新增加刪除） | 300 |
| `commit_files` | 單一 commit 最大檔案數 | 15 |
| `pr_files` | PR 檔案數 | 40 |
| `pr_lines` | PR 變更行數 | 1000 |
| `pr_commits` | PR commit 數 | 20 |
| `evidence_not_in_description` | 描述含 `## Red evidence`／`## Green evidence`（不重貼測試輸出） | 有就警示，不擋合併 |

**這些數字是保守的起始值，沒有真實資料支撐，標為待校準。** 累積幾十個 PR 之後，看實際分布（例如取第 90 百分位）再調整；調整只改設定檔，不改程式。

## 判斷（無法量化）

`pr_gates.py --checklist` 會列出，reviewer 逐項回答並寫一句理由：

- 測試是否只透過 issue 約定的公開介面（seam）？
- 有沒有 mock 自己的模組或內部協作者？
- 期望值是否來自獨立來源，而不是用與實作相同的算法算出？
- 紅燈的失敗原因是否與預期行為吻合？
- 這個 PR 是否真的只處理單一事件？
- 留言與描述是否聚焦、沒有冗餘或重複？
- 每個影響結果的決定是否都有記錄與理由？

第二層的警示是這些問題的輔助證據（例如檔案數很多，提醒 reviewer 多看「單一事件」那一項），不能取代回答。

## 審查發現的重現證據（#306）

reviewer（Spec、Standards）與 tester 回報的發現中，`severity` 為 `blocker` 或 `major` 的是「必須修正」。由 `use/lead_run.py` 的 `classify_finding`／`review_outcome` 判定（程式強制，不靠文字約定），只有附齊證據才擋 PR：

| 欄位 | 內容 |
|---|---|
| `repro.command` | 實際跑過、能重現問題的指令 |
| `repro.output` | 輸出摘要（個資用佔位） |
| `repro.sha` | 執行時的 commit SHA（7 到 40 位十六進位），必須是本 PR 的 commit（前綴比對 PR 快照的 commit） |
| `base.reproduces`、`base.command`、`base.output`、`base.sha` | 選填：在 base 上重跑同一指令也重現時填寫，`base.sha` 不得是本 PR 的 commit |

- **擋**：`repro` 三欄都有內容且 SHA 屬於本 PR。
- **降為建議（不擋）**：缺 `repro`、任一欄空白（含只貼結論沒有指令）、SHA 不是十六進位或少於 7 位、SHA 不屬於本 PR（例如他 PR 的 SHA）。退回修正時，降級的建議附在回饋後面供 builder 參考。
- **既有問題（不擋）**：`base.reproduces` 為真且 base 的三欄齊全、SHA 不屬於本 PR。跨輪累積，合併後由 lead 列在最終交接留言的「既有問題」段落。審查發現的 `issue` 欄可寫 `後續 issue #123` 或在「後續 issue」後附 issue 網址。只引用規則編號仍列為缺項，`next` 只統計缺項，**目前不自動開 issue**，由人依清單開。base 證據不齊或 SHA 屬於本 PR 時不採信，照一般發現判定。
- `minor` 的發現不受影響。缺面向、缺必填檢查項仍視為必須修正，不在此規則內。
- **未通過的檢查項（#803）**：`checks` 各項可填 `severity`，等級定義與發現相同，不需附 `repro`。`blocker`、`major` 退回，`minor` 列為建議，不退回也不計入上限。沒填或填其他值視為 `major`。`evidence_verified`、`red_reason_match`、`slice_pairs` 標為 `minor` 仍退回。`approve` 決定已豁免的項目列為建議，附原判定等級與決定編號，設定方式見 `decisions.md`。
- **限制**：程式只能檢查欄位是否齊全與 SHA 歸屬，**無法驗證輸出是否真實**，也無法確認 base 上真的重現。

## 用法

```
python3 <ws>/.herdr-tracks/app/gates/pr_gates.py <snapshot.json> [--config gates.toml] [--checklist]
```

設定檔是平面的 TOML，只列要覆寫的項目：

```toml
max_pr_files = 80
require_handoff = true
```

### 快照格式

```json
{"title": "...", "body": "...",
 "commits": [{"sha": "...", "subject": "...", "files": [{"path": "...", "additions": 0, "deletions": 0}]}],
 "files": [{"path": "...", "additions": 0, "deletions": 0}],
 "comments": [{"body": "..."}],
 "diff": "<gh pr diff 的 unified diff>",
 "sources": {"<路徑>": "<head 版本的檔案內容>"}}
```

`diff` 與 `sources` 給 `no_functional_comments` 用（#415）：`lead_run` 以 `gh pr diff` 與 contents API 取得，手動整理的快照沒有 `diff` 時該閘門略過。

快照由使用者以唯讀的 GET 取得後整理成檔案。取資料時要帶明確帳號：

```
GH_TOKEN=$(gh auth token --user <admin-account>) gh pr view <n> -R <repo> --json title,body,files,comments
GH_TOKEN=$(gh auth token --user <admin-account>) gh api repos/<repo>/commits/<sha> --jq '.files'
```

快照產生器還沒做，要手動整理，列在未涵蓋。
