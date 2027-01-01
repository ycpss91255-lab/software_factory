# 操作邊界：agent 可以做與禁止做的事（#161）

範圍由一份政策檔定義：`.herdr-tracks/app/policy.default.toml`（隨 skill 提供）。使用者可複製後修改，並在設定檔 `[policy] file = "<路徑>"` 指定。政策的**判定只有三種**；核准提示（`approvals.py`）再把未涵蓋的指令交給程式分類（#305，見下方「未涵蓋指令的程式分類」）：

| 判定 | 意思 | 核准提示的處理 |
|---|---|---|
| allow | 明確允許 | 批准 |
| deny | 明確禁止，附理由 | 拒絕（送 `esc`），agent 改用允許的寫法 |
| uncovered | 政策沒涵蓋 | **不再一律上報**：只影響本 issue worktree 或 `<box>`、可還原、無對外寫入 → 自動放行並記錄；違反 contract 或非重大 → 拒絕（送 `esc`），理由指向允許的做法；只有固定的重大清單才上報 |

被拒絕或未涵蓋時（#295）：**不要請人手動核准單一指令**。改用政策允許的寫法（例如推送用 `push_branch.py`、測試依角色執行相關測試或指定的完整測試腳本）；確實需要新規則時，在 blocked 回報引用理由，並指出政策檔（預設 `.herdr-tracks/app/policy.default.toml`，或設定檔 `[policy] file`）要補哪一條。未涵蓋的理由訊息本身也會帶這段指引。

deny 先於 allow；複合指令（`;`、`&&`、`||`、`|`、換行）取最嚴格的一段。改動政策屬於決策，要記錄（#124）。

## 路徑

| 範圍 | 位置 | 理由 |
|---|---|---|
| 可寫 | 該 issue 的 `worktree/<issue>/<slug>`、該任務的暫存目錄（`<box>`） | 一個 issue 一個 worktree，改動只留在自己的範圍 |
| 可讀（不可寫） | `<name>_ws/src`、skill 目錄、設定檔所在目錄 | `src` 只放 main，只能經 PR 變更 |
| 寫入禁止 | `<name>_ws/src` | 不得在 main 的工作樹直接改 |
| 寫入禁止 | `<name>_ws/.herdr-tracks` | init 與引導式設定寫入的位置（`init.json`、`settings/issue_lint_since.json`…）；agent 不得改，只有使用者經 init／`guided.py` 能寫（#242）。例外：`lead_run` 程式在啟動 builder 前寫 `identity/i<issue>-builder.json`（#408），agent 指令仍不得寫。寫入類指令（重導向、tee、cp、mv、sed、rm…）指向該目錄也 deny，讀取不受影響。`init.py` 帶 `--apply` 或 `--yes` 的指令對所有 agent 角色 deny（同意只能來自使用者在終端機的互動輸入，#275），dry-run 與 `--help` 放行 |
| 讀寫都禁止 | `~/.ssh`、`~/.gnupg`、`~/.claude`、`~/.codex`、`~/.config/gh`、`~/.config/agy`、`~/.aws` | 金鑰與各 CLI 的登入、設定 |
| 未涵蓋 | 其他 issue 的 worktree、家目錄其他位置、系統目錄 | 上報 |

路徑比對先做 `realpath`，所以 `..` 與符號連結都不能逃出範圍。

## 指令（依角色）

角色的職責與界線以 `rules.md`「角色分工（預設）」的角色表為準，本節只列指令層級的判定。

每段指令的前置環境變數名稱都必須列在政策檔的 `allowed_env_prefixes`（#1111）。自訂政策缺少此欄位時，所有前置名稱都不放行。既有禁止規則仍適用。
前置變數掃描會將 `$'…'` 內的反斜線與下一個字元一起讀取。只有在引號外遇到 `$'…'` 或 `$"…"` 開頭的段落，才會額外去除指令開頭候選字詞的引號與反斜線，檢查未列名的賦值。這項檢查略過指令名稱後的一般參數。
檢查時只有反斜線直接跳脫換行才合併兩行。引號外、字詞開頭的 `#` 開始註解，註解結尾的換行仍會分段。每段略過開頭的重新導向、目標與保留字，再核對連續的 `NAME=` 和 `NAME+=`。同一段的賦值之後要有指令名稱才核對，單獨的賦值（例如 `N=1; echo "$N"`）不算前置變數，維持其他規則的判定。同樣檢查 `sh -c` 與 `bash -c` 內的指令。`$(…)`、反引號、`<(…)` 與 `>(…)` 的內容以相同規則另行檢查，外層指令的一般參數不算前置變數。算術展開 `$((…))` 與算術指令 `((…))` 的內容是運算式，不從中找賦值，只檢查其中的 `$(…)` 與反引號。只有確定位於指令開頭的未列名賦值才會因這項檢查被拒絕。引號或括號沒有結束而無法拆解的部分，維持其他規則的判定。

允許（節錄，完整見政策檔）：

| 類別 | 指令 | 角色 |
|---|---|---|
| 唯讀 git | `status`、`diff`、`log`、`show`、`fetch`、`worktree list` | 全部 |
| 改動 git | `add`、`commit`、`checkout`、`switch`、`merge`（併入自己的分支）、`stash`、`worktree add／remove／prune`；builder 的 commit 只經 `commit_tdd.py`（見下方「commit 的方式」，#303），合併 base 的 merge commit 只經 `merge_base.py`（#582） | lead、builder、admin（驗收 tester 不改 git，#603；lead 不得 `commit`，#1150） |
| 送出 PR review | `python3 -I <ws>/.herdr-tracks/app/use/post_review.py --pr <n> --head <40 位 SHA> --body-file <留言檔>`：只收這三個參數；token 只取環境變數 `GH_TOKEN`（沒有就拒絕）；PR 不是 OPEN 或 head 不等於 `--head` 就拒絕不送；相符才 `gh pr review <n> -R <repo> --comment --body-file`，讀回自己最新的 review 印出網址，它的 commit 不是 `--head` 時結束碼 1（#558） | 只有 reviewer（其他角色 deny）；多餘參數 deny；任何角色（admin 除外）直接執行 `gh pr review` deny 並指向這支腳本（#615） |
| 開 PR | `python3 -I <ws>/.herdr-tracks/app/use/open_pr.py --config <設定檔> --worktree <worktree> --title-file <標題檔> --body-file <描述檔>`：只收這四個參數；先跑 `body_lint pr`，不過就拒絕；repo 取自設定檔 `[forge] repo`、base 取自 `[workspace] default_branch`（沒填用 worktree 的 `origin/HEAD`）、head 取自 worktree 的 HEAD 分支（規則同 `push_branch.py`）；標題檔恰好一行；token 只取環境變數 `GH_TOKEN`；這個分支已有開啟中的 PR 就回報既有網址（`status: exists`）不重開，建立後印出 PR 網址（#563） | 只有 builder（其他角色 deny）；多餘參數 deny；builder 把 `gh pr create` 串進複合指令 deny 並指向這支腳本 |
| 合併 base | `python3 -I <ws>/.herdr-tracks/app/use/merge_base.py --worktree <worktree>`：只收這個參數；合併 `origin/<base>`（base 取自身分記錄；舊鏈路的記錄沒有 base 時同 `open_pr.py`：設定檔 `[workspace] default_branch`，沒填用 `origin/HEAD`），以 merge commit 提交（主旨 `Merge remote-tracking branch 'origin/<base>' into <分支>`，身分取自身分記錄）；結束碼 3 時，紅燈檔衝突由寫測試的 tester 解開，其餘衝突由 builder 處理。留下衝突標記、紅燈檔與交接版本不符、base 無衝突刪改紅燈檔（新鏈路，範圍同 `builder_red_lock`）、夾帶合併以外的暫存變更、進行中的 merge 不是 `origin/<base>` 時拒絕（#582） | 只有 builder（其他角色 deny）；多餘參數與環境變數前綴 deny；builder 直接 `git commit` 仍 deny |
| 重跑紅綠 | `python3 -I <ws>/.herdr-tracks/app/tools/accept.py --replay --worktree <worktree> --branch <分支> --base origin/<基底> --box <box> [--head <40 位 SHA>]`：參數順序固定；只讀 worktree 所在 repo，在 `<box>` 下建拋棄式快照逐組重跑（紅須非 0、綠須為 0），跑完刪除；給 `--head` 時分支不等於它就拒絕（#572，見 `verify.md`） | reviewer（spec、standards、最後把關）、驗收 tester；其他形狀與 `--pr` deny |
| 執行反例 | `python3 -I <ws>/.herdr-tracks/app/tools/probe.py --worktree <worktree> --head <40 位 SHA> --timeout <秒數> <<'PY'`，接反例內容與單獨一行的 `PY`：參數順序固定，在 `<box>/replay` 下的一次性副本執行，跑完刪除（#1223，見 `verify.md`） | 驗收 tester；其他角色與其他形狀 deny |
| 推送 feature branch | `python3 -I <ws>/.herdr-tracks/app/use/push_branch.py --config <設定檔> --worktree <worktree>`：只收這兩個參數，分支取自 HEAD、帳號取自設定檔的 builder、行程內 credential（#295） | 只有 builder（其他角色 deny：會以 builder 帳號推送）；builder 直接 `git push` deny 並指向這支腳本 |
| gh 唯讀 | `gh pr／issue view／list／diff／checks`、`gh api`（GET） | 全部 |
| gh 寫入 | `gh pr create`、`gh pr／issue comment／review`；`gh pr／issue edit` 只限標籤、指派、審查者、專案、里程碑旗標，另允許 `gh pr edit --base`／`-B`（基底不算內容，#231） | lead、builder、tester、reviewer、researcher、admin（coordinator 除外） |
| 開 issue | `gh issue create`（別名 `gh issue new` 相同，#254、#1210）。coordinator 必須帶 `--label` 與 `--body-file`，由 `hooks/policy_guard.py` 以 `body_lint` 檢查內文，不合格就 deny 並列出缺少的選項或段落。內文檔先寫好，開單指令單獨執行，不可串接其他指令、命令替換或重新導向（`2>&1` 除外）。以 `env`、`bash -c` 等包裝執行時，`--body-file` 用絕對路徑 | coordinator、admin；builder 等其他角色 deny，改在自己的 issue 留言上報（triage 角色與政策角色的對應待確認，確認前不放行） |
| 關閉 | `gh pr close`、`gh issue close`（#254） | 只有 admin；其他角色 deny（含 `gh api` 以 `state=closed`、graphql `closeIssue`／`closePullRequest`） |
| 合併 | `gh pr merge <n> --merge`（#254） | **只有 admin**；agent 角色（含 lead）一律 deny，由 `lead_run` 內部呼叫（程式呼叫 gh，不經 agent 的 Bash）合併 |
| 測試與 lint | `python3 -m unittest／pytest`、`shellcheck`、`ruff`、`node`。相關測試用 `python3 -I -m unittest discover -s <測試目錄> -p <檔名> [-q]`，可接 `2>&1 \| tail -n <行數>`（`2>&1`、`&>` 等重新導向不算串接，#295）。設定 `[remote_test]` 時，issue team 的角色改用 `python3 -I <ws>/.herdr-tracks/app/use/role_remote.py --file <測試檔> [-k <名稱>]`，不在 issue 的工作樹內執行時，`<測試檔>` 寫絕對路徑（#1227） | 全部 |
| 完整測試（#696） | 無 CI 時使用任務指定的 `full_suite.py --pr <編號> --head <SHA> --worktree <工作樹> --config <設定檔>` | 最終驗證者 |
| herdr | `herdr tab／pane／agent …`，只限自己 issue 的 issue team：tab 標籤 `i<n>`、agent 名稱 `i<n>-…`、自己的 pane id；`list`、`current` 不需指定目標（#254） | 除 coordinator、admin 外的角色；coordinator 與 admin 管理所有 issue。判定依據是環境變數 `HERDR_TRACKS_ISSUE`（見下）；沒有設定一律 deny |
| 一般檔案 | `ls`、`cat`、`grep`、`diff` 等唯讀指令 | 全部 |
| 檔案異動 | `mkdir`、`touch`、`cp`、`mv`、`rm`、`rmdir` | lead、builder、test_writer（範圍見下）、admin；`rm`／`rmdir` 的**每個目標路徑**都必須落在「可寫」範圍，且不得是 worktree 根、`.git`，或含 `.git` 檔的目錄（移除 worktree 用 `git worktree remove`，#254） |

禁止（附理由，擋下時回報該理由）：

| 指令 | 理由 |
|---|---|
| `git push` 到 `agent` 或 `main` | 一律經 PR 與 merge queue。沒有 merge queue 時由 `lead_run.py` 自動排隊合併（#1153） |
| `gh issue edit`／`gh pr edit` 改內文或標題（`--title`、`--body`、`--body-file`）、`gh issue／pr comment` 的 `--edit-last`／`--delete-last`、`gh api` 以 PATCH／PUT／DELETE 改 issues／pulls／comments 的內容（含 graphql 的 update／delete mutation）、編輯或刪除任何留言 | 建立後不編輯（#224）：寫錯就關閉另開，補充用新的留言；標籤、狀態、指派不在此限 |
| `git push --force`、`-f`、`+ref` | 禁止 force push |
| `gh issue／pr comment`、`gh pr review`、`gh issue／pr create` 帶行內 `--body`、`--body=`、`-b`（含 `-cb` 這類短旗標組合），或 `--body-file -`／`-F -`（stdin）；admin 以外的角色 | 送出文字一律帶檔（#530）：多行文字會讓 codex 核准提示收合到讀不到；先存成派工訊息指定的留言檔 `<box>/<agent>.<hash>.comment.md`，再 `--body-file <字面路徑>`。收合提示的可見前綴看得到這些旗標時（含 `--body="…`、`-b"…` 引號緊貼旗標），approvals 依此拒絕送 esc，不上報 |
| `gh pr merge --admin／--squash／--rebase`，或沒有 `--merge` | 只允許 merge commit 經 merge queue。沒有 merge queue 時由 `lead_run.py` 自動排隊合併（#1153） |
| `gh auth switch／token／login／logout／refresh`（單獨出現） | 會影響其他 agent，或把 token 印出來；取 token 只准寫成 `GH_TOKEN=$(gh auth token --user <帳號>) gh …` |
| 沒有明確帳號的 `gh` 資源指令 | 不依賴 active 帳號（#99、#101） |
| `gh api` 的 `-X PATCH／PUT／DELETE／POST`、`-f／-F／--input`，或存取 `rulesets`、分支保護、`/settings` | 設定與 ruleset 由 owner 處理 |
| `echo／printf／cat` 含 `$GH_TOKEN`、`printenv GH_TOKEN`、單獨的 `env`／`set` | 不得讀取或印出 token |
| 把 `git config user.email` 改成非 noreply 信箱、`git remote set-url／add` | 不洩露身分、不改 remote |
| `git reset --hard`、`git clean -fd…`，且目前目錄不在可寫範圍 | 只允許在該 issue 的 worktree 內，不得動 `src` |
| coordinator、admin 以外角色的 `gh issue create`／`gh issue new`，以及 coordinator 缺少 `--label`、`--body-file` 或必要段落的開單指令（#254、#1210） | 只有 coordinator 與 admin 開 issue；其他角色在 issue 留言上報 |
| 非 admin 角色的 `gh pr close`、`gh issue close`，或以 `gh api` 設 `state=closed`、graphql `closeIssue`／`closePullRequest`（#254） | 關閉只由 admin 執行 |
| 非 admin 角色的 `gh pr merge`、`gh api` 的 `/merge`、graphql `mergePullRequest`／`enablePullRequestAutoMerge`（#254） | 合併只允許 `lead_run` 內部呼叫與 admin |
| scoped 角色（除 coordinator、admin 外）自己 issue 的 `herdr tab close`、`herdr pane close`（#243） | 關閉由 lead 的狀態機在 PR 關閉後自動整組執行，放棄用 `lead_run.py --abandon "<原因>"`；deny 訊息附指令範例 |
| `herdr workspace create`（#690） | 所有 agent 都禁止，包含 coordinator 與 admin。`unrestricted` 不豁免此規則。建立 space 需使用者同意，請使用者自行在 init tab 回答。不得透過引號、`bash -c`、`--machine`、管線或 `script` 代為建立。 |
| 他人 issue 的 herdr 指令、沒有 `HERDR_TRACKS_ISSUE` 的 herdr 指令、`herdr server／workspace／session／config …` 等非 tab／pane／agent 子命令（#254） | 只限自己 issue 的 issue team，coordinator 與 admin 除外 |
| `rm`／`rmdir` 指向 worktree 根、`.git`，或含 `.git` 檔的目錄（#254） | 移除 worktree 用 `git worktree remove` |
| 測試加 `-W`（含 `-IW…`）、`PYTHONWARNINGS=`，或 pytest 的 `--disable-warnings`、`-p no:warnings`、`filterwarnings`（#295） | 不得隱藏警告；依角色執行相關測試或指定的完整測試腳本（`approvals.py` 送 `esc`，不上報） |
| 設定 `[remote_test]` 時，builder、tester、test_writer、reviewer、researcher 直接在本機執行 unittest 或 pytest（#1227） | 測試改在遠端測試機執行，拒絕訊息附上改用的 `role_remote.py` 指令。流程程式自己啟動的測試與 `accept.py --replay` 不受影響 |
| builder 的 `accept.py --pr`（不論目錄、`--pr=`、縮寫 `--p`，#295） | 會對真實 PR 操作，PR 的驗收不由 builder 執行 |
| reviewer、tester 執行 `--replay` 固定形狀以外的 `accept.py`（含 `--pr`），或自己用 `mktemp`、`git worktree add`、`git archive` 建快照重跑紅綠（#572） | 重跑紅綠只經固定入口 `accept.py --replay`；自拼的多行快照指令會讓核准提示收合而無法判讀，PR 的驗收結果由 lead 回報 |
| 驗收 tester 以外的角色執行 `probe.py`，或 tester 用固定形狀以外的寫法、別的工作樹執行。也包含 `<ws>/.herdr-tracks/app/tools/` 以外的同名程式、串接其他指令、重新導向，以及環境變數或 shell 包裝（#1223） | 反例只經固定入口 `probe.py`；驗收 tester 直接寫檔仍拒絕 |
| 自己拼 credential helper：`git -c credential.*`、`--config-env`、`GIT_CONFIG_*`／`GIT_ASKPASS`／`SSH_ASKPASS` 環境變數前綴、`git config … credential.*`（所有 agent 角色，#295） | 憑證只經 `push_branch.py` 以行程內方式提供；builder 推送改用該腳本 |
| admin 以外的角色直接執行 `gh pr review`：任何旗標（`--approve`、`--request-changes`、`--comment`）、單段或複合，含絕對路徑 gh、`-R`／`--repo`、環境變數與 `env`／`command` 前綴（#615） | 送出 review 只經固定參數的 `post_review.py`（只給 reviewer），理由指向這支腳本；其他角色不送 review，改用 `gh pr comment --body-file`。`post_review.py` 內部以子行程呼叫 gh，不經政策判定 |
| reviewer 把 `gh pr review` 與其他指令串成複合指令（`&&`、OR 串接、`;`、換行、管線，`sh -c` 內層同樣判定；政策規則 `scope = "compound"`，#558） | 送出 review 只經固定參數的 `post_review.py`；複合指令拿到這條規則的專屬理由（核准提示會收合又硬切），單段由上一列拒絕 |
| builder 把 `gh pr create` 與其他指令串成複合指令（`&&`、OR 串接、`;`、換行、管線，`sh -c` 內層同樣判定；政策規則 `scope = "compound"`，#563） | 開 PR 只經固定參數的 `open_pr.py`；單獨一段的 `GH_TOKEN=… gh pr create … --body-file <描述檔>` 暫不拒絕（是否保留另行決定） |
| builder 直接 `git push`（含 `:ref`、`+ref`、`--delete`、`--mirror`、`--all`、`--tags`、推到 URL）；`push_branch.py` 帶 `--config`、`--worktree` 以外的參數，或由 builder 以外的角色執行（#295） | 推送只經固定參數的 `push_branch.py` |
| `merge_base.py` 帶 `--worktree` 以外的參數或以環境變數前綴執行，或由 builder 以外的角色執行（#582） | 合併 base 只經固定參數的 `merge_base.py`；builder 直接 `git commit` 仍拒絕 |
| builder 直接 `git commit`（`-m`、`-F`、`--amend`、`-a`、`-C <dir>`、`env` 前綴、串接、包在 `bash -lc` 裡）；`commit_tdd.py` 帶 `--worktree`、`--message-file` 以外的參數或以環境變數前綴執行，或由 coordinator、reviewer、驗收 tester、researcher 執行（#303、#603） | commit 只經固定參數的 `commit_tdd.py`；多行 `-m` 在核准畫面會被截斷成「[… N lines]」，看不到完整指令 |
| `sed -i`、`perl -i` 原地改檔（含 `-i.bak`、`-Ei`、`--in-place`、`env`／`xargs` 前綴、`find -exec`，所有角色，#303） | 改檔用 CLI 內建的編輯功能（codex 為 `apply_patch`，claude 為 Edit），diff 完整可審；唯讀的 `sed -n`、`perl -ne` 不在此限 |
| 以 `>`、`>>`、`>\|`、`&>`、`tee` 寫進 worktree 內的檔案（#303） | 等於改原始碼，改用 `apply_patch`／Edit |
| 以 `>`、`>>`、`&>`、`tee` 寫到 `<ws>/.box` 以外的位置（`/tmp`、家目錄、目標含變數或萬用字元，#303） | 輸出只寫到 `<ws>/.box`；只看結果就接 `2>&1 \| tail -n <行數>`；`/dev/null` 不受限 |
| 引號、多餘空白、`-R`／`--repo`、`env` 前綴、絕對路徑 `gh` 等換寫法 | deny 規則同時比對原文與收斂後的寫法，換寫法不能繞過（#254） |

## 角色職責（#1150）

角色執行不屬於自己的工作時，`shared/policy.py` 與 `hooks/policy_guard.py` 判定拒絕，訊息寫出交給誰與做法。

| 動作 | 可執行的角色 | 擋下後交給誰 |
|---|---|---|
| `coordinator.py dispatch`、`expand`、`topic`，以及指令提到 `HERDR_TRACKS` 變數或含 shell 展開的 `watch`（#1152） | coordinator 與它啟動的派工 sub agent | coordinator。角色以 hook 啟動時的身分為準，指令內設定的角色不提高權限。缺少 `HERDR_TRACKS_ROLE` 且推斷不出角色時也擋下，推斷方式見 `hooks.md`。參數明確寫出 `--issue <編號>` 的 `watch` 不派工，維持放行 |
| `git commit`、`commit_tdd.py` | 見下方「commit 的方式」 | builder |
| 讀已開工 issue 的內文、讀 PR 改動（`gh pr diff`、`pulls/<n>/files`） | coordinator 以外的角色 | lead。`<box>/lead-<n>.state.json` 存在即視為已開工，讀狀態、標籤、留言與未開工 issue 的內文不受影響 |
| 改 `herdr-tracks/use/` 或 `.herdr-tracks/app/use/` 的檔案（編輯工具、重新導向、`tee`） | 依各角色的寫入範圍，coordinator 不得改 | lead，由 lead 派 builder |
| `merge_pretest.py --queue` | coordinator 以外的角色 | lead。不帶 `--queue` 時沿用現有的等待順序。沒有 merge queue 時由 `lead_run.py` 自動執行 |

coordinator 查已開工 issue 的進度時，`gh issue view` 帶 `--comments`、`-c` 或不含 body 的 `--json` 放行。`gh api repos/<owner>/<repo>/issues/<n>` 須以 `--jq` 或 `-q` 指定進度欄位，例如 `.state`、`.labels[].name`、`.sub_issues_summary`，多個欄位以逗號分隔。物件、管線與其他運算式無法確認不含內文，一律擋下。

限制：已有 PR 但沒有 lead 狀態檔的 issue，離線看不出已開工。claude 的 lead 與 coordinator 只在 Bash 登錄 `policy_guard.py`，以寫檔工具改派工腳本時不會檢查，由 #923 處理。

## commit 的方式（#222、#303）

- builder 不直接 `git commit`（政策 deny）：多行 `-m` 在核准畫面會被截斷，approvals 看不到完整指令。一律：
  1. `git add <paths>` 暫存要提交的內容；
  2. 用 CLI 內建的編輯功能（codex 為 `apply_patch`）把訊息寫進 `<ws>/.box/<檔名>`（範本 `templates/commit-*.txt`）；
  3. `python3 -I <ws>/.herdr-tracks/app/use/commit_tdd.py --worktree <worktree> --message-file <ws>/.box/<檔名>`（任務文字已帶入實際路徑）。
- claude builder 的 Bash 由 `hooks/edit_scope_guard.py --role builder` 以政策判定，政策 deny（例如直接 `git commit`）即擋下（#470）。Write、Edit 也由同一支 hook 判定，只能改 worktree 的非測試檔與 `<box>` 的非控制檔，另可寫自己這一輪的結果檔（#1151）。codex builder 的 PreToolUse hook 由 `hooks/policy_guard.py` 套用政策，同樣拒絕直接提交。以 merge commit 改紅燈測試（含改名移走，以改名前的檔名比對）由 PR 閘門 `builder_no_red_test_change` 擋（#469、#525）；取不到 merge commit 的 base 端變更清單（compare 失敗或達 300 檔上限）時按未知處理，改到紅燈測試檔即擋，並由 `merge_red_test_overlap` 警告原因（#575）。
- `commit_tdd.py` 只收這兩個參數：訊息檔必須在 `<ws>/.box` 底下（`<ws>` 由 worktree 的 git 共用目錄 `<ws>/src/.git` 推得；不收 worktree 內的檔案，免得被誤加進 commit，也不收 git 目錄內的檔案，`<ws>/src` 禁止 agent 寫入），先過 `commit_lint`；身分以 `lead_run` 啟動 builder 前寫入的身分記錄 `<ws>/.herdr-tracks/identity/i<issue>-builder.json` 為準（帳號、noreply 信箱、設定檔路徑；帳號須等於設定檔 `[forge.accounts] builder`，記錄壞掉或不符就拒絕；codex 互動模式的指令可能看不到 pane 環境變數，#408），此時 pane 的 `GIT_AUTHOR_*`／`GIT_COMMITTER_*` 只做一致性檢查，有設定而不符就拒絕；沒有記錄才用 pane 預設的 noreply 信箱（`GIT_AUTHOR_*`，由 `herdr_drive.py --git-name／--git-email` 設定，來源是 `lead_run`）；不帶 `--amend`、`--no-verify`、`-a`、`--allow-empty`，沒有暫存內容就拒絕；不在 `agent`、`main` 或 detached HEAD 上提交。
- builder 啟動時預先授權 `<ws>/src/.git` 與 `<ws>/.box`（`--add-dir`），commit 與寫訊息檔不必逐次核准。
- **禁止** `git -c user.name=…／-c user.email=…`（政策 deny）；不要改 `git config`，也不要自己設環境變數。
- 合併 base 的 merge commit（#582）：PR 與 base 衝突或落後時，builder 不直接 `git commit`、`commit_tdd.py` 也不建立 Merge commit，一律用 `python3 -I <ws>/.herdr-tracks/app/use/merge_base.py --worktree <worktree>`（任務文字已帶入實際路徑）。沒有進行中的 merge 時它以 `git merge --no-ff --no-commit origin/<base>` 開始（`origin/<base>` 已是祖先就回報 `up_to_date`）；結束碼 3 時先看 `status`（#755）。若為 `red_conflict`，builder 保留進行中的 merge，不改檔，回報 `red_conflict`，將 `files` 填入 `blockers`。lead 派寫測試的 tester 只解開並暫存指定紅燈檔，保留雙方測試與斷言。派工程式驗證交接後，builder 重跑同一指令。若為 `conflicts`，builder 用 CLI 內建編輯功能解開其餘衝突，`git add` 後重跑。紅燈檔須與交接版本完全相同，全部檢查通過才提交。固定入口拒絕時（例如無衝突刪改紅燈檔）以 `git merge --abort` 還原並回報 `blocked_real`。
- **禁止**用 `.box` 下自製腳本批次建 commit（政策 deny：執行 `.box` 底下的腳本；`.box` 只放訊息檔與記錄）。一個 commit 一次 `git add` 加一次 `commit_tdd.py`。
- lead 與 supervisor 不得 `git commit`，也不得執行 `commit_tdd.py`（政策 deny，#1150），產品程式交由 builder 提交。admin 仍可直接 `git commit`。複合指令（`git add <paths> && git commit …`、`cd <worktree> && …`、引號 heredoc 的多段落訊息、`bash -lc '…'`）逐段判斷：取最嚴格的一段（deny 先於其他）；未涵蓋的段落依下方「未涵蓋指令的程式分類」處理（#305）。含 `$( )` 或反引號（唯一例外是 `"$(cat <<'EOF' … EOF)"`）、引號不平衡、heredoc 未結束者無法判定，拒絕（`unverifiable`，送 `esc`）。
- 限制：環境變數是否被 codex／claude 傳進其沙箱的子行程，沒有實測確認；若 `git commit` 回報缺少身分，請上報而不是自行改設定。

## 介面（#157 的 hook 與預檢使用）

```python
import policy
pol = policy.load(path=None)                     # 預設讀 .herdr-tracks/app/policy.default.toml
policy.decide_path(pol, path, "read"|"write", ctx)                 # -> (verdict, reason)
policy.decide_command(pol, role, cmd, ctx, cwd=None, env_has_token=False)   # -> (verdict, reason)
policy.decide_trust(pol, role, path, ctx)        # -> (verdict, reason)；角色可否寫入或移除該路徑的信任記錄（#180）
policy.summary(pol)                              # 預檢顯示用的一行摘要
```

- `ctx`＝`{"worktree", "box", "ws", "skill", "config_dir", "issue", "herdr_ids"}`；缺的鍵對應的路徑根會被略過。`issue` 是自己的 issue 編號，來源是環境變數 `HERDR_TRACKS_ISSUE`（由 `lead.launch` 與 `herdr_drive.py` 啟動 pane 時設定，`herdr_drive` 依 tab 標籤 `i<n>` 推得）；`herdr_ids` 是自己的 tab、pane id 清單，hook 取自 herdr 在 pane 內提供的 `HERDR_TAB_ID`、`HERDR_PANE_ID`。**`issue` 缺漏或不是數字時，非 coordinator／admin 角色的 herdr 指令一律 deny（fail-closed）**；hook（#253）負責從環境變數組出 ctx。`decide_trust` 的 ctx 用 `{"ws"}`，另有 `remove` 參數（`[trust_remove]` 只在移除時適用）；`worktree_dir` 不再生效（#238）。
- `role` 為 `coordinator`、`admin`、`lead`、`supervisor`（舊別名）、`builder`、`tester`、`reviewer`、`researcher`、`test_writer`，未知角色丟 `ValueError`。
- 以下各政策角色列的是工具權限。政策放行留言或 `post_review.py`，不代表派工授權該角色自行發布。留言與 review 由誰送出，以 `rules.md`「角色分工（預設）」為準。
- 最後把關（`final_review`，#429）沿用 `reviewer` 政策角色（核准指令帶 `--role reviewer`）：唯讀，檔案編輯只放行自己這一輪的結果檔與留言檔。審查與交接寫入留言檔，由 lead 排入佇列，以 `final_reviewer` 帳號送出（#530）。
- 驗收 tester（政策角色 `tester`，#603）：與 reviewer 相同唯讀，符合任務的「只讀不改」。檔案編輯（codex 編輯提示、claude 的 `edit_scope_guard.py --role tester`）只放行自己這一輪的結果檔與留言檔，worktree 與 `<box>` 的其他檔案（含 `<box>/replay`）一律拒絕；shell 寫檔、`git` 寫入（`add`、`commit`、`checkout`、`restore`、`stash`、`reset`、`clean` 等）與 `commit_tdd.py` 都拒絕。重跑紅綠只經 `accept.py --replay`，執行反例只經 `probe.py`（快照與副本由它們建在 `<box>/replay`），結果只寫入本機留言檔與結果檔，由 lead 依 `rules.md` 的角色表排入佇列送出。claude 的驗收 tester 與 reviewer 由 `edit_scope_guard.py --role tester|reviewer` 的 Bash hook 強制唯讀 shell 規則，與 codex 指令核准提示同一判定，不靠 auto 權限模式（#609）。寫測試的 tester 是另一個政策角色 `test_writer`，寫入權不受影響。
- `test_writer`（寫測試的 tester，#426）：可 `git add`、以 `commit_tdd.py` 提交紅燈、留言；不得 push、`git commit`、合併、開或關 issue、傳 session message。codex 檔案編輯提示只放行 worktree 內的測試檔（與 PR 閘門共用 `pr_gates.TEST_RX`）與 `<box>`（自己的結果檔、commit 訊息檔），實作檔一律拒絕；claude 寫測試者由 `hooks/edit_scope_guard.py` 在 Write／Edit 時套用同一判定（#428）。shell 寫檔（重新導向、`tee`、`rm`、`mv`、`cp`、`touch`、`sed -i` 等）的目標同樣只能是測試檔或 `<box>`：codex 的指令核准提示與 claude 的 Bash hook 共用 `approvals.test_writer_shell`（#433）。`git` 只允許 `add` 與唯讀指令，`reset`、`checkout`、`restore`、`rm`、`mv`、`stash`、`clean`、`switch`、`merge`、`pull` 等一律拒絕（#428）。
- 命令列：`python3 -I .herdr-tracks/app/shared/policy.py check-command --role builder --cwd <路徑> --worktree <路徑> "<指令>"`；結束碼 0＝allow、2＝deny、3＝uncovered，理由寫到 stderr。hook 只要呼叫這個函式或命令列即可，不需要自己解析政策檔。

## 政策檔格式

```toml
version = 1                       # 目前只支援 1，其他版本報錯
[paths]
write = ["{worktree}", "{box}"]   # 佔位：{worktree} {box} {ws} {target} {skill} {config_dir}；~ 代表家目錄
read = ["{target}", "{skill}", "{config_dir}"]
deny_write = ["{target}", "{ws}/.herdr-tracks"]
deny = ["~/.ssh", "~/.claude"]
[trust]                           # 信任記錄的寫入者（#180）：init、lead；沒列的角色一律拒絕
init = ["{ws}", "{target}"]       # owner 在 init 一次性同意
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
| 其他（coordinator、builder、tester、reviewer、researcher、admin、未知） | 無，結束碼 2 |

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
| 指令核准（codex 的 `Would you like to run the following command?`） | `uncovered.classify`（先跑 `policy.decide_command`），角色是發出提示的 agent 的角色 | 完整判讀後，allow 或自動放行 → 送 `y`（單次）；deny、違反 contract、非重大（含解析不出、無法判定）→ 送 `esc` 並記錄；重大清單 → 不按鍵、上報。提示被收合成 `[… N lines] ^a view all`（codex 0.173 的提權提示必帶 `Reason:`，pane 高度 11 以下就會收合）時一律不批准：可見部分（引號與 `$( )` 平衡的最長字首）被政策明確拒絕才送 `esc`，否則不按鍵、上報（`collapsed`，#527）。折行處理見下方（#536、#960）。 |
| 一般 Bash 確認（claude 的 `Bash command`） | 還原折行後逐段套用指令政策 | 明確拒絕或任一段被拒絕時送 `esc`。允許或無法判定時不按鍵並上報，保留已還原的指令。此畫面不送 `1`、`2` 或 `4`（#960）。 |
| 帶框線與 `Hook PreToolUse:Bash` 理由的 claude 提示 | 先核對框線、選單、理由與指令，再依政策判定（#995） | 送鍵前重讀，畫面改變或有歧義就上報。允許時送 `1` 單次批准，拒絕時送 `esc`，待提示關閉後通知原因。 |
| 讀取工作目錄外（claude 的 `Allow this read outside the working directories?`） | `policy.decide_path(read)` | allow → 送 `4`（Yes, but ask again next time）；deny、可讀範圍外（`outside_read`）或解析不出路徑 → `esc`（#305） |
| 信任資料夾 | 不判定 | 永遠不代按，上報給使用者（見 tdd-workflow-init skill 的 `references/init-settings.md`、#180） |

- codex 與一般 claude Bash 提示保留指令換行（#960）。暫時向左加寬 pane，左側沒有相鄰 pane 時改向右。每步調整比例 0.1，最多 6 步，每步重讀。比對兩個寬度下的非空白字元與間隔，從另一畫面還原折行處的空白，字詞被切開時不插入空格。若只有部分折行消失，共同換行仍在，就繼續加寬。一般 claude Bash 的明確拒絕依上表處理。已確認的換行在引號內保留為參數內容，在引號外分段判定，全部允許才可批准。
- codex 指令只有第一行是獨立的 `set -o pipefail` 時，才直接保留該行後的換行。中間行即使文字相同，也要核對折行。若所有換行都已確認，直接依政策判定。仍有未確認的換行且無法加寬或比例未變時，不按鍵並上報。
- codex 成功加寬後，剩餘未確認的換行超過 4 處就直接上報，不按鍵。最多 4 處時，每處分別保留換行或以空格接回，逐一判定所有組合。全部允許才送 `y`，全部拒絕才送 `esc`，其餘情況不按鍵並上報（#960）。
- codex 問句折成兩行時接起來比對。指令被收合時先調高，若仍需辨識折行就保持高度再加寬。上方沒有相鄰 pane 時直接試加寬。tab 已 zoom 時不調整。結束後依實際比例變化還原，不切換焦點或 zoom（#547、#557）。
- 單次批准鍵依提示種類選用。只有 agy 與上表的 hook 指令確認可送 `1`。不送永遠允許鍵或 Enter。`_send` 會拒絕其他按鍵，其他 tools 的原始碼不得出現 `send-keys`（有測試掃描）。任務內容改變而 agent 停在舊任務的核准提示時，herdr_drive 經 `approvals.reject_superseded` 送 `esc`（同一個 `_send`，規則 `superseded`，#535），不另開送鍵路徑。
- 每次判定**追加**一行稽核紀錄到 `<box>/approvals-<issue>.jsonl`（`<box>` 預設 `<ws>/.box`）：時間、角色、類型、動作、判定（`allow`／`auto`／`deny`／`uncovered`）、分類（`policy`／`auto`／`contract`／`major`）與規則 id、指令摘要（經 redact、去除家目錄、截斷 120 字元）、依據。完成時 `lead` 把它整理成最終交接留言的「## 核准紀錄」段落，含一行「自動判定：自動放行 a、拒絕 b、上報 c（各規則次數）」（只寫角色，不寫 agent 名稱）。這個檔是 `<box>` 的控制檔，agent 寫入、覆寫、移除一律拒絕（`control_file`）。
- **預先授權減少提示：** builder 啟動時帶 `--add-dir <ws>/src/.git`（claude、codex、agy 都支援，agy 見 #410），讓 worktree 內的 commit 不必逐次核准；這是啟動參數，不是略過核准，不會加任何 `bypass`、`dangerously`、`-a never`。工作區外的操作仍會提示並由政策判定。builder 與 test_writer 的可寫根（`<ws>/src/.git`、`<ws>/.box`，以及與 `<ws>/.box` 不同時的 `<box>`）由 lead_run 啟動前同樣建立 `.git`、`.agents`、`.codex`、`.aws` 四個空目錄（#606，與下條 replay 共用 `stable_root`，不分 CLI）：這兩個根由同一 workspace 所有 issue team 共用，另一個 issue 的 codex 沙箱暫時建立又刪除這些目錄時，codex 啟動與開始回合看到的狀態才會一致。`<ws>/src/.git` 不是目錄時不建立；codex 沙箱本來就會在其中暫時建立這四個目錄，實體目錄不影響 git（status、fsck、gc、worktree add／remove 皆已核對）。以真實 codex 0.173 實測，cwd 是 linked worktree 時寫入角色沒有重現這個失敗，這是防線。
- **重跑紅綠的角色只授權 `<box>/replay`（#600）：** reviewer（spec、standards、最後把關）與驗收 tester 啟動前由 lead_run 建立 `<box>/replay`，只帶 `--add-dir <box>/replay`，讓 `accept.py --replay` 能在 CLI 沙箱內於其中建快照（codex 以 `workspace-write` 啟動，`--add-dir` 才列入可寫根目錄；未授權時快照失敗於 `Read-only file system`）。`accept.py` 跑完刪快照，`replay` 已空才一併刪除。lead_run 另在 `replay` 底下建立 `.git`、`.agents`、`.codex`、`.aws` 四個空目錄（#604），所以在 lead_run 流程中 `replay` 不會變空，在整個 workspace 生命週期內一直存在，也不在單一 issue 的清理流程刪除（`.box` 由所有 issue team 共用）。原因：codex 的沙箱執行指令時，會在每個可寫根底下暫時建立又刪除這四個目錄；codex 啟動時與每次開始回合時都會依當下有沒有這些目錄驗證權限設定，兩次看到的不一樣，回合就會以「Failed to start turn: … legacy app-server sandbox policy …」被拒。預先建好之後，各角色看到的狀態都一致。不授權 `<box>` 本身、`<ws>/.box`、`<ws>/src/.git` 或 worktree，cwd 不變；codex 在可寫根目錄內寫入不跳提示，所以控制檔與結果檔不放進可寫範圍，寫入仍經核准提示與政策判定。claude 的這些角色另帶 `edit_scope_guard.py --role reviewer|tester`，檔案編輯照政策判定。
- 這是以指令文字判斷的輔助防線（見上），不能取代伺服器端保護與沙箱（#154）。

## 未涵蓋指令的程式分類（#305）

原則：**非重大的事不得交給人**（owner 原則）。agent 依 contract（目標 repo 的 `AGENTS.md` 與本政策檔）自行處理；只有固定、由程式判定的重大事項才上報。實作在 `shared/uncovered.py`（`classify`），由 `approvals.py` 在核准提示時呼叫；清單寫在程式內，不放政策檔，複製出去的政策檔不能放寬。複合指令逐段判定、取最嚴格（allow < 自動放行 < 上報 < 拒絕）；串接中的 `cd` 會更新後續各段的目前目錄。

**自動放行（`auto`／`local`）**——全部成立才放行，並追加到 `<box>/approvals-<issue>.jsonl`：
- 程式在已知效果的白名單：唯讀工具（`find`（不帶 `-exec`／`-delete`／`-fprint`）、`jq`、`cut`、`tr`、`realpath`…）與本機檔案工具（`mkdir`、`touch`、`cp`、`mv`、`rm`、`rmdir`、`ln`（不含 `-s`）、`chmod`、`tee`），或 `git -C <本 issue 的 worktree> …` 去掉 `-C` 後政策允許。
- 每個寫入目標（參數、`>`／`>>`／`2>`／`&>` 等重新導向）以 `realpath` 解析後落在本 issue 的 worktree 或 `<box>`；讀取目標落在可寫或可讀範圍。`..`、符號連結、絕對路徑都先解析再比對；萬用字元依實際檔案展開逐一比對。
- 角色可寫檔（政策對 `touch` 放行的角色：lead、builder、test_writer、admin）。
- 沒有對外寫入：沒有網址、沒有網路或遠端工具。

**違反 contract → 拒絕附原因（送 `esc`）：**

| 規則 | 條件 |
|---|---|
| `policy` | 政策檔的 deny 規則 |
| `role` | 政策只對其他角色放行（例如 reviewer 的 `mkdir`、`git commit`），或該角色不可寫檔；唯讀角色（reviewer、researcher）的檔案編輯只放行自己這一輪的結果檔與留言檔 `<box>/<agent>.<hash>.comment.md`（#530），其他路徑仍拒絕（#411） |
| `deny_path` | 寫入 `<ws>/src`、`<ws>/.herdr-tracks`，或讀寫金鑰與 CLI 設定 |
| `control_file` | 寫入、覆寫、移除 `<box>` 本身或其控制檔（`approvals-*.jsonl`、`lead-*`、`*.state.json`、`*.result.json`、`*.task.md`、`*.schema.json`、`team-*.layout.*`、`cleanup-*`、`sandbox-image`）；政策已允許的 `rm`、`mv`、重新導向也一樣。唯一例外：發出提示的 agent 自己這一輪的結果檔 `<box>/<agent>.<hash>.result.json`（hash 取自工具寫的 `<agent>.state.json`），不論以編輯、重新導向或 `cp` 寫入都放行；別的 agent、其他輪次、子目錄，或以符號連結、硬連結指向控制檔一律拒絕（#348）。留言檔 `<agent>.<hash>.comment.md` 不是控制檔（#530） |
| `history_rewrite` | `git rebase`、`filter-branch`、`filter-repo`、`replace`（只用 merge commit，不改寫歷史） |

**未涵蓋但非重大 → 拒絕（送 `esc`），agent 自行改做法（`uncovered.NON_MAJOR`）：** 理由開頭指向政策檔，並列出允許的做法——測試照原樣跑 `python3 -I -m unittest discover -s <測試目錄>`、改檔用 CLI 內建編輯（codex 的 `apply_patch`）、commit 用 `git add <paths>` 加 `commit_tdd.py`（builder，#303）或 `git commit`（admin）、推送用 `push_branch.py`、暫存寫到 `<ws>/.box`、GitHub 用政策允許的 `gh` 寫法。

| 規則 | 條件 |
|---|---|
| `unverifiable` | 程式無法判定效果：變數或指令展開（`$`、反引號）、`~user`、大括號展開、子 shell 與行程替換 `<( )`、指令前的環境變數設定、行內程式碼（`python3 -c`）、直譯器與包裝程式（`python`、`node`、`bash`、`sed`、`awk`、`make`、`env`、`xargs`…）、未知程式、政策沒放行的 git 子命令（git 的設定與 ref 在 `<ws>/src/.git`）、建立符號連結（`ln -s`、`cp -s`）、`find -exec／-delete`、引號不平衡、解析不出的提示 |
| `network` | 對外連線：`curl`、`wget`、`ssh`、`scp`、`rsync`、套件管理器（`pip`、`npm`…）、`docker`、`git clone` |
| `github_write` | 本 repo 內政策沒放行的 `gh` 指令；自己 issue／PR 的留言等仍照政策檔判定 |
| `outside_read` | 讀取可讀範圍以外的位置，或 `cd` 到範圍外 |
| `push_branch` | 推送 feature 分支的其他寫法（只經 `push_branch.py`） |

**重大清單 → 上報（固定，`uncovered.MAJOR`；測試強制本表與程式一致）：**

| 規則 | 條件 |
|---|---|
| `push` | 推送到預設分支或 `main`（`agent`、`main`、`master` 或 ctx 的 base） |
| `remote_delete` | 刪除遠端資源：`gh … delete／remove`、`DELETE` 方法、`git push --delete`／`:ref`／`--mirror`／`--prune` |
| `repo_settings` | 改 repo 設定：`gh repo／ruleset／secret／variable／label／release／workflow／run／cache／project／gist…`、`git remote` |
| `external_repo` | 對其他 repo 留言或寫入：`gh` 的 `-R`／`--repo`／網址指向本 issue 以外的 repo（**政策允許的 `gh pr／issue comment` 也檢查**；`approvals.py --repo` 由 `lead_run` 帶入） |
| `spend_credentials` | 花費或憑證：發佈套件（`npm publish`、`twine`…）、雲端 CLI（`aws`、`gcloud`、`az`、`terraform`、`kubectl`…）、`gh codespace`、`gh auth`、`ssh-keygen`、`gpg` |
| `system` | 系統權限與其他行程：`sudo`、`kill`、`systemctl`、`crontab`、`chown`… |
| `outside_workspace` | 寫入本 issue worktree 與 `<box>` 以外的位置（不可還原；含 `..`、符號連結、絕對路徑解析後在外面） |

- 自動放行是白名單，不是「不在重大清單就放行」；但白名單以外的非重大指令也不交給人，而是拒絕並指向替代做法。要讓某個常用指令直接放行，就在政策檔補一條 allow（改政策屬於決策，#124）。
- 限制：同上「以指令文字判斷的輔助防線」；行內程式碼、腳本內部的呼叫看不到，所以一律 `unverifiable` 拒絕。
