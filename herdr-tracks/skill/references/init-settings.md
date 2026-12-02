# 初始設定流程：model 與 effort（init 階段）

給 `/herdr-tracks` 的設定階段使用（#117）。目標：每個角色的 model 與 effort 都由使用者決定；使用者沒有任何輸入時，主動詢問並提供建議。

## 流程

1. 讀設定檔的 `[agents.*]`。有任何角色已指定 → 照設定，不再詢問。
2. 全部沒指定、而且有人可以回答 → 詢問一次：「model 與 effort 要全部用各 agent 的預設值，還是逐角色指定？」並附下方建議。
3. 使用者選「全部用預設」→ 記下這個選擇（設定檔不寫 `[agents.*]` 即可），之後不再詢問。
4. 使用者逐角色指定 → 寫入 `[agents.<角色>]`，以預檢確認該 agent 支援（codex 的 effort 目前未確認，會被擋下）。
5. 非互動執行（沒有人可問）→ 一律用預設值，並在 dry-run 計畫的輸出標明「model／effort：預設」。

## 建議值（起始建議，可被覆寫；依實際使用調整）

| 角色 | 建議 | 理由 |
|---|---|---|
| supervise／triage（claude） | 預設 model，effort 中等 | 要判斷批准與審核，但重複性高 |
| coding（builder） | 預設 model，effort 中到高 | 實作與測試品質影響最大 |
| review／tester | 預設 model，effort 高 | 要找出錯誤，需要比 builder 更仔細 |
| research | 預設 model，effort 低到中 | 以查詢與摘要為主 |
| driver（薄驅動） | 最小的 model，effort 低（預設 sonnet／low） | 只跑腳本與驗證 JSON |

注意：codex 目前不能指定 effort；該角色只建議 model（或用預設）。

## 呈現方式

- 先說明「不指定就是用預設值」，讓使用者知道什麼都不選也能執行。
- 一次問完，不逐角色連問；建議值用表格列出，使用者可以只改其中幾列。
- 詢問與回答的結果，記錄在該 issue 的決策留言（依 #16、#124），不只留在對話裡。

## 資料夾信任（#160）

claude、codex、agy 第一次在某個資料夾啟動都會問「是否信任」，在 herdr pane 內會讓 agent 卡住。init 階段要處理。

| CLI | 信任記錄 | 格式 |
|---|---|---|
| claude | `<home>/.claude.json` | `projects["<絕對路徑>"].hasTrustDialogAccepted = true` |
| codex | `<home>/.codex/config.toml` | `[projects."<絕對路徑>"]` 下 `trust_level = "trusted"` |
| agy | `<home>/.gemini/antigravity-cli/settings.json` | 頂層 `trustedWorkspaces`（字串清單） |

流程：

1. 列出要信任的路徑：`<name>_ws`（涵蓋 `src` 與 `.worktree/*`）；每個 issue 的 worktree 是新路徑，所以信任要記在上層，不要逐個 worktree 記。
2. 先 dry-run：`python3 herdr-tracks/tools/trust.py --path <ws 絕對路徑> --kinds claude,codex,agy`，列出將修改的檔案與內容，**不寫入**。
3. 問使用者是否同意；同意才加 `--apply`。寫入前備份為 `<檔>.bak-<時間>`、冪等（已信任不動）、保留其他設定；設定檔無法解析時不覆蓋。
4. 不寫任何 token，工具只動信任相關的鍵。

**待驗證假設：** 「上層資料夾有記錄就涵蓋子資料夾」尚未在實機確認；預檢目前把路徑本身或其上層有記錄視為已信任。驗證步驟見 #160（新建 worktree 路徑後啟動各 CLI，觀察是否再問）；若不涵蓋，改為在 worktree 建立時對該路徑執行同一個工具。

**無法預先信任時：** 沒有找到各 CLI 可預先信任的命令列旗標（`--add-dir` 是授權額外目錄，不等於信任）。若仍遇到提示，由 driver 偵測 pane 內的信任提示並以 blocked（exit code 3）回報，**不自動按鍵確認**，由使用者決定。
