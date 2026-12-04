# PR 品質閘門（#126）

把「單一事件、最小單元、紅綠證據」這類標準變成可量測的指標，分三層。工具：`herdr-tracks/gates/pr_gates.py`，唯讀，不連 GitHub，輸入是一份 PR 快照 JSON。

## 三層

| 層 | 判斷者 | 後果 |
|---|---|---|
| 閘門 | 機器，結果是布林值 | 任一項失敗，結束碼 1，不能合併 |
| 警示 | 機器量測，超過門檻 | 只提醒，結束碼不變 |
| 判斷 | reviewer 逐項回答是或否，並寫一句理由 | 任一項「否」要回給 builder |

## 閘門

| 名稱 | 判準 | 備註 |
|---|---|---|
| `closes_exactly_one` | PR 描述恰好 `Closes` 一個 issue（同一個重複出現算一個） | 「單一事件」的客觀代理，不等於真的單一事件 |
| `pr_description_format` | 描述有 `## 事件`、`## Commit 對照表`、`## Test seams`、`## 未涵蓋`、`## 檢查結果` 五段且非空 | 範本見 `skills/tdd-workflow/templates/pr.md`；描述建立後不編輯 |
| `commit_chain` | 改到行為的 PR：每個紅 commit 都有綠 commit 以 `Red: <SHA>` 引用、引用的 SHA 存在於此 PR 歷史且是紅 commit、順序是先紅後綠；REFACTOR 以 `Green: <SHA>` 引用存在且在前的綠 commit | 證據在 commit 訊息（#226）；只改白名單文件的 PR 略過：`README.md`、`LICENSE`、`.gitignore`、`skills/<名稱>/SKILL.md`、`skills/<名稱>/references/*.md`（#315）。其他路徑一律要紅綠鏈，包括 `docs/` 下的檔案、`.txt`、模板、i18n、政策檔，因為執行期可能讀取 |
| `description_shas` | 描述中的 SHA（7 到 40 位十六進位，含 commit 連結）都存在於此 PR 歷史 | 只看描述；純數字的短字串不當成 SHA |
| `commit_table` | 每個紅、綠、整理 commit 的 SHA 都出現在描述或留言的對照表 | 退回修正新增的 commit 在留言補充對照 |
| `pr_description_format`（建立前） | 同上，建立前用 `python3 -I herdr-tracks/gates/body_lint.py pr <描述檔>` 檢查，issue 用 `body_lint.py issue <內文檔>`（#228） | 缺段落就結束碼 1 並印範例；接受 `##` 與 forms 的 `###` 標題；issue 檢查只套用新 issue（`issue_lint_since` 由 init 寫入 `<ws>/.herdr-tracks/settings/`，編號小於它的既有 issue 連 Test seams 一併豁免，缺設定不豁免，#242），research 類 Test seams 免填，細節見 `templates.md` |
| `commit_messages` | 每個 commit 訊息通過 `gates/commit_lint.py`：主旨有 issue 引用，紅、綠、整理的必填本文齊全 | 範本 `skills/tdd-workflow/templates/commit-*.txt`；可裝 `commit-msg.sh` 在本機提早擋下 |
| `refactor_no_test_change` | 主旨含 `（REFACTOR）` 的 commit 沒有動到測試檔 | 檔案層級的代理判斷；斷言層級仍由 reviewer 看 diff |
| `privacy_clean` | 標題、描述、留言、commit 主旨沒有內網 IP、家目錄路徑、非 noreply 信箱 | 規則與 `tests/test_privacy.py` 一致 |
| `handoff_schema` | 有交接留言時，JSON 區塊的欄位齊全、`status` 為 `ok`／`blocked`／`failed` | 預設沒有交接留言就略過；設定 `require_handoff = true` 才要求存在。欄位依 #122 |

尚未實作：「每個 blocker、例外、批准都有對應留言」。它依賴 #124 定義決策記錄的格式，格式定下來才有東西可比對。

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

## 用法

```
python3 herdr-tracks/gates/pr_gates.py <snapshot.json> [--config gates.toml] [--checklist]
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
 "comments": [{"body": "..."}]}
```

快照由使用者以唯讀的 GET 取得後整理成檔案。取資料時要帶明確帳號：

```
GH_TOKEN=$(gh auth token --user <admin-account>) gh pr view <n> -R <repo> --json title,body,files,comments
GH_TOKEN=$(gh auth token --user <admin-account>) gh api repos/<repo>/commits/<sha> --jq '.files'
```

快照產生器還沒做，要手動整理，列在未涵蓋。
