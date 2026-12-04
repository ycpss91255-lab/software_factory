# 一個 workflow 一個 worktree（#105，佈局沿用 #26，結構依 #238 對齊 agent_harness）

## 佈局

```
<name>_ws/
├── src/                          只放最新預設分支（多數 repo 是 main；software_factory 是 agent）；不在這裡修改或 commit
├── worktree/<issue>/<slug>/      worktree：第一層是 issue 編號，第二層 slug 一定要有
└── .box/                         暫存（與 worktree 並存，見下方「暫存位置」）
```

結構對齊 agent_harness 的 AGENTS.md「Repo location and worktrees」：

- worktree 放在 `<name>_ws/worktree/`，在 `src` 旁邊、不在 `src` 這個 repo 內（所以不需要 `.gitignore`），也不在 `<name>_ws/` 之外建立。
- **第二層一定要有**，即使一個 issue 只有一棵：slug 說明這棵樹是做什麼的，通常是分支描述的部分（分支 `fix/1073-review` → `worktree/1073/review`；沒有描述的 `fix/42` → `worktree/42/fix`；描述中的 `/` 轉為 `-`）。第二層若可省略，第二棵出現時就得搬動第一棵，同一個 issue 會冒出各種自創的名字。
- 第一層是 issue 編號；沒有 issue 的工作用用途名（例如 `worktree/adr-0010/`、`worktree/init/`）。純數字一眼可辨，兩種寫法可共存。
- 好處：編號負責歸組，slug 負責區分；**同 issue 整個資料夾一次清理**（整組清理：`worktree-prune.sh --issue <n>`），資料夾空了就移除。
- 與 `<name>_ws/.box` 並存：兩者都在 `<name>_ws/` 底下、互不包含，`.box` 仍放暫存，不放 worktree。
- 名稱只允許英數與 `.` `_` `-`，不含 `/` 與 `..`。

### 硬規則的強制點（#238）

- `worktree-add.sh` 建立前一律檢查路徑，不符合（一層、三層、含 `..`、不在 `<ws>/worktree/` 底下、`WT_DIR_NAME` 改成別的名字、不合法的名稱）以**結束碼 4** 拒絕，訊息含原因與正確範例；分支不含編號時要明確給 `--issue`（可再給 `--slug`），否則結束碼 1。
- `worktree-add.sh <ws> --check-path <路徑>` 只檢查、不建立任何東西，符合結束碼 0、不符合結束碼 4；hook 與其他腳本可重用（#240 的 policy_guard 擋 `git worktree add` 非標準路徑會呼叫它或同一份規則）。
- `trust.py --role lead` 只信任 `<ws>/worktree/<issue>/<slug>` 恰好兩層；預檢的「佈局」列檢查所有 worktree 都符合，且第一層與分支編號一致。

### 過渡期：舊結構

舊結構是 `<name>_ws/.worktree/<分支，/ 換成 ->`（owner 於 #26 決定的隱藏目錄）。過渡期內：

- **新建一律用新位置**；舊位置已有同分支的 worktree 時，`worktree-add.sh` 以結束碼 2 拒絕重複建立，lead 續跑時沿用已存在的舊位置。
- 清理兩種都能處理：`worktree-prune.sh` 同時掃描 `worktree/` 與舊的 `.worktree/`（舊根目錄名可用 `WT_DIR_NAME` 覆寫，只影響舊結構），`--issue <n>` 也會清掉分支屬於該 issue 的舊 worktree；信任記錄的移除對舊路徑仍有效（政策檔 `[trust_remove]`），但不能再寫入。
- 預檢不把舊結構當失敗，只多一列資訊提示；舊 worktree 全部清完後即可不再處理。

## 分支與目錄命名

一個 workflow 只負責一個 issue → 一條 feature branch：`<type>/<issue>-<slug>`。

| 欄位 | 規則 | 例 |
|---|---|---|
| `type` | `feat`、`fix`、`docs`、`chore`、`test`、`refactor`（issue 的 `branchType`，預設 `feat`） | `feat` |
| `slug` | 小寫英數與 `-` | `onnx-export` |
| 分支 | `<type>/<issue>-<slug>` | `feat/35-onnx-export` |
| 目錄 | `worktree/<issue>/<slug>` | `<name>_ws/worktree/35/onnx-export` |

不合規的 `slug`、`branchType` 會讓 workflow 直接報錯（dry-run 也一樣）；`wtDir` 固定為 `worktree`，給別的值也報錯。

## workflow 怎麼用

啟動 args（欄位完整說明見 `workflow/codex-herdr-tracks.js` 檔頭）：

| 欄位 | 意義 | 預設 |
|---|---|---|
| `ws` | `<name>_ws` 路徑 | `cwd` |
| `wtDir` | 固定為 `worktree`（其他值報錯） | `worktree` |
| `wtAdd` | `worktree-tools/scripts/worktree-add.sh`（#35） | 沒給就用等價的 `git worktree add … origin/<base>` |
| `wtPrune` | `worktree-tools/scripts/worktree-prune.sh`（#36） | 沒給就用 `git worktree remove` 加 `git branch -d` |
| `repoDir` | `src` 的路徑 | `<ws>/src` |

- supervisor 在 builder 啟動前建立 worktree，builder 的 pane `--cwd` 就是該 worktree，不碰 `src`。
- dry-run 的計畫列出 `worktree`（`branch`、`issueDir`、`slug`、`path`、`src`、`add`）與 `cleanup`（`command`、`when`），不啟動任何 agent。
- 大型 issue（有 `subIssues`）與研究 issue 不建立 worktree。
- 目錄名固定，不再傳 `WT_DIR_NAME` 給腳本；解析後的預設分支（`--base`，或設定檔 `default_branch`，或 repo 預設分支）會以 `WT_BASE=<分支>` 傳給 `worktree-add.sh`（#185）；遠端 shell 不一定是 posix（Windows 為 PowerShell／cmd），不加環境變數前綴，改在遠端用該機的設定處理。

## 預設分支（#185）

`worktree-add.sh` 與 `worktree-prune.sh` 都不寫死 `main`：`WT_BASE` 優先；沒有時取 `src` 的 `origin/HEAD`（一般 clone 會有）；仍取不到就以結束碼 1 報錯並說明補法（設定 `WT_BASE=<分支>`，或在 `src` 執行 `git remote set-head origin -a`），不猜分支。software_factory 的預設分支是 `agent`。

## merge 後清理

PR 以 merge commit 合併後，由 admin 執行計畫裡的 `cleanup.command`：

```
<worktree-prune.sh> <name>_ws --issue <issue>
```

- `--issue` 清理該 issue 整個資料夾（含過渡期舊結構中屬於該 issue 的 worktree）；每一棵仍各自檢查是否已併入、有無未提交與未推送內容，不符合的保留並警告。全部清完後，空的 `worktree/<issue>/` 以 `rmdir` 移除（只移除空資料夾，不用 `rm -rf`），並驗證路徑已不存在。
- tester 的拋棄式驗證樹放在同一個 issue 資料夾下（第二層 slug 用 `verify`，detached）；`--issue` 會一併清理它（沒有分支可刪，仍守未提交與未推送條件），issue 資料夾才清得空。
- 舊結構的輸出行加註「舊結構」。
- 只想清一個分支時用 `--branch <分支>`（新舊位置都找得到）。

- 只清已併入預設分支的 worktree 與本機分支；有未提交變更或未推送提交的不刪（#36）。
- 預設不用 `--closed-unmerged`（PR 關閉未合併才手動用）。
- 不使用 `rm`；每個 git 步驟有逾時（`WT_TIMEOUT`，預設 60 秒）；被鎖定的、有程序占用而逾時的、有未提交或未推送內容的都保留並在 stderr 說明原因；目錄已消失的只清登記（#161，細節見 `boundaries.md`）。
- 目前沒有自動觸發：#37（`post-merge` hook）與 #38（`gh pr merge` 後同步 `src`）實作後才會自動；在那之前，merge 後手動執行上面的指令。

## 暫存位置（#211）

driver、lead、coordinator 的暫存（`*.task.md`、`*.schema.json`、結果與狀態檔、`lead-<n>.report`、核准稽核檔）一律放 `<ws>/.box`（`herdr_drive.default_box(ws)`），`<ws>` 本身不是 git 工作樹，所以 `src` 與各 worktree 保持乾淨。`--box` 指到 git 工作樹內時 driver 會在 stderr 警告。舊版預設 `<ws>/src/.cache/agents` 會讓預檢報「src 有未提交變更」，並提示搬移；**工具不會自動刪除**舊資料夾，請確認沒有進行中的任務後自行搬到 `<ws>/.box`。

## 遠端機器

遠端用同樣的佈局（`worktree\<issue>\<slug>`），路徑以遠端的 `ws` 為準（例如 `C:/<ws>`）；`wtAdd`／`wtPrune` 要填遠端上的路徑。預檢的佈局檢查只檢查本機的 `ws_dir`；遠端佈局檢查尚未涵蓋。

## 預檢

設定檔有 `[workspace] ws_dir` 才檢查（唯讀，不建立目錄、不改 index）：`src` 是 git 工作樹、`src` 在預設分支（`[workspace] default_branch` 優先，否則以 admin 帳號查 repo，#165；查不到標「無法判定」不算失敗）且沒有未提交變更、所有 worktree 都在 `worktree/<issue>/<slug>` 底下（恰好兩層）、第一層與分支的 issue 編號一致；舊結構只多一列資訊提示。補法見 `preflight.md`。
