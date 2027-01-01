# 初始設定流程：model 與 effort（init 階段）

給 `/tdd-workflow-init` 的設定階段使用（#117）。目標：每個角色的 model 與 effort 都由使用者決定；使用者沒有任何輸入時，主動詢問並提供建議。

## Claude 工作區狀態列

閒置的 Claude session 也會定時執行狀態列指令。多個 session 同時更新會增加 CPU 負載。init 的 `status-line` 項目會列出目前的更新間隔和工作區設定檔路徑。工作區省略秒數時仍沿用個人設定，因此同意後會在 `<ws>/.claude/settings.json` 保留生效的指令，將 `statusLine.refreshInterval` 設為 86400 秒（一天一次）。個人設定不變。這適用於從工作區啟動的 coordinator 和 lead，透過 `--add-dir` 加入工作區的 worker 不受影響。

套用前請記下工作區原有的 `statusLine`。要還原時只恢復該欄位，原先沒有就移除整個 `statusLine`，保留 hooks 和其他設定。下次 init 可選 `e` 逐項確認，在 `status-line` 選 `n` 並確認儲存，之後就不再詢問。若要重新選擇，移除 `<ws>/.herdr-tracks/settings/status_line.json` 後重跑 init。

## 派工用的 herdr space

建立 space 需使用者同意（#690）。請使用者在 init tab 的互動終端機親自回答。agent 不得代答、送入預填答案或執行 `herdr workspace create`。偵測到 agent 環境（如 `HERDR_TRACKS_AGENT`、`CLAUDECODE`、`CODEX_THREAD_ID`）、非終端機輸入或 Linux 的 `script` 包裝時，init 不建立 space，並提示使用者回到 init tab。

互動式 init 列出現有 space。按 Enter 採用工作區同名的 `<name>_ws`，也可輸入其他名稱。名稱不存在時，只有同意建立並在最後確認套用，才會建立 space 並把名稱存到 `<ws>/.herdr-tracks/settings/herdr_space.json`。同名多筆時請先改名或選用其他唯一名稱。

略過這題仍可沿用原有派工方式，use 預檢會列出警告。已儲存的名稱查無唯一對應時會停止派工。請使用者恢復唯一的同名 space，或由使用者將原設定檔移到備份位置後重跑互動式 init 重新選擇。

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

注意：codex 目前不能指定 effort；該角色只建議 model（或用預設）。

## 呈現方式

- 先說明「不指定就是用預設值」，讓使用者知道什麼都不選也能執行。
- 一次問完，不逐角色連問；建議值用表格列出，使用者可以只改其中幾列。
- 詢問與回答的結果，記錄在該 issue 的決策留言（依 #16、#124），不只留在對話裡。

## ws 層 harness 與目標 repo（#622）

依 #620 決策與 #621 實測，harness 放在 `<ws>` 這層，目標 repo 只放 repo 本身的內容；init 對目標 repo 沒有任何寫入。

- **項目 `target-repo` v1（引導式）**：目標 repo 是 `<ws>` 的哪個直接子目錄，答案寫在 `<ws>/.herdr-tracks/settings/target_dir.json`。`<ws>/src` 是 git repo 頂層時提示「發現 `<ws>/src`，是否使用它當目標 repo？」，Enter 採用，輸入其他名稱改用該目錄；沒有 `src` 時沒有預設、一定要輸入。值必須是 git repo 頂層、不得含 `..` 或 `/`，也不得是保留名稱（`worktree`、`.box`、`.herdr-tracks`、`.agents`、`.claude`、`.codex`、`.github`）；不合格在輸入時就拒絕，`write_answers` 也再驗一次。非 TTY 只列為待回答題目，不猜答案。其他程式一律以 `shared/target.py` 讀這份紀錄（沒有紀錄時為 `src`，紀錄不合法時報錯）：init、trust、use_check、lead_run、cleanup、`worktree-add.sh`／`worktree-prune.sh`、commit_tdd、preflight、herdr_drive；政策檔新增 `{target}` 佔位。
- **項目 `ws-harness` v1**：寫入 `<ws>/AGENTS.md`（來源 `templates/ws/AGENTS.md`）與 `CLAUDE.md` 連結、`<ws>/.agents/skills/{tdd-workflow,tdd-workflow-init}` 與 `<ws>/.claude/skills` → `../.agents/skills`、`<ws>/.claude/settings.json`、`<ws>/.codex/hooks.json`（兩者都是 Bash matcher 的 PreToolUse）、`<ws>/.agents/hooks.json`（agy 的具名格式、matcher `run_command`），以及 `<ws>/.herdr-tracks/app/`（`hooks`、`gates`、`shared`、`use`、`tools`、`sandbox`、`init/i18n`、`VERSION`、`policy.default.toml`、`worktree-tools/scripts` 的副本與記錄 clone 位置的 `source.json`；來源可執行的檔案安裝後也可執行，#657）。hook 指令一律是 `python3 -I <ws>/.herdr-tracks/app/hooks/<hook>` 的絕對路徑，不用 `$CLAUDE_PROJECT_DIR`（worktree 中它是 worktree 本身）。安裝方式由 `shared/ws_harness.py` 的 `SKILL_INSTALL` 決定（預設 `copy`；改成 `link` 就改為連到 software_factory 的 `.agents/skills`）。你自己的同名檔內容不同時為 conflict，不覆蓋；`.herdr-tracks/app` 由 init 管理，落後時整份更新，安裝來源已沒有的檔案在 apply 時移除；`harness.json` 記錄 skill、hook 設定與 app 每個檔案的雜湊，沒記到的檔案讓項目維持未完成（#638）。use 預檢以同一份清單比對安裝內容，落後時回報 outdated（見 `tdd-workflow` 的 `references/preflight.md`）。
- **升版（#628）**：apply 後把 init 管理的檔（非 app、非連結）的 sha256 與權限位元記在 `<ws>/.herdr-tracks/harness.json`。之後內容不同時，紀錄與目前檔案的雜湊、權限位元都相符（你沒改過）就在預覽列為「會更新」，同意後覆寫並更新紀錄；你改過的檔（或紀錄缺失、損毀、沒有該檔、權限位元不同）仍是 conflict，不覆蓋，`--json` 的 diff 附差異。被刪除的檔視為缺少並重新寫入。內容已是新版但沒有紀錄時只補紀錄（舊工作區重跑一次 init 即補上）。有任一 conflict 時整個項目停在 conflict，其他檔也先不更新。
- **hook 設定檔逐項合併（#1157）**：`.claude/settings.json`、`.codex/hooks.json` 與 `.agents/hooks.json` 在 `harness.json` 或保留記錄中有記錄時，改過也不算 conflict。init 以事件、matcher 與指令識別標準 hook，缺少的補上，改版的更新，已移除的拿掉，其他內容保留。兩份記錄的 `hooks` 列出安裝時的標準項目，供下次判斷哪些已移除。都沒有這份清單時，`<ws>/.herdr-tracks/app/hooks` 底下的指令一律視為標準項目。沒有記錄的同名檔仍是 conflict。
- **codex 的 hook 信任**：init 的 `trust` 項目列出新增或變更的產品 hook。使用者在終端機確認後，init 將 `trusted_hash` 寫入 `~/.codex/config.toml` 的 `hooks.state`。雜湊變更需重新確認，agent 不代為同意。
- **信任範圍**：claude 寫 `<ws>` 與目標 repo；codex 只寫 `<ws>`（以 `project_root_markers` 啟動時 worktree 以 `<ws>` 判定）；agy 寫 `<ws>` 與目標 repo，worktree 照舊由 lead 逐一寫入。
- **模板 `issue-pr-templates` v2**：寫到 `<ws>/.github/`，不建立分支或 worktree，也不對目標 repo 開 PR。已沒有任何項目設 `writes_repo`。
- **版本契約**：新增必備項目 `target-repo`、`ws-harness`，模板項目升 v2，skill 版本升為 0.7.0；舊標記要重跑 init 一次。
- **不含**：coordinator／lead 從 `<ws>` 啟動與 worker 帶 harness 參數（#620 sub-issue 3）、use 預檢的 harness 判定（sub-issue 4）、移除 software_factory repo 內的 harness（sub-issue 5）。

## 登錄工作區的工具（#1225）

工作區寫入保護（`hooks/ws_policy_guard.py`）預設只放行 init 安裝的程式與固定的測試指令。工作區自己的工具由使用者登錄後，coordinator 與 lead 才能以 Bash 或 Monitor 執行。

請使用者在終端機執行下列指令。登錄與移除會先列出路徑、執行程式、角色與雜湊，輸入 `y` 才寫入。agent 環境或非終端機一律拒絕。

```bash
python3 -I <clone>/herdr-tracks/init/init.py --ws <ws> --register-tool tools/remote_test.sh --interpreter bash --role lead --role coordinator
python3 -I <clone>/herdr-tracks/init/init.py --ws <ws> --list-tools
python3 -I <clone>/herdr-tracks/init/init.py --ws <ws> --remove-tool tools/remote_test.sh
```

1. 路徑以 `<ws>` 為準，只接受相對路徑，不可含 `..`、空白、shell 字元或符號連結。工具檔有其他硬連結時不能登錄，也不能執行。
2. `--interpreter` 只接受 `bash` 或 `"python3 -I"`。`--role` 只接受 `coordinator` 或 `lead`，可重複指定。
3. agent 從 `<ws>` 以固定寫法執行，例如 `bash tools/remote_test.sh status`。串接的其他指令與重新導向仍依原規則檢查。
4. 未登錄、角色不符、檔案內容改變或路徑經符號連結改變時會拒絕，訊息寫明原因。修改工具後，請使用者確認內容並重新登錄。
5. agent 不能修改、搬移或刪除已登錄的工具檔。Claude 一律掛載 `ws_policy_guard.py`。Codex（`Bash`、`apply_patch`）與 agy（`run_command`、`write_file`、`edit_file`）只在有登錄工具時掛載，掛載後的指令規則與 Claude 相同。
6. 登錄第一個工具時，init 在同一次操作加入上述 hook，並在 Codex 完成信任，只信任這次加入的 hook。移除最後一個工具時還原設定。
7. 升級沿用目前的登錄狀態，沒有登錄工具時 Codex 與 agy 的 hook 設定不變。已安裝的保護程式與 `<clone>` 的版本不同時不能加入 hook，請先升級 `ws-harness`。

登錄記錄存放在 `<ws>/.herdr-tracks/tools.json`，升級後保留。沒有登錄任何工具時，init 不會詢問。

**限制：** 保護程式只檢查執行工具的指令，不檢查工具執行後自行寫入的位置，也不檢查工具再呼叫的其他檔案。登錄前請確認工具內容。

## 資料夾信任（#160）

claude、codex、agy 第一次在某個資料夾啟動都會問「是否信任」，在 herdr pane 內會讓 agent 卡住。init 階段要處理。

| CLI | 信任記錄 | 格式 |
|---|---|---|
| claude | `<home>/.claude.json` | `projects["<絕對路徑>"].hasTrustDialogAccepted = true` |
| codex | `<home>/.codex/config.toml` | `[projects."<絕對路徑>"]` 下 `trust_level = "trusted"` |
| agy | `<home>/.gemini/antigravity-cli/settings.json` | 頂層 `trustedWorkspaces`（字串清單） |

流程：

1. 要信任的路徑只有 `<name>_ws` 與 `<name>_ws/src`（lead 的工作目錄）。claude 與 codex 的信任以 **git repo 根**為單位（#168、#389 實測）：信任 `src` 就涵蓋它的所有 linked worktree，但信任上層 `<name>_ws` 不涵蓋 `src`（git repo 另算）。所以這兩個 CLI 不逐一寫入 worktree；agy 見下方「每個 worktree 各自信任」。
2. 先 dry-run：`python3 <ws>/.herdr-tracks/app/shared/trust.py --role init --ws <ws 絕對路徑> --path <ws 絕對路徑>`（以及 `--path <ws>/src`），列出將修改的檔案與內容，**不寫入**。
3. 問使用者是否同意；同意才加 `--apply`。寫入前備份到工作區內的 `<ws>/.herdr-tracks/backups/<設定檔名>.bak-<時間>`（不留在家目錄，#389；所以 `--apply` 一定要給 `--ws`）、冪等（已信任不動）、保留其他設定；設定檔無法解析時不覆蓋。
4. 不寫任何 token，工具只動信任相關的鍵。
5. 實際寫入的位置記在 `<ws>/.herdr-tracks/init.json` 的 `trust` 項目（`paths: [<ws>, <ws>/src]`，項目 v2）。

**信任範圍的強制方式（#389）：** init 只寫 `<ws>` 與 `<ws>/src` 並記進 `init.json`；該工作區已有多餘的紀錄（claude、codex 在 `<ws>` 之下除了 `src` 的任何紀錄，agy 除了 `worktree/<issue>/<slug>` 以外的紀錄）時，trust 項目為 conflict，init 不自動刪除，由使用者以 `trust.py --remove` 移除後重跑。`preflight.py` 的「信任範圍」列比對同樣的規則，並確認 `init.json` 記錄了這兩筆；手動加 worktree 紀錄或刪掉 `init.json` 的紀錄，預檢都會失敗。

**角色分權（#180）：** 信任記錄的寫入權限依角色分開，與你同意的範圍一一對應（範圍定義在政策檔 `[trust]`，`policy.decide_trust` 判定）：

| 角色 | 可信任的路徑 | 方式 |
|---|---|---|
| owner（init，一次性同意） | `<name>_ws` 與 `<name>_ws/src` | `trust.py --role init --ws <ws> --path …`，預設 dry-run，`--apply` 才寫入 |
| issue lead | 自己建立的 `<name>_ws/worktree/<issue>/<slug>`（恰好兩層；只寫 agy，claude、codex 由 `src` 涵蓋而略過，#389；舊結構的 `.worktree/<名稱>` 只能移除記錄，不能再寫入） | `worktree-add.sh` 與 `cleanup.py` 以 `--role lead` 呼叫；不可動 `src` 與工作區根 |
| coordinator、builder、tester、reviewer、researcher | 無 | 一律拒絕（結束碼 2） |

沒給 `--role` 且沒給 `--auto-config` 時視為 owner 手動執行（舊行為，不限路徑，但 `--apply` 仍要 `--ws` 決定備份位置）；`--auto-config` 一律以 lead 執行；`--role init`、`--role lead` 需要 `--ws`（或 `--auto-config` 設定檔的 `[workspace] ws_dir`）。lead 啟動前 `lead_run.py` 會確認 `src` 已信任，沒信任就回報 blocked（`reason=trust_folder`）並指向 init 補法，不自己寫。這是政策層的輔助防線，真正的隔離由 docker 沙箱（#154）提供。

**每個 worktree 各自信任（#168；#389 起只有 agy）：** 在設定檔 `[trust]` 設 `auto_worktrees = true`，代表你同意工具在 `roots`（預設整個 `<name>_ws`，#180）之下建立 worktree 時，對該 worktree 路徑自動寫入信任記錄。做法：
- 建立 worktree 前設定 `HERDR_TRACKS_CONFIG=<設定檔路徑>`，`worktree-add.sh` 建好後呼叫 `trust.py --auto-config`；`auto_worktrees` 預設 false，沒開就不寫，只提示「此路徑尚未信任」。
- 路徑不在 `roots` 之下（含 `..` 逃逸）一律拒絕；寫前備份、冪等；失敗只警告，不影響 worktree 建立。
- 清理時（`cleanup.py --trust-script`）移除該 worktree 的信任記錄（精確比對，不動上層與其他路徑）。
- 實測紀錄（#389）：codex（0.173.0）以拋棄式 `CODEX_HOME` 加假 API key 互動啟動，信任 `src` 後在 linked worktree 不再詢問，提示也寫明信任會套用到 repo 根；信任 `<ws>` 時在 `src` 與 worktree 仍會詢問。agy（1.5.25）登入畫面先於信任提示，設定目錄只能靠覆寫 `HOME` 搬移，無法在不碰真實全域狀態下實測，所以 agy 維持逐一寫入 worktree、清理時移除；claude、codex 不寫 worktree，清理時仍會移除舊版留下的 worktree 紀錄。

**無法預先信任時：** 沒有找到各 CLI 可預先信任的命令列旗標（`--add-dir` 是授權額外目錄，不等於信任）。若仍遇到提示，由 driver 偵測 pane 內的信任提示並以 blocked（exit code 3）回報，**不自動按鍵確認**，由使用者決定。

**傳遞（#174）：** 你不需要手動設定 `HERDR_TRACKS_CONFIG`。`coordinator.py dispatch` 啟動 lead 時會帶入，`lead_run.py` 建立與清理 worktree 時也以 `--config` 為準帶入；直接手動執行 `worktree-add.sh` 時才需要自行設定。

## init 建立 issue 與 PR 模板（#228）

init 以 `init_templates.py` 比對模板，dry-run 可預覽差異。即使套用（`--apply`），也不覆蓋本機修改，不動目標 repo 的預設分支或 org 預設模板。來源與 GitHub 使用方式見 tdd-workflow 的 `references/templates.md`。

使用者在終端機執行 `python3 -I <clone>/herdr-tracks/init/init.py --ws <ws>`，確認 `issue-pr-templates` 後，init 在 `<ws>/.github` 補齊缺檔並更新未經修改的舊版模板。若有本機修改，先列出衝突。安裝雜湊記在 `<ws>/.herdr-tracks/template-hashes.json`。這一步不建立工作分支或 PR。

## init 框架與標記（#250）

init 的入口是 `python3 -I <clone>/herdr-tracks/init/init.py --ws <ws>`：逐項檢查、列出每個項目目前是已完成（done）、缺少（missing）或衝突（conflict），**無 TTY 時只 dry-run，不寫任何東西**。dry-run 文字輸出每項最多兩行（一行狀態與動作、一行說明，多行說明收成一行），不列原因與 diff，互動模式與指令說明只在結尾列一次；完整內容（question、diff）在 `--json`（#456）。使用者在終端機（TTY）直接執行即進入互動模式（見「init 互動模式（#275）」）；`--apply --yes` 只保留給非互動腳本（CI、自動化），agent 環境一律拒絕；只有 `--apply` 沒有 `--yes` 會被拒絕並印出修正範例，只有 `--yes` 沒有 `--apply` 不產生寫入。缺少且需要使用者提供值的項目走「引導式設定」（見下一節，`init/guided.py`）；use 預檢標記不在這一版（#251）。

**行為規則：**
- 冪等：只補**缺少**的項目；已完成的略過；已存在但內容不同的列為衝突並附差異，**不覆蓋**，由使用者決定。重跑一次沒有任何變更（包含標記檔本身不重寫）。
- 一個項目寫入失敗不影響其他項目，結束碼為 1；拒絕或錯誤（未同意、ws 不存在、項目名稱不存在、ws 在 git 工作樹內）結束碼為 2。
- skill 自己的設定、政策檔、hook 腳本、狀態一律放 `<ws>` 底下，**不進 repo 歷史**。

**強制點（程式強制，不靠提示）：**

| 規則 | 強制點 | 繞過時 |
|---|---|---|
| 無同意不寫入 | `init.require_consent`：只有布林 `True` 算同意；`run`、`apply_item`、`Context.write_text`、`write_marker` 各自檢查 | 丟 `ConsentRequired`，訊息附原因與正確做法（使用者在終端機執行互動模式；非互動腳本才用 `--apply --yes`），不留任何檔案 |
| 不寫進 git 工作樹 | `init.ensure_outside_git`：在 `run` 入口與每次 `write_text` 呼叫；以最近的既有祖先執行 `git rev-parse` 判定（含 `.git` 內、符號連結、`GIT_DIR` 環境變數） | 丟 `UnsafeLocation`，訊息附原因與改用不在 repo 內的 `--ws` 的範例；`write_text` 另拒絕 `<ws>` 以外的路徑 |

信任設定寫在家目錄的 agent 設定檔（`~/.claude.json` 等），不是 skill 的檔案，不受 git 工作樹檢查約束，仍受同意與 init 角色範圍（只信任 ws 與 ws/src）約束。

**項目註冊表介面（後續 issue 掛入項目的方式）：** 每個項目是一個 `init.Item`，由 `init_items.PROVIDERS` 載入並以 `init.register` 登錄，不需要改框架。

| 欄位 | 內容 |
|---|---|
| `name` | 小寫英數、`-`、`_`，以字母開頭；全註冊表唯一（重複拒絕） |
| `version` | 項目版本號，>= 1 的整數；寫入標記，項目內容改版時遞增，內容改變而未升版時 init 會失敗。`ws-harness` 不適用，版本維持 1（#1053） |
| `check(ctx)` | 只讀，回傳 `init.Status(state, detail, diff)`；`state` 是 `done`／`missing`／`conflict`。丟例外或回傳不認得的狀態一律視為 conflict，絕不當作 done |
| `question` | 引導問題文字（逐項確認流程的單行提問；dry-run 不再逐項列出，#456） |
| `apply(ctx)` | 寫入動作，只在 `missing` 且使用者同意後被呼叫。寫 `<ws>` 下的檔案一律用 `ctx.write_text(path, text)`（預設不覆蓋，自帶同意與位置檢查）；`ctx` 有 `ws`、`home`、`options` |
| `questions` | 預設空。非空代表這個項目的值只能由使用者在 TTY 回答：`init.py` 把缺少的列為 `action: ask`、**不呼叫 apply、不代寫**，改由 `guided.py` 詢問（見下一節） |
| `writes_repo` | 預設 False，內建模板項目也使用這個預設值 |

內建項目放在 `init/init_items.py` 的 `builtin_items()`：`trust`（沿用 `trust.py`，init 角色範圍）與 `issue-pr-templates`（以工作區檔案與安裝雜湊判斷狀態）。其餘項目由後續 issue 掛入：在自己的模組寫一個回傳 `init.Item` 清單的函式，加進 `init_items.PROVIDERS`（唯一的載入點，命令列與註冊表都會看到，不改框架；名稱與既有項目重複會被拒絕）。`init.register(item, registry=清單)` 是底層介面，測試用它傳入隔離的清單；`init.reset_registry()` 讓全域註冊表在下次使用時重新載入 PROVIDERS。

**標記檔 `<ws>/.herdr-tracks/init.json`：**

```json
{"schema": 1, "skill_version": "0.1.0", "updated_at": "<ISO 時間>",
 "items": {"<name>": {"version": 1, "state": "done", "completed_at": "<ISO 時間>"}}}
```

- `skill_version` 取自 `<clone>/herdr-tracks/VERSION`；`init.compare_versions(a, b)` 以數字比較 X.Y.Z（供 #251 判斷版本落後；不是 X.Y.Z 回傳 None）。
- 未完成（missing、conflict）的項目 `completed_at` 為 null；已完成的項目沿用原完成時間，所以第二次執行不改檔。
- 曾安裝成功的項目在更新失敗、跳過、衝突或未升版時，`state` 記為實際狀態，另以選填欄位 `baseline`（`version` 與選填的 `fingerprint`）保留上次成功安裝的版本與指紋。下次升版檢查以 `baseline` 為準，完成後移除（#1053）。
- 損毀（無法解析、頂層缺欄位或型別錯、schema 不符）時：`load_marker` 回傳 `status: corrupt` 且不含任何項目，**不當作已完成**；項目仍照 `check` 的實際結果判定；同意寫入時先備份為 `init.json.corrupt-<時間>` 再重建。個別壞掉的項目記錄丟棄並列在 `problems`。

## init 互動模式（#275）

使用者在終端機（stdin 與 stdout 都是 TTY）直接執行 `python3 -I <clone>/herdr-tracks/init/init.py --ws <ws>`（不加旗標）即進入互動模式；寫入的同意**只能來自這個 TTY 輸入**。

**預設流程：一次說明、一次確認（#400，`init.interact_all`）：** 這些項目都是 tdd-workflow 必要的設定，不是選配，所以預設不逐項詢問：

1. 先顯示精簡計畫：每個要寫入的項目只佔一行（`[項目] 寫入什麼、寫到哪裡`；高風險項目在同一行標註；#425 的豁免清單也在該項的那一行），不列原因、diff 或每題說明（#445），以及 `init.json` 標記。已完成的項目（例如沙箱未啟用時的沙箱項目）只計數、不列出；衝突與需要手動處理的項目（`manual_only`）另列在「不包含」，每項一行附上使用者要做的事，不算在全部套用裡。
2. 需要數值的題目（例如 issue-lint-since）在同一輪詢問，每題一行：`題目 [預設]（可選值）> `，直接按 Enter 採用方括號內的預設，或輸入其他值；`/skip` 的說明只在回答區開頭列一次（#445）。驗證失敗才連同錯誤顯示該題規則並重問。高風險項目（`explicit_consent`）也在同一輪單獨詢問，一行 `[項目] 題目 [y/n/s] > `，必須親手輸入（Enter 不算），不會被最後的 y 代替。例外有兩種（#1146）：有原因草稿的 `same-vendor-override` 併入最後的確認；合併安裝與委託時，沒有題目的高風險項目（例如沙箱映像）在計畫的同一行標示高風險，與其他項目共用同一次親手輸入的 yes。分工、自動切換與同家兼任的題目，會先用三行列出現在的情況、同意後與不同意的後果，再顯示題目（#1146）。
3. 最後只問一次「全部套用？[y/N]」：只有 y（或 yes）才寫入；Enter、N、EOF 與其他任何輸入都不寫入（結束碼 3）。輸入 `e` 改走下面的逐項確認流程（進階選項，行為與 #400 之前相同）；已輸入的數值不沿用，逐項流程會重新詢問。
4. 非 TTY 與 `HERDR_TRACKS_AGENT` 在讀任何輸入前拒絕（與逐項流程相同）；無 TTY 時 `main` 只輸出 dry-run 與待回答清單。強制方式：`tests/test_init_single_confirm.py`（模擬 TTY 與真 pty；繞過測試：非 TTY 輸入 y、空輸入、N、EOF 皆不寫入）。

**逐項確認流程（在「全部套用？」輸入 `e`；`init.interact`）：**

1. 先顯示整份計畫（每個項目是已完成、缺少或衝突），每項最多兩行：一行狀態與動作、一行說明（多行說明收成一行），不列原因與 diff（#456；與 dry-run 相同）。
2. 逐項詢問缺少的項目（#290）：每項一行 `[項目] Item.question [Y/n/s] > `，選項 y／n／跳過（y 同意、n 不要、s 跳過），**只按 Enter 等同 y**；亂打（不是 y、n、s、空白）不算同意，會連同選項說明重問；輸入結束（EOF）視為跳過。引導式題目（`guided.Question`，含 #242 的 issue-lint-since 預設值函式）接著提問，沿用 guided 的單行提問（#445）、預設（Enter 採用方括號內的值）、驗證與重問、`/skip`（說明在開頭列一次）。
3. 最後預覽「將寫入的位置與內容」（各項目一行寫入說明、不列 diff（#456）、`<ws>/.herdr-tracks/settings/<鍵>.json` ← 值、`init.json` 標記），使用者確認才寫入（提示 `[Y/n]`，只按 Enter 或輸入 y 才寫入，其他任何輸入都不寫；EOF 不算）並更新 `init.json`。
4. 跳過或不要的項目在標記記為 missing，不阻擋其他項目；全程冪等、不覆蓋既有檔案、遵守 outside-git（沿用 `Context.write_text`、`ensure_outside_git`）。重跑時已完成的項目不再詢問。

結束碼：0 沒有缺少或衝突的項目；1 有項目寫入失敗；2 拒絕或錯誤；3 仍有缺少或衝突的項目（互動後有跳過或沒同意、有衝突待使用者處理，或無 TTY 列出待回答清單）。`--apply --yes` 之後仍有缺少或衝突的項目（需使用者回答、manual、只限互動或衝突）同樣回 3 並列出項目，與 use 預檢一致（#501、#509）。

**Enter 預設與高風險例外（#290）：**

- Enter 預設只在 TTY 生效（互動模式本來就只接受 TTY 輸入）：非 TTY、`HERDR_TRACKS_AGENT`、管線輸入維持拒絕；無 TTY 仍只 dry-run 並結束碼 3，不因 Enter 預設而代為同意；`--apply --yes` 規則不變。
- 例外：`Item` 與 `guided.Question` 的欄位 `explicit_consent`（預設 false）為 true 者是「高風險同意」，由程式強制：互動模式不接受 Enter、不套任何預設值（註冊時帶預設值即拒絕），提示為 `[y/n/s]`，必須親手輸入。`sandbox-consent` 的同意詞 `agree-non-rootless` 即是（Enter、y 都不算）。
- 新增同意詞型題目或項目必須設 `explicit_consent=True`；`tests/test_init_explicit_consent_scan.py` 以原始碼與註冊表掃描，忘了設就失敗。

**A 流程：用 `init_launch.py` 準備指令（#292）：** agent 先跑 dry-run 念出計畫，再執行 `python3 -I <clone>/herdr-tracks/init/init_launch.py --ws <ws> --config <config> --herdr`，把完整單行指令放進目前 herdr workspace 的 `init` tab 的輸入列（不按 Enter、不搶焦點；已有 `init` tab 就重用並開新 pane），請使用者切過去按 Enter；完成後以 `use/use_check.py` 驗證。預設 `--print` 只印單行指令；herdr 不可用時退回只印指令。腳本唯讀、不帶 `--apply`／`--yes`、不替使用者按 Enter，agent 環境可執行但不代同意；policy 對 `init.py --apply`／`--yes` 的 deny 不變。細節見 `install.md` 的「用 `init_launch.py` 準備 init 指令」。

**介面語系 `[init] lang`（#298）：** init 的提示、說明與錯誤訊息預設是繁體中文。要改成英文，在設定檔加：

```toml
[init]
lang = "en"        # "zh_TW"（預設，沒寫就是它）或 "en"
```

- 只看設定檔（`init.py`／`guided.py`／`init_launch.py` 的 `--config`，沒給時看 `HERDR_TRACKS_CONFIG`），**不讀系統 locale**（`LANG`、`LC_ALL` 不影響）；沒有設定檔也是 `zh_TW`。其他值會在標準錯誤警告並改用 `zh_TW`。
- 範圍：`init/` 全部、`shared/sandbox.py`、`shared/dockerenv.py`（沙箱預檢與 docker 守門的訊息）、`init_launch.py` 的輸出。按鍵字母（`[Y/n/s]`、`[y/n/s]`、`[Y/n]`、`/skip`、`agree-non-rootless`）、Enter 預設 y（#291）、結束碼、JSON 欄位名與旗標兩種語系都相同。
- 字串放在語系檔 `<clone>/herdr-tracks/init/i18n/zh_TW.toml` 與 `en.toml`（`en` 與 #292 的英文原文逐字相同），程式以鍵取字串（`shared/init_i18n.py` 的 `tr`）。兩份語系檔的鍵與佔位必須一致；萬一 `zh_TW` 缺鍵，該句退回英文並在標準錯誤警告。
- 強制（測試）：`tests/test_init_i18n.py` 檢查兩份語系檔鍵與佔位一致、原始碼用到的鍵都存在；`tests/english_scope.py` 掃描範圍內的程式檔與 `en.toml`，中文只允許出現在 `zh_TW.toml`。繞過測試：程式檔寫中文字串、語系檔少一鍵或多一鍵，都會失敗。

**互動模式與非互動旗標的差異：**

| | 互動模式（`init.py --ws <ws>`） | 非互動旗標（`--apply --yes`） |
|---|---|---|
| 誰用 | 使用者在終端機 | 非互動腳本（CI、自動化） |
| 同意從哪來 | TTY 輸入的 y（預設在「全部套用？[y/N]」一次；逐項確認時逐項與最後預覽各一次） | 旗標本身 |
| 引導式題目 | 同一輪列出建議值並提問（逐項確認時逐題提問） | 不寫（`action: ask`），仍要使用者回答 |
| agent 環境（`HERDR_TRACKS_AGENT`） | 拒絕（`guided.AgentRefused`，結束碼 2） | 一律拒絕（結束碼 2，附原因與正確做法） |
| 無 TTY | 只 dry-run 並列待回答清單，結束碼 3；管線輸入被忽略 | 照旗標寫入（agent 以外） |

**agent 不能代答的原因與強制點（程式與政策強制，不只靠文字）：** 旗標是任何程序都能傳入的，agent 帶 `--apply --yes` 等於替使用者按下同意，所以 issue team 的 agent 不得代答；同意必須是人在終端機打的字。

| 規則 | 強制點 | 繞過時 |
|---|---|---|
| agent 環境不得帶旗標 | `init.main` 偵測 `HERDR_TRACKS_AGENT`（`guided.is_agent`；`0`、`false`、空、未設不算）：帶 `--apply` 或 `--yes` 一律拒絕 | 結束碼 2，訊息附原因與正確做法（請使用者在終端機執行互動模式），不寫任何東西 |
| agent 環境不得互動答題 | `init.interact_all` 與 `init.interact` 在讀任何輸入前檢查，沿用 guided 的 `AgentRefused` | 結束碼 2；無 TTY 時 agent 仍可 dry-run 取得待回答清單轉述給使用者 |
| 同意只接受 TTY | `init.interact_all` 與 `init.interact` 要求輸入 `isatty()`；`main` 要求 stdin 與 stdout 都是 TTY | 否則 `guided.NotInteractive` 或改走 dry-run（結束碼 3）；管線、檔案、重導的輸入被忽略 |
| 旗標縮寫 | `init.py` 的 argparse 關閉縮寫（`allow_abbrev=False`） | `--app`、`--ye` 被拒（結束碼 2），不會躲過政策的字串比對 |
| 政策 deny | `policy.default.toml`：所有 agent 角色 deny 執行帶 `--apply` 或 `--yes` 的 `init.py`（沿用 #272 的 `_canon`：引號、多空白、tab、環境變數前綴、`env`、`python3 -I`、絕對路徑、`nohup`／`timeout` 前綴、`sh -c` 包裝都收斂後比對）；唯讀 dry-run（無 `--apply`）與 `--help` 放行 | check-command 結束碼 2，原因附正確做法 |

**限制（誠實記錄）：** 刻意配置偽 TTY（例如替 agent 開 pty 並自行送入 y）的人擋不住；政策的字串比對也擋不住把指令包成其他腳本再呼叫。這兩者屬於「有意繞過」，程式只防誤用與常見繞法，真正的隔離靠 docker 沙箱（#154）。

## 引導式設定（#252）

固定腳本檢查設定是否存在；缺少就逐題詢問**使用者**，值只來自使用者在 TTY 的輸入，agent 不猜值、不代答。入口：`python3 -I <clone>/herdr-tracks/init/guided.py --ws <ws>`（`--only <項目>` 限定項目、`--json` 讓無 TTY 輸出為 JSON）。init 的 dry-run 對這類項目顯示 `action: ask`，`init.py --apply --yes` 不會寫它們；使用者直接在終端機執行 `init.py --ws <ws>`（互動模式）時，這些題目會接在逐項詢問之後提問。

**流程：**

1. 固定腳本檢查：每題的答案檔 `<ws>/.herdr-tracks/settings/<設定鍵>.json`（內容 `{"key", "value"}`）是否存在且通過驗證。齊全 → done，不再詢問（冪等）；缺少 → missing；壞檔或值不合格 → conflict，不覆蓋、由使用者處理。
2. 有 TTY（stdin 與 stdout 都是 TTY）→ 逐題詢問：開頭列一次 Enter 與 `/skip` 的說明，之後每題一行 `題目 [預設]（可選值）> `（#445；角色鏈路題目的可選值是 claude/codex/agy，高風險同意題沒有預設並標註必須親手輸入）。有 `explain` 的題目會先列出三行說明（#1146）。答案經題目的 `validate` 驗證，格式錯誤才連同錯誤顯示該題說明（規則）並重問，不寫入。輸入 `/skip`（或輸入結束 EOF）跳過該題，該題維持缺少，下次再問；預設值不會因為跳過而被寫入。
3. 全部問完後先顯示「將寫入的檔案與值」，使用者輸入 y 同意才寫入（沿用 init 的同意、不覆蓋、outside-git 規則，經 `Context.write_text`）；不同意或輸入結束就什麼都不寫。
4. 沒有 TTY → 不猜、不套用預設，輸出「待回答的問題」清單（文字每題一行「- [項目] id: 題目 [預設] → 答案路徑」，預設僅供參考的說明只在清單開頭列一次、題目規則不列（#456）；或 `--json`：`pending`（含 help、default、path）、`exit_code`、`answer_with`）並以**結束碼 3** 結束，由使用者回答後再跑。管線輸入（`echo y | guided.py`）被忽略。
5. `HERDR_TRACKS_AGENT=1`（agent 環境，`0`、空、未設不算）下，即使有 TTY 也**拒絕互動答題**：結束碼 2，說明原因並指向修正（把問題轉述給使用者，由使用者自己執行）；無 TTY 時仍可列出清單供 agent 轉述。

結束碼：0 設定齊全或本次全部回答並寫入；2 拒絕或錯誤（agent 環境、ws 不存在或在 git 內、項目不存在）；3 仍有待回答的題目（無 TTY 列清單、跳過、或未同意寫入）。

**強制點（程式強制，不靠提示）：**

| 規則 | 強制點 | 繞過時 |
|---|---|---|
| 答案只來自 TTY | `guided.session` 要求輸入 `isatty()` 為真；`guided.py` 沒有任何帶入答案、預設或同意的旗標 | 非 TTY 丟 `guided.NotInteractive`，不讀輸入、不寫；多餘旗標被 argparse 拒絕（結束碼 2） |
| agent 不得代答 | `guided.session` 在讀任何輸入之前檢查 `HERDR_TRACKS_AGENT` | 丟 `guided.AgentRefused`（結束碼 2），設定不變 |
| 不套用預設 | 預設值只在 TTY 逐題詢問、使用者按 Enter 時採用；清單輸出的 `default` 只是提示 | 無 TTY 與 agent 路徑沒有採用預設的程式路徑 |
| 驗證後才寫入 | `guided.write_answers` 先驗同意、再逐題 `validate`、確認目標都不存在，全部通過才寫（全有或全無） | 驗證失敗丟 `ValueError`，不留任何檔案 |
| 位置與不覆蓋 | `write_answers` 經 `Context.write_text`：只寫 `<ws>` 下、不在 git 工作樹內、已存在不覆蓋 | `UnsafeLocation`／`InitError` |

限制：TTY 檢查擋得住管線、重導與一般 agent 工具呼叫，擋不住「刻意配置一個偽 TTY 的人」；它是防誤用而不是防惡意，真正的隔離由 docker 沙箱提供。上面「model 與 effort」流程在非互動時用預設值，是另一個項目的規則；引導式項目一律不套預設。

**題目註冊介面（後續 issue 掛入題目的方式）：** 在自己的模組寫一個回傳項目清單的函式，用 `guided.question_item(name, version, [guided.Question(...)], 問題文字)` 建立項目，加進 `init_items.PROVIDERS`。示範項目 `guided-demo` **只存在於測試與本文件範例**（`tests/guided_demo.py`，以 `tests/run_with_demo.py` 注入），不在內建註冊表：#251 的 use 預檢要求標記內所有已註冊項目都是 done，內建若有示範或空的引導式項目，標記就永遠無法完成。只有真實、需要使用者提供值的項目才掛進 PROVIDERS，使用者回答完才會 done。

| `guided.Question` 欄位 | 內容 |
|---|---|
| `id` | 題目 id；小寫英數、`-`、`_`，以字母開頭；全註冊表唯一 |
| `key` | 目的設定鍵；同樣的字元限制（不可含路徑）；答案存成 `<ws>/.herdr-tracks/settings/<key>.json`；全註冊表唯一 |
| `prompt`、`help` | 問題文字與說明；都必填。prompt 在詢問與待回答清單顯示；help 只在答案不合法時顯示，文字清單不列（`--json` 保留）（#445、#456） |
| `validate(原始字串)` | 驗證函式，回傳正規化後的值；格式錯誤丟 `ValueError`（訊息會顯示給使用者）。寫入前一定再驗證一次 |
| `default` | 可選預設值，必須通過 `validate`；只在 TTY 詢問時按 Enter 採用 |
| `explicit_consent` | 預設 false；true 為高風險同意，不接受 Enter、不套預設值（帶 `default` 註冊即拒絕），必須親手輸入（#290） |
| `explain(ws)`、`show(值)`、`more(ws)` | 可選（#1146）。`explain` 在題目前列出情況、同意後與不同意三行；`show` 取代「將寫入」的路徑與原始值；`more` 是輸入 `?` 才顯示的細節 |
| `draft_env` | 可選（#1146），提供 agent 草稿的環境變數名稱，須同時設定 `show` 與 `more`；草稿不是預設值，Enter 不採用 |

註冊時 `guided.validate_questions` 檢查以上欄位與重複（`init.register` 呼叫），壞宣告一律丟 `InitError`。檢查函式（`guided.status`）由 `question_item` 內建：看答案檔是否存在且通過驗證；項目不需要、也不能自行寫 `apply`（`question_item` 的 apply 永遠拒絕）。成本上限、git 身分、ruleset、記憶、docker 等項目由後續 issue 以此介面掛入。答案寫完後使用者重跑 `init.py --ws <ws>`（互動模式）會把該項目記為 done 並更新標記。

## 既有 issue 豁免門檻 issue-lint-since（#242）

內建的引導式項目 `issue-lint-since`：編號小於 `issue_lint_since` 的既有 issue 一併豁免 Test seams 與格式檢查（lead 與 `body_lint` 共用 `body_lint.is_exempt`）。

- **檢查：** `<ws>/.herdr-tracks/settings/issue_lint_since.json` 存在且值為 >= 1 的整數（字串存放）；壞檔判 conflict，不覆蓋。
- **缺少時是引導式問題：** 建議值＝`<ws>/src` 的 repo 目前最大的 issue／PR 編號加一，由唯讀 `gh issue list`、`gh pr list`（帳號取自設定檔 `[forge.accounts]` 的 admin，其次 lead；`init.py --config <設定檔>`、`guided.py --config <設定檔>` 或環境變數 `HERDR_TRACKS_CONFIG`；沒有設定檔或查詢失敗就不給建議值，不猜）算出，顯示給使用者確認。**不寫死**任何門檻（舊的 231 已移除）。
- **誰能寫：** 只有使用者在 TTY 按 Enter 或輸入數字並同意寫入；agent 環境（`HERDR_TRACKS_AGENT`）拒絕、`init.py --apply --yes` 不代寫、政策 deny agent 寫入 `<ws>/.herdr-tracks`（見 tdd-workflow skill 的 `references/boundaries.md`）。
- **非互動環境：** 照 #252 只輸出待回答清單（建議值僅供參考，不會自動採用），結束碼 3。
- **缺設定的程式內行為：** 不豁免（所有 issue 都檢查），lead 與 `body_lint` 在 stderr 警告並指向 `guided.py`；`use` 預檢也會因此項目缺少而停下（#236 use 缺項不啟動），答完後使用者重跑 `init.py --ws <ws>`（互動模式）更新標記。

## 沙箱同意 sandbox-consent（#280）

docker 沙箱啟用時，若 docker 不是 rootless（agent 容器背後是 root daemon，容器逃逸一次就等於整台機器），必須使用者明確同意才可繼續；同意記錄由程式檢查。

- 項目 `sandbox-consent` v1 是引導式題目項目。設定檔取自 `--config`（沒指定就不檢查沙箱，算完成）；**沒啟用沙箱、或 docker 是 rootless，一律算完成**，不問、不呼叫 docker。只有「啟用且不是 rootless」才缺少。
- 同意只能由使用者在終端機（TTY）互動模式親手輸入同意詞 `agree-non-rootless`：Enter、y、yes、大小寫不同都不算，沒有預設值。agent 環境（`HERDR_TRACKS_AGENT`）與非 TTY 輸入先於任何讀寫就被拒絕；`--apply --yes` 不會替它寫入（引導式項目 apply 永遠拒絕）；政策 deny agent 對 `<ws>/.herdr-tracks` 的寫入。
- 記錄是 `<ws>/.herdr-tracks/settings/sandbox_rootless_consent.json`，格式固定為 `{"key", "value"}`，value 是 `non-rootless:` 加上 daemon 指紋（綁定 ID、名稱、資料目錄、`DOCKER_HOST`）：換了 daemon、指到別的端點、daemon 重建，記錄就不符。init 不覆蓋既有記錄；不符或格式被動過時項目為 conflict，請使用者確認後自行刪除該檔再重做。
- 沙箱預檢（use 啟動前）**自己讀這個記錄驗證**，不信任 init.json 的 done；所以啟用沙箱後才換成非 rootless、或記錄被改，都會在啟動前停下（結束碼 7）。限制：同一個使用者身分、完全照格式偽造的檔案程式分辨不出來，靠政策與日後容器隔離（#154）擋；刻意配置偽 TTY 的人同樣擋不住。
- **版本契約**：新增必備項目 `sandbox-consent`（`shared/init_contract.py` 的 `REQUIRED_ITEMS`），skill 版本升為 0.2.0。舊標記沒有這一項，use 預檢會擋下並要求重跑 init 一次（沒啟用沙箱時該項直接完成，不會多問任何問題）；版本落後預設只警告（`[init] outdated`）。
- 建議改用 rootless docker：不需要同意，也是沙箱預設的前提。agent 不得代為輸入同意詞、寫記錄或帶旗標。

## 沙箱映像 sandbox-image（#281）

沙箱啟用時，agent 容器用的映像是「外包一層」：以使用者在 `[sandbox] base_image` 指定的映像為 `FROM`，只加 claude、codex、agy 三個 CLI（版本固定在 `<clone>/herdr-tracks/sandbox/versions.toml`）。日後改用 base 的 `devel-agent` stage 是另一個 issue，不在此處理。

- **內容**：`<clone>/herdr-tracks/sandbox/Dockerfile.agent` 只有 `ARG BASE_IMAGE`、`FROM ${BASE_IMAGE}` 與 `COPY` 三個執行檔；不含 docker、ssh、憑證、token（程式會檢查 Dockerfile 結構：基底不是 `${BASE_IMAGE}`、裝 docker 或 ssh、複製憑證路徑、`ADD`、token 類 `ENV` 都拒絕）。三個執行檔由 host 端程式下載並驗 sha512，放進 daemon 看得到的固定路徑 `<ws>/.box/sandbox-image` 後建置（`--pull=false --network none`，唯一建置參數是 `BASE_IMAGE`，不含 token 或登入檔），建完清掉該目錄。只支援 linux-x64。
- **`versions.toml`**：每個 CLI 一段，`version`（`X.Y.Z`，不接受範圍或 latest）、`url`（https 且含版本）、`sha512`、`member`；少一個 CLI、未固定、雜湊格式錯都是錯誤。
- **項目 `sandbox-image` v1**：`check` 唯讀，`docker image inspect` 檢查映像存在、標籤正確、版本相符：相符為 done，缺或落後（`outdated`）為 missing，標籤錯（有 `herdr-tracks.issue` 或沒有 `herdr-tracks.shared=1`）或 docker 查不到為 conflict；可重複執行，冪等（已相符不重建）。沒有 `--config`、沙箱未啟用、或 repo 沒有 devel stage（不適用）一律算 done，不呼叫 docker、不建置。
- **同意與強制方式**：只在 init **互動模式**（TTY）使用者輸入 y 並於預覽確認後才建置，程式強制：項目是 `interactive_only`（`init.run` 對它永遠不 apply，除非 `interact` 傳入 `apply_only`，所以 `--apply --yes` 只會回報 `refused` 與原因）、`apply` 自己再檢查同意與互動標記與 agent 環境、`interact` 先於任何讀寫拒絕 agent 環境與非 TTY、項目是 `explicit_consent`（Enter 不算）。繞過測試涵蓋：無 TTY、agent 環境、帶旗標、直接呼叫 apply，預期都不建置並說明原因。
- **標籤規則**：映像標 `herdr-tracks.shared=1`（另有 `herdr-tracks.base`、`herdr-tracks.cli.<名稱>`、`herdr-tracks.recipe` 記基底與版本），**不標 `herdr-tracks.issue=<n>`**。強制在 `shared/dockerenv.py` 的 `guard_args`：任何 `docker build` 沒有 `herdr-tracks.shared=1`、或帶 `herdr-tracks.issue` 標籤、或帶 token 類建置參數、`--secret`、`--ssh` 都在呼叫 docker 之前被拒；建完還會再檢查映像標籤，不符就回報失敗（不刪映像）。繞過測試：以假 docker 餵錯誤標籤設定，預期被拒。
- **共用映像不隨 issue 清理**：任何 issue 的清理都不得刪映像（不刪映像、不 `rmi`），刪映像只由使用者明確指令；本專案目前沒有 docker build／tag 的政策規則，也沒有清理腳本會對映像執行 `rmi`，往後新增清理時須沿用此規則並用正向標籤過濾（docker 的 `--filter` 不支援 `label!=`）。
- **版本更新流程**：更新版本視為決策。編輯 `versions.toml`（版本、url、sha512 一起改，經 PR），之後項目與預檢的 `agent-image` 檢查都會變成 missing（`outdated`），沙箱啟用時預檢停止；由使用者重跑 `init.py`（互動模式）同意重建。不會自動重建，舊映像也不會被刪。
- **版本契約**：新增必備項目 `sandbox-image`（`shared/init_contract.py` 的 `REQUIRED_ITEMS`），skill 版本升為 0.3.0；舊標記沒有這一項，use 預檢會擋下並要求重跑 init 一次（沒啟用沙箱時直接完成，不會多問）。
- **不含**：容器啟動與登入進容器（#282 launcher）；`extra_packages` 目前不接到映像建置，只有三個 CLI。

## 目標 repo 的 AGENTS.md agents-md（#333）

agent 自行判斷（#305）的原則來源是目標 repo 的 `AGENTS.md`。layout 慣例：`<ws>/src` 只有一份 `AGENTS.md`，`CLAUDE.md` 是指向它的符號連結。目標 repo 不一定要有 `AGENTS.md`：`AGENTS.md` 與 `CLAUDE.md` 都不存在時項目直接 done（不記雜湊），agent 只依 `<ws>` 層的 `AGENTS.md`，不要求對目標 repo 開 PR（#639）。

- **項目 `agents-md` v1**：`check` 唯讀（判定在 `shared/agents_md.py` 的 `inspect`，init 與 use 預檢共用）。`src` 不是 git repo 為 conflict；`AGENTS.md` 與 `CLAUDE.md` 都不存在為 done；以下任一情況為 missing：只有 `CLAUDE.md` 而沒有 `AGENTS.md`、是指向 repo 外的符號連結、不是一般檔案、空檔或只有空白；`CLAUDE.md` 不存在、是一般檔案、或是指向別處的符號連結。全部符合才 done。
- **init 不寫 repo**：缺少時提示用 PR 補上（一份 `AGENTS.md`＋`CLAUDE.md` 符號連結），再重跑 init。強制方式：項目是 `manual_only`，missing 時動作是「需手動處理」，`init.run`（含 `--apply --yes`）與互動模式都不 apply、不詢問 y/n，結束碼不因它變成寫入失敗；`apply` 本身也拒絕。
- **雜湊記錄**：done 時 init 把 `AGENTS.md` 的 `sha256:<hex>` 記在 `init.json` 該項目的 `fingerprint` 欄位（選填欄位，舊標記沒有也合法；有但不是非空字串視為無效記錄）。內容改變後重跑 init 會更新雜湊與完成時間。
- **use 預檢**：`use_check.py` 讀目前 `AGENTS.md` 的雜湊與記錄比對；內容改變、或不再符合上述規則時**只警告、不擋下**，提示檢視新原則後重跑 init 重新確認。沒有記錄雜湊時不比對。use 預檢仍然唯讀，不寫回 `init.json`（記錄只由 init 寫入）。
- **版本契約**：新增必備項目 `agents-md`（`shared/init_contract.py` 的 `REQUIRED_ITEMS`），skill 版本升為 0.4.0（#389 的 trust 項目 v2 再升為 0.5.0：舊標記沒有 `paths`，要重跑 init）；舊標記沒有這一項，use 預檢會擋下，重跑 init 即可（目標 repo 沒有 `AGENTS.md` 也不必補，#639）。
- **不含**：`AGENTS.md` 的內容品質（只檢查存在、非空與連結）。

## 角色鏈路 role-chain 與同廠牌覆寫 same-vendor-override（#414）

依 #141 owner 決定的新 TDD 鏈路（鍵與規則見 tdd-workflow 的 `references/config.md`「新 TDD 鏈路的角色」）。程式在 `init/init_roles.py`，文字在 i18n 的 `[roles_item]`、`[override_item]`。

- **項目 `role-chain` v1**：引導式項目，設定檔（`--config`）有 `[roles]` 時才詢問，沒有設定檔或沒有 `[roles]` 時為 done（沿用預設鏈路）。四題：`role_test_writers`（逗號分隔、依序、不重複）、`role_acceptance`、`role_code_review`、`role_final_review`；建議值由設定檔算出（含舊 `review` 鍵的對應）。在互動模式的一次確認（#400）中與其他數值一起列出，Enter 採用、輸入即修改，最後只問一次「全部套用」。畫面以白話稱呼各項工作，不列設定鍵名；`--json` 的 `detail` 保留鍵名（#1146）。答案寫到 `<ws>/.herdr-tracks/settings/role_<鍵>.json`，不覆蓋既有記錄；記錄不合法或與設定檔明確寫的鍵不同時為 conflict（init 不猜，請使用者移除設定檔的鍵或刪除記錄後重跑）。
- **項目 `same-vendor-override` v1**：設定檔有 `[roles]`、角色鏈路已回答、且目前有角色組違反廠牌分離時才詢問，其他情況 done。畫面以白話列出現在的情況、同意後的改變與不同意的後果，情況只寫實際缺少的分工（最後審查、測試或兩者不是由另一家的工具負責），輸入 `?` 才顯示違規代號與記錄檔；`--json` 的 `detail` 保留代號（例如 `final_review≠coding`）。`explicit_consent`：沒有草稿時，原因只能親手輸入（至少 4 字，Enter、y、yes 不算，沒有預設值）。
  - **原因草稿（#1146）**：agent 已知原因時，把 `HERDR_TRACKS_SAME_VENDOR_REASON_DRAFT='<原因>'` 放在請使用者執行的 init 指令最前面。畫面標明草稿由 agent 撰寫，使用者在終端機輸入 y（合併安裝與委託時為 yes）才寫入，直接輸入其他原因即取代草稿。Enter、n 與 `/skip` 都不採用。草稿少於 4 字、以 `{` 開頭或含控制字元時視為沒有草稿。
  - **記錄**：寫到 `<ws>/.herdr-tracks/settings/allow_same_vendor.json`，內容是原因、當時的違規清單（`waive`）與 `[roles]` 的指紋。設定檔出現 `[roles] allow_same_vendor` 或記錄損壞都是 conflict，init 不覆蓋，請使用者刪除後重跑。角色改變後沿用既有記錄，不必重填（#1147）。
- **強制方式**：兩者都是引導式項目，`apply` 一律拒絕；`init.run`、`--apply --yes` 不寫；agent 環境與非 TTY 在任何讀寫前就被拒絕；政策禁止 agent 寫入 `<ws>/.herdr-tracks`。`use/roles.py` 只認格式正確的 init 記錄；設定檔的 `allow_same_vendor` 一律是設定錯誤，旗標永遠不能開啟例外。
- **版本契約**：新增必備項目 `role-chain`、`same-vendor-override`，skill 版本升為 0.6.0；舊標記沒有這兩項，use 預檢會擋下並要求重跑 init 一次。
- **不含**：`lead_run` 依新鏈路派工（#413 的後續 sub-issue）。

## use 預檢（#251）

init 完成後，issue team 啟動前由 `use/use_check.py` 唯讀讀取上述標記，缺項就停下；與 `init.py` 的分工、結束碼與 `[init] outdated` 設定見 tdd-workflow skill 的 `references/preflight.md`「use 預檢」。
