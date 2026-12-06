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

| 角色 | 職責 |
| --- | --- |
| coordinator | 派送 issue、追蹤狀態、轉達上報與使用者決定。 |
| issue lead | 管理單一 issue 的需求、工作樹、角色交接、驗收與收尾。 |
| builder | 依 issue 實作，在本機驗證，並開啟對應的 PR。 |
| reviewer | 檢查 PR 符合需求與工程規範。 |
| tester | 驗證驗收標準，並將測試結果與證據記錄在 issue 或 PR。 |

## 目錄與兩個 skill（#287）

| 目錄 | 內容 |
|---|---|
| `.agents/skills/tdd-workflow-init/` | 設定 skill：一次性設定（第一次設定、設定缺項、預檢失敗）；SKILL.md、`references/init-settings.md`、`references/install.md`、`templates/github/` |
| `.agents/skills/tdd-workflow/` | 日常 skill：平行跑 issue（coordinator、lead、builder、tester、reviewer）；只預檢（`use/use_check.py`，結束碼 6），不做設定 |
| `init/` | 設定程式：`init.py`、`init_items.py`、`init_templates.py`、`guided.py` |
| `use/` | 日常程式：`lead_run.py`、`coordinator.py`、`cleanup.py`、`preflight.py`、`use_check.py` 等 |
| `shared/` | 兩邊共用、只有一份：`init_contract.py`（標記格式與版本契約）、`policy.py`、`trust.py`、`wtlayout.py`、`seams.py`；沒有 SKILL.md，不是 skill |
| `gates/`、`hooks/` | 檢查與 hook 範本（不分側）；流程只有 `use/lead_run.py` 一個入口（#316） |

init 寫入 `<ws>/.herdr-tracks/init.json`，use 預檢只讀；版本不一致時預檢停下並指向 tdd-workflow-init，不自行修正。測試強制：`tests/test_skill_split.py`。

## 啟動方式

1. 依[安裝指南]（兩個 skill 都要裝；先以 tdd-workflow-init 完成設定）(.agents/skills/tdd-workflow-init/references/install.md)安裝工具並設定工作區，接著執行[啟動前檢查](../.agents/skills/tdd-workflow/references/preflight.md)。
2. 依 [coordinator 操作說明](../.agents/skills/tdd-workflow/references/coordinator.md)用 `dispatch` 派送已備妥需求與驗收標準的 issue，並用 `watch` 追蹤進度。
3. [issue lead 操作說明](../.agents/skills/tdd-workflow/references/lead.md)列出啟動指令與各階段。各角色在 issue 或 PR 留交接紀錄，lead 將最終狀態和留言連結回報給 coordinator。

## 上報規則

lead 只在以下四種情況上報。

| 情況 | 判定 |
| --- | --- |
| `needs_decision` | 需要使用者在選項之間做決定。 |
| `unrecoverable` | 遇到無法恢復的阻礙。 |
| `cross_issue_conflict` | 發生跨 issue 衝突，並記錄另一個 issue 的編號。 |
| `coordinator_decision` | lead_run 的內建停止點（達上限、head 未變、驅動或重啟失敗），由 coordinator 依 contract 決定。 |

lead 依原因在 issue 加上標籤並留下決策請求：`needs-decision`（需要決定）、`needs-info`（規格或資訊不足，例如 Test seams 缺漏）、`ready-for-human`（需要人處理，例如重大清單、登入、外部權限、人工測試）、`needs-coordinator`（coordinator 依 contract 決定，不問人）；原因與標籤的對應表見 [escalation.md](../.agents/skills/tdd-workflow/references/escalation.md)。同一 issue 只留一個狀態標籤（套用時一併移除 `needs-triage`）。需要使用者決定時，留言列出選項、影響和建議。lead 將 issue 編號與留言連結交給 coordinator，收到轉達的決定後記錄於 issue，再移除標籤。

## References 索引

- 起步與環境：[安裝](../.agents/skills/tdd-workflow-init/references/install.md)、[設定](../.agents/skills/tdd-workflow/references/config.md)、[初始化與設定項目](../.agents/skills/tdd-workflow-init/references/init-settings.md)、[啟動前檢查](../.agents/skills/tdd-workflow/references/preflight.md)、[遠端 Windows](../.agents/skills/tdd-workflow/references/remote-windows.md)。
- 派工與執行：[coordinator](../.agents/skills/tdd-workflow/references/coordinator.md)、[issue lead](../.agents/skills/tdd-workflow/references/lead.md)、[issue 範圍](../.agents/skills/tdd-workflow/references/issue-scope.md)、[工作樹](../.agents/skills/tdd-workflow/references/worktree.md)、[執行環境實測](../.agents/skills/tdd-workflow/references/agents.md)、[常見問題](../.agents/skills/tdd-workflow/references/pitfalls.md)。
- 溝通與決策：[留言](../.agents/skills/tdd-workflow/references/comments.md)、[階段交接](../.agents/skills/tdd-workflow/references/handoff.md)、[決策記錄](../.agents/skills/tdd-workflow/references/decisions.md)、[回報與上報](../.agents/skills/tdd-workflow/references/escalation.md)。
- 驗收與收尾：[驗證](../.agents/skills/tdd-workflow/references/verify.md)、[PR 檢查](../.agents/skills/tdd-workflow/references/gates.md)、[清理](../.agents/skills/tdd-workflow/references/cleanup.md)。
- 工作規則：[共通規則](../.agents/skills/tdd-workflow/references/rules.md)、[操作邊界](../.agents/skills/tdd-workflow/references/boundaries.md)、[Hooks](../.agents/skills/tdd-workflow/references/hooks.md)、[隱私](../.agents/skills/tdd-workflow/references/privacy.md)、[issue 與 PR 模板](../.agents/skills/tdd-workflow/references/templates.md)。
