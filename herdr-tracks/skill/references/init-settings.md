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

1. 列出要信任的路徑：`<name>_ws`、`<name>_ws/src`（lead 的工作目錄）與每個 `worktree/<issue>/<slug>`。**信任不涵蓋子資料夾**（#168 試跑實測：claude 對上層 `<name>_ws` 已有記錄，在 `src` 啟動仍會詢問），所以每個新 worktree 都要各自信任，不能只信任上層。
2. 先 dry-run：`python3 herdr-tracks/tools/trust.py --role init --ws <ws 絕對路徑> --path <ws 絕對路徑>`（以及 `--path <ws>/src`），列出將修改的檔案與內容，**不寫入**。
3. 問使用者是否同意；同意才加 `--apply`。寫入前備份為 `<檔>.bak-<時間>`、冪等（已信任不動）、保留其他設定；設定檔無法解析時不覆蓋。
4. 不寫任何 token，工具只動信任相關的鍵。

**角色分權（#180）：** 信任記錄的寫入權限依角色分開，與你同意的範圍一一對應（範圍定義在政策檔 `[trust]`，`policy.decide_trust` 判定）：

| 角色 | 可信任的路徑 | 方式 |
|---|---|---|
| owner（init，一次性同意） | `<name>_ws` 與 `<name>_ws/src` | `trust.py --role init --ws <ws> --path …`，預設 dry-run，`--apply` 才寫入 |
| issue lead | 自己建立的 `<name>_ws/worktree/<issue>/<slug>`（恰好兩層；舊結構的 `.worktree/<名稱>` 只能移除記錄，不能再寫入） | `worktree-add.sh` 與 `cleanup.py` 以 `--role lead` 呼叫；不可動 `src` 與工作區根 |
| coordinator、builder、tester、reviewer、researcher | 無 | 一律拒絕（結束碼 2） |

沒給 `--role` 且沒給 `--auto-config` 時視為 owner 手動執行（舊行為，不限路徑）；`--auto-config` 一律以 lead 執行；`--role init`、`--role lead` 需要 `--ws`（或 `--auto-config` 設定檔的 `[workspace] ws_dir`）。lead 啟動前 `lead_run.py` 會確認 `src` 已信任，沒信任就回報 blocked（`reason=trust_folder`）並指向 init 補法，不自己寫。這是政策層的輔助防線，真正的隔離由 docker 沙箱（#154）提供。

**每個 worktree 各自信任（#168）：** 在設定檔 `[trust]` 設 `auto_worktrees = true`，代表你同意工具在 `roots`（預設整個 `<name>_ws`，#180）之下建立 worktree 時，對該 worktree 路徑自動寫入信任記錄。做法：
- 建立 worktree 前設定 `HERDR_TRACKS_CONFIG=<設定檔路徑>`，`worktree-add.sh` 建好後呼叫 `trust.py --auto-config`；`auto_worktrees` 預設 false，沒開就不寫，只提示「此路徑尚未信任」。
- 路徑不在 `roots` 之下（含 `..` 逃逸）一律拒絕；寫前備份、冪等；失敗只警告，不影響 worktree 建立。
- 清理時（`cleanup.py --trust-script`）移除該 worktree 的信任記錄（精確比對，不動上層與其他路徑）。
- codex 與 agy 是否涵蓋子資料夾尚未實測；先一律假設不涵蓋（和 claude 相同的嚴格比對）。實測步驟：對一個已信任上層的新子路徑啟動該 CLI，看是否仍詢問。

**無法預先信任時：** 沒有找到各 CLI 可預先信任的命令列旗標（`--add-dir` 是授權額外目錄，不等於信任）。若仍遇到提示，由 driver 偵測 pane 內的信任提示並以 blocked（exit code 3）回報，**不自動按鍵確認**，由使用者決定。

**傳遞（#174）：** 你不需要手動設定 `HERDR_TRACKS_CONFIG`。`coordinator.py dispatch` 啟動 lead 時會帶入，`lead_run.py` 建立與清理 worktree 時也以 `--config` 為準帶入；直接手動執行 `worktree-add.sh` 時才需要自行設定。

## init 建立 issue 與 PR 模板（#228）

模板是 skill 的交付物（來源 `skill/templates/github/`，說明與 gh 實測見 `templates.md`），由 init 在**目標 repo** 建立，只在使用者同意時寫入：

1. 預覽（dry-run，預設，不寫任何東西）：`python3 -I herdr-tracks/tools/init_templates.py --target <ws>/src`。列出 `.github/ISSUE_TEMPLATE/` 的三個 forms、`config.yml`、`pull_request_template.md` 各自是缺少、相同或內容不同（附 diff）。預檢也會提示目標 repo 是否已有模板。
2. 問使用者是否同意；同意才加 `--apply`。只寫**缺少**的檔，已存在的檔**不覆蓋**（內容不同只列差異，由使用者決定要不要合併）。
3. 寫入位置不是預設分支：目標在預設分支時，工具另建 worktree 與分支（預設 `chore/herdr-tracks-templates`，在 `<ws>/worktree/init/<slug>/`，沒有 issue 所以第一層用途名 `init`）再寫入；`--branch` 指到預設分支或分支已存在一律拒絕。工具**不 commit、不 push、不開 PR**，只印出下一步：檢查變更、用 commit 範本 commit、以 builder 帳號 push、`body_lint.py pr` 通過後開 PR。
4. 與 org 標準的關係：這組模板不屬於 software_factory 或 org；是否提供給 software_factory 或放進 org 的 `.github` repo 當預設，由使用者決定，skill 不自行套用（見 `templates.md`）。

## init 框架與標記（#250）

init 的入口是 `python3 -I herdr-tracks/tools/init.py --ws <ws>`：逐項檢查、列出每個項目目前是已完成（done）、缺少（missing）或衝突（conflict），**預設 dry-run，不寫任何東西**。要寫入必須明確同意：`--apply --yes`；只有 `--apply` 沒有 `--yes` 會被拒絕並印出修正範例，只有 `--yes` 沒有 `--apply` 仍是 dry-run。引導式逐項詢問不在這一版（#252），use 預檢標記也不在這一版（#251）。

**行為規則：**
- 冪等：只補**缺少**的項目；已完成的略過；已存在但內容不同的列為衝突並附差異，**不覆蓋**，由使用者決定。重跑一次沒有任何變更（包含標記檔本身不重寫）。
- 一個項目寫入失敗不影響其他項目，結束碼為 1；拒絕或錯誤（未同意、ws 不存在、項目名稱不存在、ws 在 git 工作樹內）結束碼為 2。
- skill 自己的設定、政策檔、hook 腳本、狀態一律放 `<ws>` 底下，**不進 repo 歷史**。只有 issue 表單與 PR 模板經 PR 進 repo（沿用 `init_templates.py`：另建 worktree 與分支，不 commit、不 push）。

**強制點（程式強制，不靠提示）：**

| 規則 | 強制點 | 繞過時 |
|---|---|---|
| 無同意不寫入 | `init.require_consent`：只有布林 `True` 算同意；`run`、`apply_item`、`Context.write_text`、`write_marker` 各自檢查 | 丟 `ConsentRequired`，訊息附原因與 `--apply --yes` 範例，不留任何檔案 |
| 不寫進 git 工作樹 | `init.ensure_outside_git`：在 `run` 入口與每次 `write_text` 呼叫；以最近的既有祖先執行 `git rev-parse` 判定（含 `.git` 內、符號連結、`GIT_DIR` 環境變數） | 丟 `UnsafeLocation`，訊息附原因與改用不在 repo 內的 `--ws` 的範例；`write_text` 另拒絕 `<ws>` 以外的路徑 |

信任設定寫在家目錄的 agent 設定檔（`~/.claude.json` 等），不是 skill 的檔案，不受 git 工作樹檢查約束，仍受同意與 init 角色範圍（只信任 ws 與 ws/src）約束。

**項目註冊表介面（後續 issue 掛入項目的方式）：** 每個項目是一個 `init.Item`，由 `init_items.PROVIDERS` 載入並以 `init.register` 登錄，不需要改框架。

| 欄位 | 內容 |
|---|---|
| `name` | 小寫英數、`-`、`_`，以字母開頭；全註冊表唯一（重複拒絕） |
| `version` | 項目版本號，>= 1 的整數；寫入標記，項目內容改版時遞增 |
| `check(ctx)` | 只讀，回傳 `init.Status(state, detail, diff)`；`state` 是 `done`／`missing`／`conflict`。丟例外或回傳不認得的狀態一律視為 conflict，絕不當作 done |
| `question` | 引導問題文字（本版只在 dry-run 顯示；逐項詢問由 #252 實作） |
| `apply(ctx)` | 寫入動作，只在 `missing` 且使用者同意後被呼叫。寫 `<ws>` 下的檔案一律用 `ctx.write_text(path, text)`（預設不覆蓋，自帶同意與位置檢查）；`ctx` 有 `ws`、`home`、`options` |
| `writes_repo` | 預設 False；只有經 PR 進 repo 的項目（issue-pr-templates）為 True，且它不經 `write_text`，走 `init_templates` 的工作分支 |

內建項目放在 `tools/init_items.py` 的 `builtin_items()`：`trust`（沿用 `trust.py`，init 角色範圍）與 `issue-pr-templates`（沿用 `init_templates.py`；工作分支已建立但尚未合併時算 done 並註明待以 PR 提交，所以重跑不會報「分支已存在」）。其餘項目由後續 issue 掛入：在自己的模組寫一個回傳 `init.Item` 清單的函式，加進 `init_items.PROVIDERS`（唯一的載入點，命令列與註冊表都會看到，不改框架；名稱與既有項目重複會被拒絕）。`init.register(item, registry=清單)` 是底層介面，測試用它傳入隔離的清單；`init.reset_registry()` 讓全域註冊表在下次使用時重新載入 PROVIDERS。

**標記檔 `<ws>/.herdr-tracks/init.json`：**

```json
{"schema": 1, "skill_version": "0.1.0", "updated_at": "<ISO 時間>",
 "items": {"<name>": {"version": 1, "state": "done", "completed_at": "<ISO 時間>"}}}
```

- `skill_version` 取自 `herdr-tracks/VERSION`；`init.compare_versions(a, b)` 以數字比較 X.Y.Z（供 #251 判斷版本落後；不是 X.Y.Z 回傳 None）。
- 未完成（missing、conflict）的項目 `completed_at` 為 null；已完成的項目沿用原完成時間，所以第二次執行不改檔。
- 損毀（無法解析、頂層缺欄位或型別錯、schema 不符）時：`load_marker` 回傳 `status: corrupt` 且不含任何項目，**不當作已完成**；項目仍照 `check` 的實際結果判定；同意寫入時先備份為 `init.json.corrupt-<時間>` 再重建。個別壞掉的項目記錄丟棄並列在 `problems`。

## use 預檢（#251）

init 完成後，issue team 啟動前由 `tools/use_check.py` 唯讀讀取上述標記，缺項就停下；與 `init.py` 的分工、結束碼與 `[init] outdated` 設定見 `preflight.md`「use 預檢」。
