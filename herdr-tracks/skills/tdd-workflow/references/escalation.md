# lead 與 coordinator 的回報與上報（#145）

兩層架構（#141）：coordinator 對使用者，issue lead 負責單一 issue。兩層之間只傳**連結與摘要**，內容全在 issue／PR 留言，不重貼（#123）。實作在 `use/report.py`。

## 完成回報
lead 完成、受阻或需要決定時，向 coordinator 發一行：

```
<status> #<issue> <最終交接留言連結>
```

`status` 為 `done`、`blocked`、`needs-decision`。範例：`done #7 https://example.invalid/org/repo/issues/7#issuecomment-1`

## 上報（只有三種情況）
| kind | 何時 |
|---|---|
| `needs_decision` | 需要使用者決定 |
| `unrecoverable` | 無法恢復的阻礙 |
| `cross_issue_conflict` | 跨 issue 衝突（須填 `other_issue`） |

其餘情況 lead 自己處理，不上報。

**非重大的事不上報（#305）。** 原則：agent 依 repo 的 contract（目標 repo 的 `AGENTS.md` 與 skill 政策檔）自行判斷並處理，不問使用者。
- 核准提示中政策未涵蓋的指令不再一律上報：由程式（`shared/uncovered.py`）分類——只影響本 issue worktree 或 `<box>`、可還原、無對外寫入 → 自動放行並追加紀錄；違反 contract 或非重大（無法判定、對外連線、本 repo 未放行的 gh、工作區外讀取、推送的其他寫法）→ 拒絕（送 `esc`），理由指向允許的做法，agent 自行改做法；只有固定的重大清單才上報：推送到預設分支、刪除遠端資源、改 repo 設定、對其他 repo 留言、花費或憑證、系統權限、寫入工作區外。清單與條件見 `boundaries.md`「未涵蓋指令的程式分類」，判定不靠 agent 自由心證。
- 重大清單的上報走 `unrecoverable`（需要人處理）或 `needs_decision`（需要選擇）；上報內容引用規則 id 與理由（#295）。
- 每次自動判定都追加在 `<box>/approvals-<issue>.jsonl`，最終交接留言的「## 核准紀錄」附「自動判定」摘要（自動放行、拒絕、上報的次數與各規則）。
- 合併不是上報事項：閘門與審查通過後，lead 經 `lead_run.py` 直接以 merge commit 合併（`lead.run_issue` → `LeadIO.merge`，`gh pr merge --merge`），不等使用者；只有 milestone → main 由人核准（#46）。builder、tester、reviewer 仍不得 `gh pr merge`（政策 deny）。

## 原因與標籤（#237）
標籤依**原因**套用，對應表的單一來源是 `report.REASON_LABELS`，下表須與它一致（`test_label_vocab_docs` 強制）：

| 原因 | 標籤 | 意義與例子 |
|---|---|---|
| `needs_decision` | `needs-decision` | 需要決定：選項、取捨、範圍、跳過、不可逆操作 |
| `cross_issue_conflict` | `needs-decision` | 需要決定：與其他 issue 的順序或範圍 |
| `seam_change` | `needs-info` | 規格或資訊不足，例如 Test seams 缺漏（`needs_decision` 且 `decision_kind=seam_change`） |
| `unrecoverable` | `ready-for-human` | 需要人處理：登入、外部權限、人工測試、閘門連續失敗、合併失敗 |

規則：
- **同一 issue 只留一個狀態標籤。** 狀態標籤為 `needs-triage`、`needs-decision`、`needs-info`、`ready-for-human`。套用上報標籤時，`LeadIO.add_label` 在同一個 `gh issue edit` 一併移除其他狀態標籤（含 `needs-triage`）並回傳原因；`needs-triage` 不得套在已有決定狀態的 issue 上。這是程式強制，不靠文字約定（測試：`test_lead_io` 的 `StatusLabelTest`）。
- 已移除 `needs-owner`（常數 `report.LEGACY_LABELS`）：程式與文件不再使用，也不得再套用。舊 issue 上殘留的 `needs-owner` 讀取時視為 `needs-decision`（去重、coordinator 轉述都如此），套用新的狀態標籤時會一併移除。全 repo 不得出現這個舊標籤，只有本檔的這段說明與 `report.py` 的相容常數例外，由 `test_label_vocab_docs` 強制。repo 上舊標籤定義本身的移除是獨立步驟，由使用者決定時機。

上報三步：
1. 在 issue 依上表加標籤。
2. 留一則決策請求留言：問題、選項、各選項影響、lead 的建議（`needs_decision` 必填選項與建議）。格式依 #16 與 #122。
3. 向 coordinator 發訊息，只含 issue 編號與連結：`<標籤> #7 <留言連結>`（例如 `needs-info #7 <留言連結>`）。

## 補建標籤
software_factory 缺少的 `needs-decision`、`needs-info`、`ready-for-human`、`needs-triage`、`wontfix`，用 `use/label_sync.py` 補建，描述與顏色取自 base，不自行改寫：

```
python3 use/label_sync.py --source <org>/base --target <org>/software_factory --user <admin 帳號>            # dry-run，只列出
python3 use/label_sync.py --source <org>/base --target <org>/software_factory --user <admin 帳號> --apply    # 真的建立
```

只新增：只執行 `gh label list` 與 `gh label create`，永不使用 `--force`，目標已有的同名標籤一律不碰。

## 回覆
使用者決定由 coordinator 轉述（`decided_by` 必須是 `owner`）。lead 以原本的 `lead_run.py` 指令加 `--decision "<決定>"` 重跑（#296）。程式在 issue 記錄決策留言（#124，標記 `[decision:owner-<hash>]`），移除上報標籤（`LeadIO.remove_label`），並把決定納入 builder 任務而重新派工。只有 lead 與 admin 帳號留下的標記算數。沒有新決定的重跑維持上報。細節見 `lead.md` 的「上報後接續」。

## 檢查
所有往來內容通過個資掃描（#95）與 AI 標記掃描（#24）；缺欄位、狀態或 kind 不合法時驗證失敗。`report.py` 只產生文字與計畫，不連 GitHub；label 與留言由呼叫者執行，且每個 `gh` 呼叫帶明確帳號（lead 專屬帳號，見 #142）。
