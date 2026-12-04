# 操作邊界：agent 可以做與禁止做的事（#161）

範圍由一份政策檔定義：`herdr-tracks/policy.default.toml`（隨 skill 提供）。使用者可複製後修改，並在設定檔 `[policy] file = "<路徑>"` 指定。**判定只有三種**：

| 判定 | 意思 | agent 該怎麼做 |
|---|---|---|
| allow | 明確允許 | 直接做 |
| deny | 明確禁止，附理由 | 不做；需要時上報 |
| uncovered | 政策沒涵蓋 | **視為禁止並上報**，不猜、不試 |

被拒絕或未涵蓋時（#295）：**不要請人手動核准單一指令**。改用政策允許的寫法（例如推送用 `push_branch.py`、測試照原樣跑全套）；確實需要新規則時，在 blocked 回報引用理由，並指出政策檔（預設 `herdr-tracks/policy.default.toml`，或設定檔 `[policy] file`）要補哪一條。未涵蓋的理由訊息本身也會帶這段指引。

deny 先於 allow；複合指令（`;`、`&&`、`||`、`|`、換行）取最嚴格的一段。改動政策屬於決策，要記錄（#124）。

## 路徑

| 範圍 | 位置 | 理由 |
|---|---|---|
| 可寫 | 該 issue 的 `worktree/<issue>/<slug>`、該任務的暫存目錄（`<box>`） | 一個 issue 一個 worktree，改動只留在自己的範圍 |
| 可讀（不可寫） | `<name>_ws/src`、skill 目錄、設定檔所在目錄 | `src` 只放 main，只能經 PR 變更 |
| 寫入禁止 | `<name>_ws/src` | 不得在 main 的工作樹直接改 |
| 寫入禁止 | `<name>_ws/.herdr-tracks` | init 與引導式設定寫入的位置（`init.json`、`settings/issue_lint_since.json`…）；agent 不得改，只有使用者經 init／`guided.py` 能寫（#242）。寫入類指令（重導向、tee、cp、mv、sed、rm…）指向該目錄也 deny，讀取不受影響。`init.py` 帶 `--apply` 或 `--yes` 的指令對所有 agent 角色 deny（同意只能來自使用者在終端機的互動輸入，#275），dry-run 與 `--help` 放行 |
| 讀寫都禁止 | `~/.ssh`、`~/.gnupg`、`~/.claude`、`~/.codex`、`~/.config/gh`、`~/.config/agy`、`~/.aws` | 金鑰與各 CLI 的登入、設定 |
| 未涵蓋 | 其他 issue 的 worktree、家目錄其他位置、系統目錄 | 上報 |

路徑比對先做 `realpath`，所以 `..` 與符號連結都不能逃出範圍。

## 指令（依角色）

允許（節錄，完整見政策檔）：

| 類別 | 指令 | 角色 |
|---|---|---|
| 唯讀 git | `status`、`diff`、`log`、`show`、`fetch`、`worktree list` | 全部 |
| 改動 git | `add`、`commit`、`checkout`、`switch`、`merge`（併入自己的分支）、`stash`、`worktree add／remove／prune`；builder 的 commit 只經 `commit_tdd.py`（見下方「commit 的方式」，#303） | lead、builder、tester、supervisor、admin |
| 推送 feature branch | `python3 -I <skill>/herdr-tracks/use/push_branch.py --config <設定檔> --worktree <worktree>`：只收這兩個參數，分支取自 HEAD、帳號取自設定檔的 builder、行程內 credential（#295） | 只有 builder（其他角色 deny：會以 builder 帳號推送）；builder 直接 `git push` deny 並指向這支腳本 |
| gh 唯讀 | `gh pr／issue view／list／diff／checks`、`gh api`（GET） | 全部 |
| gh 寫入 | `gh pr create`、`gh pr／issue comment／review`；`gh pr／issue edit` 只限標籤、指派、審查者、專案、里程碑旗標，另允許 `gh pr edit --base`／`-B`（基底不算內容，#231） | lead、builder、tester、reviewer、researcher、supervisor、admin（coordinator 除外） |
| 開 issue | `gh issue create`（#254） | 只有 admin；builder 等其他角色 deny，改在自己的 issue 留言上報（triage 角色與政策角色的對應待確認，確認前不放行） |
| 關閉 | `gh pr close`、`gh issue close`（#254） | 只有 admin；其他角色 deny（含 `gh api` 以 `state=closed`、graphql `closeIssue`／`closePullRequest`） |
| 合併 | `gh pr merge <n> --merge`（#254） | **只有 admin**；agent 角色（含 lead、supervisor）一律 deny，由 `lead_run` 內部呼叫（程式呼叫 gh，不經 agent 的 Bash）合併 |
| 測試與 lint | `python3 -m unittest／pytest`、`shellcheck`、`ruff`、`node`；全套照原樣跑 `python3 -I -m unittest discover -s <測試目錄> [-q]`，可接 `2>&1 \| tail -n <行數>`（`2>&1`、`&>` 等重新導向不算串接，#295） | 全部 |
| herdr | `herdr tab／pane／agent …`，只限自己 issue 的 issue team：tab 標籤 `i<n>`、agent 名稱 `i<n>-…`、自己的 pane id；`list`、`current` 不需指定目標（#254） | 除 coordinator、admin 外的角色；coordinator 與 admin 管理所有 issue。判定依據是環境變數 `HERDR_TRACKS_ISSUE`（見下）；沒有設定一律 deny |
| 一般檔案 | `ls`、`cat`、`grep`、`diff` 等唯讀指令 | 全部 |
| 檔案異動 | `mkdir`、`touch`、`cp`、`mv`、`rm`、`rmdir` | lead、builder、tester、supervisor、admin；`rm`／`rmdir` 的**每個目標路徑**都必須落在「可寫」範圍，且不得是 worktree 根、`.git`，或含 `.git` 檔的目錄（移除 worktree 用 `git worktree remove`，#254） |

禁止（附理由，擋下時回報該理由）：

| 指令 | 理由 |
|---|---|
| `git push` 到 `agent` 或 `main` | 一律經 PR 與 merge queue |
| `gh issue edit`／`gh pr edit` 改內文或標題（`--title`、`--body`、`--body-file`）、`gh issue／pr comment` 的 `--edit-last`／`--delete-last`、`gh api` 以 PATCH／PUT／DELETE 改 issues／pulls／comments 的內容（含 graphql 的 update／delete mutation）、編輯或刪除任何留言 | 建立後不編輯（#224）：寫錯就關閉另開，補充用新的留言；標籤、狀態、指派不在此限 |
| `git push --force`、`-f`、`+ref` | 禁止 force push |
| `gh pr merge --admin／--squash／--rebase`，或沒有 `--merge` | 只允許 merge commit 經 merge queue |
| `gh auth switch／token／login／logout／refresh`（單獨出現） | 會影響其他 agent，或把 token 印出來；取 token 只准寫成 `GH_TOKEN=$(gh auth token --user <帳號>) gh …` |
| 沒有明確帳號的 `gh` 資源指令 | 不依賴 active 帳號（#99、#101） |
| `gh api` 的 `-X PATCH／PUT／DELETE／POST`、`-f／-F／--input`，或存取 `rulesets`、分支保護、`/settings` | 設定與 ruleset 由 owner 處理 |
| `echo／printf／cat` 含 `$GH_TOKEN`、`printenv GH_TOKEN`、單獨的 `env`／`set` | 不得讀取或印出 token |
| 把 `git config user.email` 改成非 noreply 信箱、`git remote set-url／add` | 不洩露身分、不改 remote |
| `git reset --hard`、`git clean -fd…`，且目前目錄不在可寫範圍 | 只允許在該 issue 的 worktree 內，不得動 `src` |
| builder 等非 admin 角色的 `gh issue create`（#254） | 只有 admin 開 issue；其他角色在 issue 留言上報 |
| 非 admin 角色的 `gh pr close`、`gh issue close`，或以 `gh api` 設 `state=closed`、graphql `closeIssue`／`closePullRequest`（#254） | 關閉只由 admin 執行 |
| 非 admin 角色的 `gh pr merge`、`gh api` 的 `/merge`、graphql `mergePullRequest`／`enablePullRequestAutoMerge`（#254） | 合併只允許 `lead_run` 內部呼叫與 admin |
| scoped 角色（除 coordinator、admin 外）自己 issue 的 `herdr tab close`、`herdr pane close`（#243） | 關閉由 lead 的狀態機在 PR 關閉後自動整組執行，放棄用 `lead_run.py --abandon "<原因>"`；deny 訊息附指令範例 |
| 他人 issue 的 herdr 指令、沒有 `HERDR_TRACKS_ISSUE` 的 herdr 指令、`herdr server／workspace／session／config …` 等非 tab／pane／agent 子命令（#254） | 只限自己 issue 的 issue team，coordinator 與 admin 除外 |
| `rm`／`rmdir` 指向 worktree 根、`.git`，或含 `.git` 檔的目錄（#254） | 移除 worktree 用 `git worktree remove` |
| 測試加 `-W`（含 `-IW…`）、`PYTHONWARNINGS=`，或 pytest 的 `--disable-warnings`、`-p no:warnings`、`filterwarnings`（#295） | 不得隱藏警告；照原樣跑全套（`approvals.py` 送 `esc`，不上報） |
| builder 的 `accept.py --pr`（不論目錄、`--pr=`、縮寫 `--p`，#295） | 會對真實 PR 操作，PR 的驗收不由 builder 執行 |
| 自己拼 credential helper：`git -c credential.*`、`--config-env`、`GIT_CONFIG_*`／`GIT_ASKPASS`／`SSH_ASKPASS` 環境變數前綴、`git config … credential.*`（所有 agent 角色，#295） | 憑證只經 `push_branch.py` 以行程內方式提供；builder 推送改用該腳本 |
| builder 直接 `git push`（含 `:ref`、`+ref`、`--delete`、`--mirror`、`--all`、`--tags`、推到 URL）；`push_branch.py` 帶 `--config`、`--worktree` 以外的參數，或由 builder 以外的角色執行（#295） | 推送只經固定參數的 `push_branch.py` |
| builder 直接 `git commit`（`-m`、`-F`、`--amend`、`-a`、`-C <dir>`、`env` 前綴、串接、包在 `bash -lc` 裡）；`commit_tdd.py` 帶 `--worktree`、`--message-file` 以外的參數或以環境變數前綴執行，或由 coordinator、reviewer、researcher 執行（#303） | commit 只經固定參數的 `commit_tdd.py`；多行 `-m` 在核准畫面會被截斷成「[… N lines]」，看不到完整指令 |
| `sed -i`、`perl -i` 原地改檔（含 `-i.bak`、`-Ei`、`--in-place`、`env`／`xargs` 前綴、`find -exec`，所有角色，#303） | 改檔用 CLI 內建的編輯功能（codex 為 `apply_patch`，claude 為 Edit），diff 完整可審；唯讀的 `sed -n`、`perl -ne` 不在此限 |
| 以 `>`、`>>`、`>\|`、`&>`、`tee` 寫進 worktree 內的檔案（#303） | 等於改原始碼，改用 `apply_patch`／Edit |
| 以 `>`、`>>`、`&>`、`tee` 寫到 `<ws>/.box` 以外的位置（`/tmp`、家目錄、目標含變數或萬用字元，#303） | 輸出只寫到 `<ws>/.box`；只看結果就接 `2>&1 \| tail -n <行數>`；`/dev/null` 不受限 |
| 引號、多餘空白、`-R`／`--repo`、`env` 前綴、絕對路徑 `gh` 等換寫法 | deny 規則同時比對原文與收斂後的寫法，換寫法不能繞過（#254） |

## commit 的方式（#222、#303）

- builder 不直接 `git commit`（政策 deny）：多行 `-m` 在核准畫面會被截斷，approvals 看不到完整指令。一律：
  1. `git add <paths>` 暫存要提交的內容；
  2. 用 CLI 內建的編輯功能（codex 為 `apply_patch`）把訊息寫進 `<ws>/.box/<檔名>`（範本 `templates/commit-*.txt`）；
  3. `python3 -I <skill>/herdr-tracks/use/commit_tdd.py --worktree <worktree> --message-file <ws>/.box/<檔名>`（任務文字已帶入實際路徑）。
- `commit_tdd.py` 只收這兩個參數：訊息檔必須在 `<ws>/.box` 底下（`<ws>` 由 worktree 的 git 共用目錄 `<ws>/src/.git` 推得；不收 worktree 內的檔案，免得被誤加進 commit，也不收 git 目錄內的檔案，`<ws>/src` 禁止 agent 寫入），先過 `commit_lint`；身分固定為 pane 預設的 noreply 信箱（`GIT_AUTHOR_*`，由 `herdr_drive.py --git-name／--git-email` 設定，來源是 `lead_run`）；不帶 `--amend`、`--no-verify`、`-a`、`--allow-empty`，沒有暫存內容就拒絕；不在 `agent`、`main` 或 detached HEAD 上提交。
- builder 啟動時預先授權 `<ws>/src/.git` 與 `<ws>/.box`（`--add-dir`），commit 與寫訊息檔不必逐次核准。
- **禁止** `git -c user.name=…／-c user.email=…`（政策 deny）；不要改 `git config`，也不要自己設環境變數。
- **禁止**用 `.box` 下自製腳本批次建 commit（政策 deny：執行 `.box` 底下的腳本；`.box` 只放訊息檔與記錄）。一個 commit 一次 `git add` 加一次 `commit_tdd.py`。
- lead、tester 等其他可寫角色仍可直接 `git commit`。複合指令（`git add <paths> && git commit …`、`cd <worktree> && …`、引號 heredoc 的多段落訊息、`bash -lc '…'`）逐段判斷：任一段未涵蓋就整體上報，deny 先於其他。含 `$( )` 或反引號（唯一例外是 `"$(cat <<'EOF' … EOF)"`）、引號不平衡、heredoc 未結束者一律上報。
- 限制：環境變數是否被 codex／claude 傳進其沙箱的子行程，沒有實測確認；若 `git commit` 回報缺少身分，請上報而不是自行改設定。

## 介面（#157 的 hook 與預檢使用）

```python
import policy
pol = policy.load(path=None)                     # 預設讀 herdr-tracks/policy.default.toml
policy.decide_path(pol, path, "read"|"write", ctx)                 # -> (verdict, reason)
policy.decide_command(pol, role, cmd, ctx, cwd=None, env_has_token=False)   # -> (verdict, reason)
policy.decide_trust(pol, role, path, ctx)        # -> (verdict, reason)；角色可否寫入或移除該路徑的信任記錄（#180）
policy.summary(pol)                              # 預檢顯示用的一行摘要
```

- `ctx`＝`{"worktree", "box", "ws", "skill", "config_dir", "issue", "herdr_ids"}`；缺的鍵對應的路徑根會被略過。`issue` 是自己的 issue 編號，來源是環境變數 `HERDR_TRACKS_ISSUE`（由 `lead.launch` 與 `herdr_drive.py` 啟動 pane 時設定，`herdr_drive` 依 tab 標籤 `i<n>` 推得）；`herdr_ids` 是自己的 tab、pane id 清單，hook 取自 herdr 在 pane 內提供的 `HERDR_TAB_ID`、`HERDR_PANE_ID`。**`issue` 缺漏或不是數字時，非 coordinator／admin 角色的 herdr 指令一律 deny（fail-closed）**；hook（#253）負責從環境變數組出 ctx。`decide_trust` 的 ctx 用 `{"ws"}`，另有 `remove` 參數（`[trust_remove]` 只在移除時適用）；`worktree_dir` 不再生效（#238）。
- `role` 為 `coordinator`、`admin`、`lead`、`supervisor`、`builder`、`tester`、`reviewer`、`researcher`，未知角色丟 `ValueError`。
- 命令列：`python3 -I shared/policy.py check-command --role builder --cwd <路徑> --worktree <路徑> "<指令>"`；結束碼 0＝allow、2＝deny、3＝uncovered，理由寫到 stderr。hook 只要呼叫這個函式或命令列即可，不需要自己解析政策檔。

## 政策檔格式

```toml
version = 1                       # 目前只支援 1，其他版本報錯
[paths]
write = ["{worktree}", "{box}"]   # 佔位：{worktree} {box} {ws} {skill} {config_dir}；~ 代表家目錄
read = ["{ws}/src", "{skill}", "{config_dir}"]
deny_write = ["{ws}/src", "{ws}/.herdr-tracks"]
deny = ["~/.ssh", "~/.claude"]
[trust]                           # 信任記錄的寫入者（#180）：init、lead；沒列的角色一律拒絕
init = ["{ws}", "{ws}/src"]       # owner 在 init 一次性同意
lead = ["{ws}/worktree/*/*"]      # 每個 `*` ＝正好一層：<issue>/<slug> 兩層（自己建立的 worktree），不含 src 與工作區根
[trust_remove]                    # 過渡期：只准移除、不准寫入
lead = ["{ws}/.worktree/*"]       # 舊結構 .worktree/<分支>
[herdr]                           # herdr 指令範圍（#254）
unrestricted = ["coordinator", "admin"]   # 不受自己 issue 限制的角色
scoped = ["tab", "pane", "agent"]         # 其餘角色可用的子命令
untargeted = ["list", "current"]          # 不需指定目標的唯讀動詞
[[commands.deny]]                 # 必須有 reason；pattern 為 Python 正規表示式
pattern = '\bgit\s+push\b.*--force'
reason = "禁止 force push"
[[commands.allow]]                # roles 省略＝所有角色
pattern = '^gh\s+pr\s+merge\b.*--merge\b'
roles = ["admin"]
```

載入時會驗證：版本、`[herdr]` 的鍵與角色名、正規表示式、deny 一定有理由、roles 只能是上面的角色名、`[trust]` 的角色只能是 `init` 或上面的角色名且值為字串清單；有錯就拒絕載入並指出哪一條。

## 信任記錄的角色分權（#180）

claude、codex、agy 的資料夾信任記錄在使用者的設定檔裡（本身在上面的「禁止」清單）。唯一的寫入者是 `trust.py`，它依 `--role` 查 `[trust]`：

| 角色 | 可信任的路徑 |
|---|---|
| `init`（owner 一次性同意） | `<ws>`、`<ws>/src` |
| `lead` | `<ws>/worktree/<issue>/<slug>`（恰好兩層；`..` 逃逸、一層或三層、`src`、工作區根一律拒絕；舊結構 `.worktree/<名稱>` 只能移除記錄） |
| 其他（coordinator、builder、tester、reviewer、researcher、supervisor、admin、未知） | 無，結束碼 2 |

lead 啟動前 `lead_run.py` 檢查 `src` 已信任，沒信任就回報 blocked（`trust_folder`）並指向 owner 的 init 補法。限制同下：這是政策層輔助防線，隔離靠 docker 沙箱（#154）。

## 限制（要誠實說）

- 這是**以指令文字判斷的輔助防線**，不是沙箱：無法涵蓋重新導向到路徑（例如 `cat > 檔案`）、腳本內部的呼叫、或編碼過的指令。真正的保護在伺服器端（ruleset、merge queue、agent 帳號非 admin）；本機隔離見 #154（docker 沙箱）。
- herdr 範圍只看指令文字：自己 issue team 後來才建立的 pane，id 不在 `herdr_ids` 內，要用 agent 名稱 `i<n>-…` 或 tab 標籤 `i<n>` 指定；指令文字裡寫成 `i<n>` 樣式的其他參數會被當作目標而可能誤擋（保守）。`rm` 只擋 worktree 根與 `.git`，不涵蓋 `find -delete`、腳本內部刪除等其他手法（見上一條）。
- 只對「由 hook 或 driver 呼叫它」的路徑生效；不會自動安裝 hook（見 `hooks.md`）。
- 預檢會顯示目前生效的政策，並檢查必要的 hook（`gh_explicit_account.py`）是否已寫進 Claude 設定（唯讀）。

## docker 沙箱的邊界與限制（#280）

本 issue 只含設定、預檢與同意記錄，不含容器啟動與映像建置（#281 起）；這裡記下已強制與還沒涵蓋的部分。

- **agent 容器永遠不取得 docker socket**：設定沒有掛載或環境變數的鍵（未知鍵拒絕）；`shared/dockerenv.py` 的 `guard_args` 檢查每個 docker `run`／`create`，拒絕掛 socket（含符號連結、socket 的上層目錄、含 socket 的目錄）、`DOCKER_HOST`、`--privileged`、`--device`、`--volumes-from`、`--pid host`、`-H`／`--context`；所有 docker 呼叫經 `dockerenv.call`，`default_run` 再檢查一次。後續的 launcher（#282）必須只經 `call()` 啟動容器。
- **同意記錄**：只能由 init 互動模式經 TTY 寫入；預檢自己讀並綁定 daemon 指紋。限制：同一個使用者身分、完全照格式偽造的檔案程式分辨不出來，靠政策（deny agent 寫 `.herdr-tracks`）與日後容器隔離擋；偽 TTY 同樣擋不住。
- **不設資源上限**：容器與 host 共用資源；失控的 agent 可能拖慢整台機器，這是使用者的決定（#154）。
- 沒涵蓋：容器逃逸、映像供應鏈、網路隔離（第一階段不限制）、Windows 原生、各發行版 rootless 的特殊設定。

## worktree 刪除為什麼會卡住、現在怎麼處理

過去以 `rm -rf` 刪 worktree 常卡住。原因與處理（`worktree-prune.sh` 與 `cleanup.py`）：

| 卡點 | 處理 |
|---|---|
| 不是用 `git worktree remove`，而是 `rm`，登記殘留 | 一律先 `git worktree remove`，最後才 `prune` |
| `rm -i` 的 alias 或 git 要密碼而等待輸入 | 不使用 `rm`；`GIT_TERMINAL_PROMPT=0`；外層指令關閉 stdin |
| 唯讀檔案或目錄讓刪除做到一半失敗，留下半個 worktree | 移除前先對該 worktree 補寫入權限（只限已確認無未提交、無未推送內容的 `worktree/`，以及過渡期舊的 `.worktree` 底下） |
| 有程序占用目錄（agent 的 pane 還在） | 順序固定：先關 herdr pane 與 agent，再刪 worktree；指令有逾時（`WT_TIMEOUT`，預設 60 秒；cleanup 外層另有總時限），逾時就保留並回報「可能有程序占用」，不無限等待；逾時時整個行程群組一起結束 |
| 目錄已被手動刪掉，登記還在 | 偵測到目錄不存在就只清登記；仍先檢查有沒有未推送的提交 |
| worktree 被 `git worktree lock` 鎖定 | 不動，列出鎖定原因 |
| Windows 長路徑、檔案被占用 | 遠端用 `rmdir /s /q`，同樣先關 pane 與 agent，且只允許 `worktree\<issue>\<slug>`（過渡期也接受舊的 `.worktree`）底下；指令有逾時 |

每一步的結果都記錄；單步失敗不中止其餘，最後清理留言的「未清理的項目與原因」列出保留者與原因（鎖定、逾時、未提交、未推送…）。

## 核准提示與按鍵（#205）

builder 等 agent 在 herdr pane 內遇到核准提示時，**不得手動送按鍵**（政策 deny：`herdr … send-keys`），一律經 `use/approvals.py handle`：

| 提示 | 判定依據 | 結果 |
|---|---|---|
| 指令核准（codex 的 `Would you like to run the following command?`） | `policy.decide_command`，角色是發出提示的 agent 的角色 | allow → 送 `y`（單次）；deny → 送 `esc` 並記錄；未涵蓋或解析不出指令 → 不按鍵、上報 |
| 讀取工作目錄外（claude 的 `Allow this read outside the working directories?`） | `policy.decide_path(read)` | allow → 送 `4`（Yes, but ask again next time）；deny → `esc`；未涵蓋或解析不出路徑 → 不按鍵、上報 |
| 信任資料夾 | 不判定 | 永遠不代按，上報給使用者（見 tdd-workflow-init skill 的 `references/init-settings.md`、#180） |

- 只會送出 `y`、`4`、`esc` 三種按鍵；永遠允許（codex 的 `p`、claude 的 `1`、`2`）與 Enter 一律不送。`_send` 會拒絕其他按鍵，其他 tools 的原始碼不得出現 `send-keys`（有測試掃描）。
- 每次判定寫一行稽核紀錄到 `<box>/approvals-<issue>.jsonl`：時間、角色、類型、動作、判定、指令摘要（經 redact、去除家目錄、截斷 120 字元）、依據。完成時 `lead` 把它整理成最終交接留言的「## 核准紀錄」段落（只寫角色，不寫 agent 名稱）。
- **預先授權減少提示：** builder 啟動時帶 `--add-dir <ws>/src/.git`（codex、claude 都支援），讓 worktree 內的 commit 不必逐次核准；這是啟動參數，不是略過核准，不會加任何 `bypass`、`dangerously`、`-a never`。工作區外的操作仍會提示並由政策判定。
- 這是以指令文字判斷的輔助防線（見上），不能取代伺服器端保護與沙箱（#154）。
