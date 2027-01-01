# 預檢（preflight.py）

唯讀：不修改 SSH 授權、shell 設定、登入狀態，也不啟動或移除任何 herdr machine。

```
python3 -I .herdr-tracks/app/use/preflight.py herdr-tracks.toml
```

結束碼 0＝全部通過、1＝有失敗。每個失敗項會印「→ 補法」。補法由使用者決定、執行；skill 不代做授權類動作。

| 失敗項 | 補法 |
|---|---|
| herdr 已安裝 | 安裝 herdr；在 herdr pane 內執行（`HERDR_ENV=1`） |
| herdr server 可連線 | 啟動 herdr（不要在沒有 server 時直接執行裸 `herdr`，會開 TUI） |
| agent CLI：claude／codex／agy | 安裝該 CLI 並確認在 PATH |
| gh 帳號 `<角色>=<帳號>` | 使用者自己 `gh auth login` 登入該帳號（不用 `gh auth switch`） |
| repo 可存取 | 確認 admin 帳號對 repo 有權限；repo 名稱是否正確 |
| 操作邊界政策 | 政策檔格式錯誤（版本、正規表示式、deny 缺 reason、未知角色）。修正 `[policy] file` 指定的檔案，或移除該設定改用預設政策；格式見 `boundaries.md` |
| 全域 skill 不得與 repo 內 skill 同名 | `~/.claude/skills/`（有設 `CLAUDE_CONFIG_DIR` 時是它底下的 `skills/`）留有 `tdd-workflow` 或 `tdd-workflow-init`（含壞掉的連結）。全域 skill 優先於 repo 內 `.claude/skills`（連結到 `.agents/skills`）的版本，會蓋過分支上的 skill（#388）。由使用者自行 `rm -r` 該項目（預檢不刪）；skill 改由 repo 提供，見 tdd-workflow-init 的 `references/install.md` |
| 必要 hook：gh_explicit_account.py | 這個 hook 沒有出現在 `~/.claude/settings.json` 或 `settings.local.json`。預檢不會替你安裝；步驟見 `hooks.md`（唯讀檢查，只讀設定檔） |
| 權限 `<角色>=<帳號>` | 該帳號對 repo 的權限低於最低要求（依 #53：admin≥MAINTAIN、builder≥WRITE、lead≥WRITE、supervisor（舊帳號欄位）／reviewer／tester／researcher≥TRIAGE）。請 owner 把帳號加為 collaborator 並給足權限；最低要求可在 `[forge.min_permission]` 覆寫。無 CI 時，寫入 `full-suite` 的帳號至少須具 WRITE，`min_permission` 只能提高此門檻。兩階段由 `final_reviewer` 寫入，單階段由 `acceptance` 寫入，舊流程使用 `tester`。 |
| token scope `<角色>=<帳號>` | classic token 缺 `repo`（或 `public_repo`）scope：由該帳號自己 `gh auth refresh -s repo`。回應沒有 `X-OAuth-Scopes`（fine-grained token）時顯示「無法判定」並視為通過 |
| 帳號分離 `A≠B` | 立場相對的兩個角色（預設 builder 對 tester／reviewer／supervisor（舊帳號欄位）／lead，以及 lead 對 reviewer）解析後用了同一個帳號，包含回退到 supervisor 造成的相同。把其中一個角色改用不同的 GitHub 帳號（`[forge.accounts]`）；`[forge] separation` 只能加嚴（與預設合併，不能移除預設配對）；帳號比對不分大小寫。沒設定的 tester 不比對 |
| 最小權限 `<角色>=<帳號>` | agent 帳號（admin 以外的角色）對 repo 是 ADMIN：agent 不得為 admin（admin 可繞過分支保護）。請 owner 把該帳號降到 WRITE 以下，且不要放進 ruleset 的 bypass 名單 |
| ruleset bypass 名單 | 預檢以 admin 帳號唯讀查詢各條 ruleset，比對使用者（User）、團隊成員（Team）及組織管理員（OrganizationAdmin）。若包含 agent，預檢失敗並列出帳號，請 owner 移除相關例外。未設定 admin、讀不到名單、無法確認查詢者的組織成員資格而看不到完整管理員名單，或無法解析例外類型時，顯示「未確認」，不計通過。請以 admin 帳號到儲存庫的 Settings → Rules 逐一查看 Bypass list。 |
| gh 呼叫皆帶明確帳號 | `use/ghscan.py` 掃描工具與 skill 內的 gh 呼叫（Python 的 `["gh", …]`、Markdown 圍欄範例、JS 以 gh 開頭的行），沒有 `GH_TOKEN` 或 `--user` 的就列出檔案與行號。補法：寫成 `GH_TOKEN=$(gh auth token --user <帳號>) gh …`，Python 用 `run(["gh", …], env={"GH_TOKEN": 權杖})`，或讓模組所有 subprocess 呼叫都經由一個對 gh 指令缺 `GH_TOKEN` 就 raise 的 runner（ghscan 以 AST 認定）。Python 註解內的文字不算帶帳號（#442）。行內說明文字與 `gh auth …` 不檢查；也可單獨執行 `python3 -I .herdr-tracks/app/use/ghscan.py` |
| gh active 帳號／遠端 gh active 帳號（資訊列） | 只顯示目前 gh 的 active 帳號（`gh auth status`），**永遠視為通過、不影響結束碼**。active 帳號不在設定檔任何角色中就提示「與本工具無關，可自由切換」；在其中也註明本工具不依賴它。提醒：同一台機器上 `gh auth logout` 或重新 login 會改變 token 存放區，可能讓某個角色的 token 消失（「gh 帳號」登入檢查會偵測到）。遠端與本機的 active 各自獨立 |
| 合併方式：只允許 merge commit | repo 仍允許 squash 或 rebase，或沒開 merge commit。請 owner 到 Settings → General → Pull Requests 只勾 Allow merge commits（預檢不修改設定） |
| merge 後自動刪除分支 | repo 沒開啟 `delete_branch_on_merge`：遠端 head 分支合併後會殘留。請 owner 到 Settings → General → Pull Requests 勾選 Automatically delete head branches（預檢不修改設定）。讀不到設定或權限不足時顯示「無法判定」並視為通過。分工：**遠端分支由平台刪，本機 worktree 與分支由 `worktree-prune.sh` 刪**（#36、#114） |
| `<整合分支>` 受保護：需 PR、禁 force push | 整合分支（`[forge] base`，否則 `[workspace] default_branch`，否則 admin 帳號查到的 repo 預設分支；software_factory 是 `agent`，#404）以 `rules/branches/<整合分支>` 讀實際生效的規則，缺 pull_request 或 non_fast_forward，且沒有傳統分支保護。請 owner 在 Settings → Rules 建立 target 為該分支的 ruleset：Require a pull request、Block force pushes。ruleset 或傳統分支保護擇一即可。`main` 的檢查留給 milestone → main 流程（#46） |
| `<整合分支>` 走 merge queue（merge commit） | 同一個整合分支的 ruleset 缺 merge_queue、merge_queue 合併方式不是 MERGE，或 pull_request 仍允許 squash／rebase（#313）。請 owner 在該 ruleset 開 Require merge queue（Merge commit），Allowed merge methods 只留 Merge |
| 整合分支受保護與 merge queue | 查不到整合分支（沒設 `default_branch`，admin 帳號也讀不到 repo 預設分支）時判定失敗，不退回檢查 `main`（#404）。在 `[workspace]` 設定 `default_branch` |
| 已移除的設定鍵：[workspace] `<鍵>`（警告） | 警告列，不算失敗：設定檔仍寫已移除的鍵（目前只有 `worktree_dir`），該鍵已不再生效。從設定檔刪除即可；目錄固定為 `<ws_dir>/worktree/<issue>/<slug>`，見 `worktree-tools/README.md`（#267）。清單登記在 `herdr-tracks/shared/removed_keys.py` |
| 佈局：src 是 git 工作樹 | 有設定 `[workspace] ws_dir` 才檢查。`<name>_ws/src` 不存在或不是 git 工作樹：把 repo clone 到 `<name>_ws/src`（只放預設分支），或修正 `ws_dir` |
| 佈局：src 在 `<預設分支>` 且沒有未提交變更 | 預設分支以 `[workspace] default_branch` 優先，否則用 admin 帳號查 repo 的預設分支（#165；software_factory 的預設分支是 `agent`，不是 `main`）。src 只放最新預設分支，不在 src 修改或 commit：把變更移到 `worktree/<issue>/<slug>`，src 回到預設分支 |
| 佈局：src 在預設分支且沒有未提交變更（無法判定） | 查不到預設分支（沒設 `default_branch`，且 admin 帳號讀不到 repo）。不比對分支名，只檢查沒有未提交變更，不算失敗；在 `[workspace]` 設定 `default_branch` 即可消除 |
| src 的 origin 可供 push_branch 推送 | 有設定 `[workspace] ws_dir` 且 src 是 git 工作樹才檢查（#490）。`git remote get-url --push origin` 必須是 `https://<host>/<repo>(.git)`（host、owner、repo 不分大小寫），不夾帶帳號或 token；SSH clone 會在 builder 第一次 push 才被 `push_branch.py` 拒絕，所以先在這裡擋：`git -C <src> remote set-url origin https://<host>/<repo>.git` |
| 佈局：worktree 都在 worktree/<issue>/<slug> 底下 | 有 worktree 不在 `<name>_ws/worktree/<issue>/<slug>`（恰好兩層）：用 `worktree-add.sh` 建立，或 `git worktree remove` 移除外面的（#238） |
| 佈局：worktree 第一層與分支的 issue 編號一致 | 第一層是分支描述裡的編號；用 `worktree-add.sh` 重建 |
| 佈局：仍有舊結構 .worktree/<分支> 的 worktree（過渡期） | 資訊列，不算失敗：舊結構的 worktree 合併後以 `worktree-prune.sh` 清理，新建一律用新位置 |
| worktree 目錄佈局 | `worktree/<issue>/<slug>/`，例如分支 `docs/701-worktree-docs` 對應 `worktree/701/worktree-docs/`（見 `worktree.md`） |
| forge：gitlab | 尚未實作（#91） |
| herdr machine：`<label>` | 使用者自己執行 `herdr machine add <user@host> --label <label>`（Windows 為密碼登入，須由使用者輸入密碼） |
| SSH 私鑰存在 | `ssh-keygen -t ed25519 -N '' -f ~/.ssh/id_ed25519_herdr`（見 remote-windows.md）。`ssh_key` 可省略；設了但檔案不存在時，若免密碼登入成功只顯示警告「SSH 私鑰檔不存在（警告）」（走的是 ssh config 的其他金鑰），請更新或移除設定；登入也失敗才是 ✗（#199） |
| SSH 免密碼登入 | 把公鑰加進遠端的 authorized_keys；管理員群組帳號要寫 `administrators_authorized_keys`（見 remote-windows.md） |
| 遠端 herdr 轉發 | 遠端要先啟動 herdr；斷線時由使用者執行 `herdr machine reconnect <label>`（互動式，agent 不代跑） |
| 遠端 CLI：claude／codex／agy／git／gh | 在遠端安裝 |
| 遠端 gh 帳號 <角色>=<帳號> | 在遠端的**互動終端機**自己 `gh auth login` 登入該帳號；預檢在 herdr 遠端臨時 pane 內只看 `gh auth token --user` 是否取得 token，token 不離開遠端 |
| 遠端 gh 檢查（herdr pane） | 臨時 pane 建不起來時的唯一一列失敗，並略過其餘遠端 gh 檢查；確認遠端 herdr 在跑，必要時由使用者執行 `herdr machine reconnect <label>` |
| 遠端 權限／token scope／最小權限 | 與本機相同的檢查，在遠端用遠端自己的 gh 執行；遠端帳號未登入時略過，只回報登入失敗；同樣在 herdr 遠端 pane 內執行 |

權限檢查只在該帳號已登入時進行（未登入先補登入）。


## 資料夾信任（#160）

有設定 `[workspace] ws_dir` 時，唯讀檢查各角色用到的 agent（claude／codex／agy）是否已信任該 workspace：**只認路徑本身**有記錄才算 ✓（上層有記錄不算，#168）；工作區根與 `src`（lead 的工作目錄，#180）各一列，補法是 owner 的 init 步驟（`trust.py --role init --ws <ws> --path …`）；`<ws>/worktree` 根目錄：claude、codex 的信任以 git repo 為單位，由 `src` 涵蓋（✓）；agy 另看 `[trust] auto_worktrees`：開啟 ✓（建立 worktree 時自動信任），未開啟 ✗ 並提示補法。「信任範圍」列（#389）比對 `init.json` 的 trust 項目須記錄 `[<ws>, <ws>/src]`，且全域設定不得有該工作區多餘的紀錄（claude、codex 在 `<ws>` 之下除了 `src` 的任何紀錄；agy 只允許 `worktree/<issue>/<slug>`）。沒有記錄為 ✗，補法是 `trust.py`（先 dry-run，確認後 `--apply`，寫前備份）。設定檔無法解析時標「無法判定」而不是失敗。預檢只讀、不修改任何設定；目前只檢查本機，遠端見 `remote-windows.md`。

## 行為保證

權限與合併規則類檢查只呼叫 GET（`gh repo view --json …`、`gh api -i repos/<repo>`、`gh api repos/<repo>`、`gh api repos/<repo>/rules/branches/<base>`），不建立 issue、留言，也不修改任何 repo 設定。token 以 `GH_TOKEN` 環境變數帶入行程，不出現在命令列、不寫檔；遠端的 token 在 herdr 遠端臨時 pane（互動 session）內以 `gh auth token --user` 取出，只存在 pane 內的環境變數，用完即 `Remove-Item Env:GH_TOKEN`；沒有 token 時直接回報未登入，**不會退回 active 帳號**。臨時 pane 用完一定關閉（含逾時與輸出無法解析的路徑）。

`tests/test_preflight.py` 驗證：預檢執行的命令不含 add、remove、enable、disable、reconnect、login、switch、start、run、prompt 等會修改狀態的子命令。

## 為什麼要明確帳號

沒帶 `GH_TOKEN` 的 gh 使用目前 active 帳號；帶了就只用該帳號，與 active 無關。所有呼叫都明確帶帳號時，使用者手動 `gh auth switch` 不會影響工作中的 agent。

## 為什麼遠端 gh 不走 SSH（#103）

Windows 的 gh 把 token 存在系統 keyring（Credential Manager），只有互動式登入的 session 讀得到。經 SSH（非互動）執行 `gh auth status`，每個帳號都會顯示 `The token in default is invalid`；在 herdr 遠端 pane 內執行同一個指令則顯示 `Logged in ... (keyring)`。所以：

- SSH 只用於免密碼登入、scp 傳檔、遠端 CLI 是否存在（`where <cmd>`）
- 遠端 gh 的登入、權限、scope、active 帳號一律在 herdr 遠端臨時 pane 內檢查
- 輸出以 `<<B:nonce>>`／`<<E:nonce:rc>>` 標記截取；回顯的指令行把標記拆開，不會被誤認為輸出
- Linux／macOS 遠端的行為未另行驗證

## 沙箱預檢（#280）

啟用 `[sandbox]`（預設關閉，見 `config.md`）時，`lead_run.py` 與 `coordinator.py dispatch` 在 use 預檢之後、src 信任檢查、LeadIO、herdr 與 launcher 之前，**呼叫同一個 `sandbox.gate()`**（`shared/sandbox.py`；判定只有這一處）。關閉時完全略過，不呼叫 docker、不寫任何檔案。`--abandon` 不啟動 agent，不經此預檢。

| 檢查（`checks[].name`） | 內容 |
|---|---|
| `devel-dockerfile` | `<ws>/src` 下（最多 3 層）有含 `FROM … AS devel`（devel stage）的 Dockerfile；沒有就失敗 |
| `docker` | docker 可連：唯讀 `docker info` 連得上；連不上、沒有 docker、輸出無法解析都失敗 |
| `rootless` | `SecurityOptions` 有 `name=rootless` 就通過；不是時警告，並由程式讀同意記錄（無記錄、格式被動過、與目前 daemon 不符都失敗）；失敗時不在該 daemon 上跑任何容器 |
| `image-libc` | devel 映像（`base_image`）的基底是否為 glibc，不符就停止並說明（不要求 base 改基底） |
| `path-consistency` | 路徑一致性探測：在 `<ws>/.box` 寫隨機探針檔，唯讀掛進拋棄式容器讀回；讀不回就失敗（root daemon 常見是靜默掛成空目錄） |
| `agent-image` | 沙箱映像（#281）：本機有外包一層建出的共用映像，帶 `herdr-tracks.shared=1`、沒有 `herdr-tracks.issue` 標籤，且版本與 `sandbox/versions.toml` 相符；缺映像、版本落後（`outdated`）、標籤錯都失敗並停止，修法是請使用者跑 init 互動模式同意 `sandbox-image` 項目。預檢只唯讀 `docker image inspect`，從不建置 |

- **glibc 檢查的做法與取捨**：在本機已有的 devel 映像內，以拋棄式容器（`--pull=never`、`--network none`、唯讀、`--cap-drop ALL`）偵測 musl 與 glibc 載入器。不讀 Dockerfile 的 `FROM`（多階段、`ARG` 不可靠），也不依賴映像標示（維護者不一定標）；代價是映像必須已在本機且含 `sh`，否則停止，**預檢不拉取、不建置**（外包映像只由 init 的 `sandbox-image` 項目在使用者同意後建置）。無法判定（沒有 sh、輸出不認得）一律失敗。
- **不降級**：任何失敗（含預檢本身出錯）結果都是 `ok = false`，**結束碼 7**（固定，use 預檢是 6、派工失敗是 5）。stdout 印 JSON：`status: sandbox-preflight-failed`、`error`、`problems`、`checks`（只列失敗項，含 `detail` 與 `fix`）、`hint`、`blocked`（issue 編號）。blocked 回報行只在 stdout 的 `report` 欄位（連結指向 issue 本身，不碰 GitHub；不寫檔，#371）；coordinator 把該 issue 記為被擋並通知，不啟動 lead。`preflight`／`gate` 沒有略過或降級的參數，環境變數也無效。
- 警告（例如非 rootless）印在標準錯誤，通過時也會印。
- 設定錯誤（未知鍵、型別、`enabled = true` 缺 `base_image`）是結束碼 1，與其他設定檔錯誤一致。
- docker 呼叫一律經 `shared/dockerenv.py` 的 `call()`（內有 docker socket 守門）；測試用假 docker。tester 執行前核對替身路徑，確認不會呼叫真實 docker，在測試交接留言記錄替身與結果。

## use 預檢（#251）

issue team（一個 issue 開啟的所有 herdr agent）啟動前的輕量預檢，由 `use/use_check.py` 實作。`lead_run.py` 與 `coordinator.py dispatch` 在設定檔驗證後、任何啟動動作前，**呼叫同一個 `use_check.gate()`**，判定只有這一處；`--dry-run` 也受管。

與上面的完整環境檢查（`preflight.py`）分開、不重複：use 預檢只讀 `<ws>/.herdr-tracks/init.json`（`init.py` 寫入的標記）、`<ws>/src/AGENTS.md` 的雜湊（#333，只警告）、全域 skill 資料夾裡有沒有同名 skill（#388）、設定檔的工作區路徑（#656）與新鏈路帳號（#432）、`<ws>` 層 harness 與目標 repo 內殘留的 harness（#626），不跑任何項目的 check，不查模板、遠端。資料夾信任缺漏時顯示警告。codex hook 未受信任時，若角色或新鏈路使用 codex，預檢會擋下啟動（結束碼 6），否則顯示警告。標記內容與實際環境是否一致，由 `init.py` dry-run 與 `preflight.py` 負責。

| 情況 | 結果 |
|---|---|
| 設定檔的 `workspace.ws_dir` 與 `--ws` 指向不同目錄（#656） | 擋下並列出兩個完整路徑。確認要使用的工作區後，修正 `hint` 指出的設定檔。兩側都會展開 `~` 並解析符號連結，結尾斜線不影響比對。未指定 `ws_dir` 時略過這項比對 |
| 標記不存在 | 擋下：請先執行 init |
| 標記損毀（無法解析、頂層缺欄位、schema 不符） | 擋下，說明原因；不備份、不重建 |
| 缺項：已註冊的項目在標記裡沒有、`state` 不是 `done`（含 conflict）、項目版本低於目前註冊版本、項目記錄無效 | 擋下，逐項列出 |
| 標記的 `skill_version` 低於目前 `.herdr-tracks/app/VERSION` | 預設警告（標準錯誤，仍放行）；`[init] outdated = "block"` 才擋下。預設值 `warn`，寫在 `config.md` 與 `config.example.toml` |
| `<ws>` 層 harness 與安裝來源不同（#638）：從 app 執行時經 `app/source.json` 找回 clone 比對，項目缺少或內容不同、應可執行的 app 檔案沒有執行位元（#657）、`.herdr-tracks/app` 多出檔案（不含 `__pycache__`）、`harness.json` 缺失或沒記到的檔案 | 與版本落後相同：依 `[init] outdated` 警告或擋下，`outdated` 為 true，提示重跑 init（項目 `ws-harness`）；找不到或讀不到安裝來源時只警告 |
| 三家 hook 設定檔缺少標準 hook，而且沒有停用記錄（#1157） | 依 `[init] outdated` 警告或擋下，逐項列出設定檔、事件、matcher 與指令，並附補齊指令 |
| 標準 hook 已列名停用（#1157） | 每次都警告，列出停用的項目與影響。停用方式見 `hooks.md` |
| 標記的 `skill_version` 與目前相同或較新 | 無提示 |
| `agents-md` 項目記錄的 `fingerprint` 與目前 `<ws>/src/AGENTS.md` 的雜湊不同，或檔案不再符合 layout 規則（#333） | 警告（標準錯誤，仍放行），請檢視後重跑 init 重新確認；沒有記錄雜湊時不比對（目標 repo 沒有 `AGENTS.md` 時 init 不記雜湊，不警告也不擋，#639） |
| 全域 `~/.claude/skills/`（有設 `CLAUDE_CONFIG_DIR` 時是它底下的 `skills/`）有 `tdd-workflow` 或 `tdd-workflow-init`（含壞掉的連結）（#388） | 擋下：全域 skill 優先，會蓋過 repo 內的版本；請使用者自行 `rm -r`，預檢不刪 |
| 新鏈路帳號由 use 預檢強制（#432）：`[forge.accounts]` 缺 `test_writer`、`acceptance`、`final_reviewer` 任一個，相對角色共用帳號（#314、#414），或帳號沒有在 gh 登入（`gh auth token --user <帳號> --hostname <[forge] host>`，不看環境變數裡的 token） | 擋下，一次列出缺少的帳號鍵、共用的角色組與未登入的帳號；`hint` 指出要在設定檔 `[forge.accounts]` 補上的鍵（init 不處理帳號，只有帳號問題時不指向 init，`error` 開頭為 `account settings are incomplete`，#440）；`lead_run --dry-run` 不探測 gh 登入，其餘照查 |
| `<ws>` 層 harness 不齊或失效（#626）：缺 `AGENTS.md`、`CLAUDE.md`、`.claude/skills`、`.claude/settings.json`、`.codex/hooks.json`、`.agents/hooks.json`、兩個 skill 的 `SKILL.md` 或 `.herdr-tracks/app`；三份 hook 設定無法解析，或指令含 `$CLAUDE_PROJECT_DIR`、相對路徑、不存在的程式 | 擋下，逐項列出，提示重跑 init（項目 `ws-harness`） |
| 目標 repo 內仍有 harness（#626）：`.agents/skills/tdd-workflow*`、`.claude/skills` 連到它、`.claude/settings.json` 註冊 herdr-tracks hook；software_factory 本身也一樣檢查，不豁免（#648，SF 的 skill 原始碼在 `skills/`，不算 harness） | 擋下：harness 改在 `<ws>` 層（#620），請使用者從 repo 移除 |
| 資料夾信任缺漏 | 標準錯誤顯示警告 |
| codex hook 未信任或雜湊變更 | 角色或新鏈路（含測試作者）使用 codex 時擋下（結束碼 6），請使用者重跑 init 確認信任。沒有使用 codex 時列為警告 |
| 產品 hook 標示「待 #N」尚未啟用（#868） | #N 開啟時警告並列出名稱與編號。#N 已關閉仍未啟用時擋下（結束碼 6）。讀不到 #N 的狀態時只警告 |
| 其他（ws 不存在、註冊表載入失敗、版本字串無法比較、讀檔失敗、預檢本身例外） | 擋下（fail-closed：讀不到或解析不了一律視為未完成） |

- **結束碼 6** 固定代表 use 預檢未過（`lead_run.py` 與 `coordinator.py dispatch` 相同；派工失敗是 5，blocked 是 2）；`[init]` 設定值非法是設定錯誤，結束碼 1。放行時結束碼不變（版本落後的警告只印標準錯誤，stdout 仍是單純的 JSON）。
- 擋下時 stdout 印 JSON：`status: init-incomplete`、`error`、`missing`（缺的項目名）、`problems`、`hint`。只有工作區路徑不符時，直接修正設定檔即可。需要重新初始化時，`hint` 含修正指令範例：先 `python3 <clone>/herdr-tracks/init/init.py --ws <ws> --config <設定檔>`（唯讀 dry-run；有設定檔時 init 與 `init_launch.py --herdr` 的指令一律帶同一個 `--config`，#440）看計畫，再請使用者在終端機自行執行同一個指令進入互動模式；非互動腳本（CI）才用 `--apply --yes`，agent 環境一律拒絕；缺項由使用者逐項回答（#252、#275），agent 不代填。
- **全程唯讀**：不寫標記、不備份損毀標記、不建立任何檔案。測試以目錄樹快照比對。
- **沒有略過旗標**：沒有 `--skip-init-check` 之類的旗標，也沒有環境變數；既有旗標（`--dry-run`、`--no-behavior`、`--skip-issue-lint`、`--ignore-pr` 等）都不能繞過。測試涵蓋未啟動任何 agent、未呼叫 herdr、未動狀態表。
- 單獨執行：`python3 -I .herdr-tracks/app/use/use_check.py --ws <ws> --config <設定檔>`，結束碼 0 放行、6 擋下、1 設定檔錯誤；沒給設定檔就沒有新鏈路帳號，一律擋下（#432）。
