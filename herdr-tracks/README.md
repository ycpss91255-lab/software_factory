# herdr-tracks

herdr-tracks 以兩層架構協調 GitHub 上的交付。每個 issue 有一個 workflow、一位 issue lead、專用的工作樹，以及一個對應的 PR。

```text
使用者
  ↕
coordinator（第一層，派工與追蹤）
  ↕ 派送 issue 編號，接收狀態摘要與連結
issue lead（第二層，每個 issue 一位）
  ├─ builder
  ├─ reviewer
  └─ tester
```

各角色的職責、界線與範圍外的事交給誰，以[共通規則](../skills/tdd-workflow/references/rules.md)「角色分工（預設）」的角色表為準。

## 目錄與兩個 skill（#287）

| 目錄 | 內容 |
|---|---|
| `../skills/tdd-workflow-init/`（repo 根） | 設定 skill：一次性設定（第一次設定、設定缺項、預檢失敗）；SKILL.md、`references/init-settings.md`、`references/install.md`、`templates/github/` |
| `../skills/tdd-workflow/`（repo 根） | 日常 skill：平行跑 issue（coordinator、lead、builder、tester、reviewer）；只預檢（`use/use_check.py`，結束碼 6），不做設定 |
| `init/` | 設定程式：`init.py`、`init_items.py`、`init_templates.py`、`guided.py` |
| `use/` | 日常程式：`lead_run.py`、`coordinator.py`、`cleanup.py`、`preflight.py`、`use_check.py` 等 |
| `shared/` | 兩邊共用、只有一份：`init_contract.py`（標記格式與版本契約）、`policy.py`、`trust.py`、`wtlayout.py`、`seams.py`；沒有 SKILL.md，不是 skill |
| `gates/`、`hooks/` | 檢查與 hook 範本（不分側）；流程只有 `use/lead_run.py` 一個入口（#316） |

init 寫入 `<ws>/.herdr-tracks/init.json`，use 預檢只讀；版本不一致時預檢停下並指向 tdd-workflow-init，不自行修正。測試強制：`tests/test_skill_split.py`。

## 啟動方式

1. 依[安裝指南]（兩個 skill 都要裝；先以 tdd-workflow-init 完成設定）(../skills/tdd-workflow-init/references/install.md)安裝工具並設定工作區，接著執行[啟動前檢查](../skills/tdd-workflow/references/preflight.md)。
2. 依 [coordinator 操作說明](../skills/tdd-workflow/references/coordinator.md)用 `dispatch` 派送已備妥需求與驗收標準的 issue，並用 `watch` 追蹤進度。
3. [issue lead 操作說明](../skills/tdd-workflow/references/lead.md)列出啟動指令與各階段。各角色將交接寫入本機留言檔，由 lead 送到 issue 或 PR。lead 將最終狀態和留言連結回報給 coordinator。

## 上報規則

lead 只在以下四種情況上報。

| 情況 | 判定 |
| --- | --- |
| `needs_decision` | 需要使用者在選項之間做決定。 |
| `unrecoverable` | 遇到無法恢復的阻礙。 |
| `cross_issue_conflict` | 發生跨 issue 衝突，並記錄另一個 issue 的編號。 |
| `coordinator_decision` | lead_run 的內建停止點（達上限、head 未變、驅動或重啟失敗），由 coordinator 依 contract 決定。 |

lead 依原因在 issue 加上標籤並留下決策請求：`needs-decision`（需要決定）、`needs-info`（規格或資訊不足，例如 Test seams 缺漏）、`ready-for-human`（需要人處理，例如重大清單、登入、外部權限、人工測試）、`needs-coordinator`（coordinator 依 contract 決定，不問人）；原因與標籤的對應表見 [escalation.md](../skills/tdd-workflow/references/escalation.md)。同一 issue 只留一個狀態標籤（套用時一併移除 `needs-triage`）。需要使用者決定時，留言列出選項、影響和建議。lead 將 issue 編號與留言連結交給 coordinator，收到轉達的決定後記錄於 issue，再移除標籤。

## 查詢本機模型用量

在已安裝的工作區根目錄執行。預設列出 Markdown 表格，最終交接也會附表。統計失敗時交接只顯示警告。

```sh
python3 -I .herdr-tracks/app/use/usage.py --ws . --issue 843
python3 -I .herdr-tracks/app/use/usage.py --ws . --issue 843 --since 2026-12-22T00:00:00Z --until 2026-12-23T00:00:00Z --json
python3 -I .herdr-tracks/app/use/usage.py --ws . --median
```

時間採 ISO 8601，含起點、不含終點，省略時區視為 UTC。`--median` 計算範圍內有用量的各 issue 總量中位數。

指令唯讀掃描 `~/.claude/projects` 和 `~/.codex/sessions`，依紀錄中的工作目錄篩選工作區。若已有 `.box/usage-sessions.jsonl`，每行以 `kind` 與 `session_id` 對應 `issue` 和 `role`。沒有對應時依任務檔名、Claude 自訂名稱或 worktree 編號歸類。無法辨識角色時列為「未歸類」。無 issue 的用量與 coordinator 分別另計。只有 agy 派工紀錄的角色顯示「沒有資料」。

每列列出有呼叫的 session 數和呼叫次數。Claude 依訊息編號去重，非快取輸入含寫快取。Codex 逐筆扣除前次累計，包含範圍開始前的基準，重複累計不算呼叫。平均輸入以每次呼叫的非快取輸入加讀快取計算，平均開場只取每個 session 在範圍內的首次輸入。總量為兩類輸入加輸出。

對話占比是對話文字占輸出 token 的估計百分比，不含工具參數與思考內容。紀錄沒有對話文字的 token 數，因此先從輸出扣除紀錄中的思考 token，再依對話文字與工具參數的 UTF-8 位元組比例分配。沒有思考 token 數時，改以可見的思考文字一併分配，思考文字也不可見時占比會偏高。`--json` 另以 `chat_output`、`other_output` 列出對話與其他輸出的 token 數，`chat_share` 為占比。

損毀行會略過，統計只涵蓋本機可讀紀錄，無法核對供應商帳單。

## References 索引

- 起步與環境：[安裝](../skills/tdd-workflow-init/references/install.md)、[設定](../skills/tdd-workflow/references/config.md)、[初始化與設定項目](../skills/tdd-workflow-init/references/init-settings.md)、[啟動前檢查](../skills/tdd-workflow/references/preflight.md)、[遠端 Windows](../skills/tdd-workflow/references/remote-windows.md)。
- 派工與執行：[coordinator](../skills/tdd-workflow/references/coordinator.md)、[issue lead](../skills/tdd-workflow/references/lead.md)、[issue 範圍](../skills/tdd-workflow/references/issue-scope.md)、[工作樹](../skills/tdd-workflow/references/worktree.md)、[執行環境實測](../skills/tdd-workflow/references/agents.md)、[常見問題](../skills/tdd-workflow/references/pitfalls.md)。
- 溝通與決策：[留言](../skills/tdd-workflow/references/comments.md)、[階段交接](../skills/tdd-workflow/references/handoff.md)、[決策記錄](../skills/tdd-workflow/references/decisions.md)、[回報與上報](../skills/tdd-workflow/references/escalation.md)。
- 驗收與收尾：[驗證](../skills/tdd-workflow/references/verify.md)、[PR 檢查](../skills/tdd-workflow/references/gates.md)、[清理](../skills/tdd-workflow/references/cleanup.md)。
- 工作規則：[共通規則](../skills/tdd-workflow/references/rules.md)、[操作邊界](../skills/tdd-workflow/references/boundaries.md)、[Hooks](../skills/tdd-workflow/references/hooks.md)、[隱私](../skills/tdd-workflow/references/privacy.md)、[issue 與 PR 模板](../skills/tdd-workflow/references/templates.md)。
