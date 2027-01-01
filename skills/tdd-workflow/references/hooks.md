# hook 範本：agent pane 內缺明確帳號的 gh 一律擋下（#101）

**由 init 寫在 `<ws>`（#622、#648）**：本 hook 由 init 的 `ws-harness` 項目註冊在 `<ws>/.claude/settings.json`；從 `<ws>` 啟動的 Claude Code 直接載入，worker 由 herdr_drive 以合併後的 `--settings` 帶入（見下方〈worker 載入 ws 層 harness〉）。目標 repo（含 software_factory 本身）不放 hook；不需要、也不應該加進全域 `~/.claude/settings.json`。這個 skill 不修改你的任何全域 Claude 設定檔。

## 做什麼
Claude Code、Codex 與 agy 的預設命令 hook `hooks/gh_explicit_account.py` 會先檢查是否建立 space（#690）。即使沒有 `HERDR_TRACKS_AGENT=1`，也會擋下 `herdr workspace create` 並提示使用者自行在 init tab 回答。`herdr workspace list` 不受這項檢查影響。

下表的 gh 帳號檢查只在 `herdr_drive.py` 設定 `HERDR_TRACKS_AGENT=1` 的 pane 生效。

| 情況 | 結果 |
|---|---|
| 指令沒有 gh 的資源類子命令（`gh auth …`、`gh --version`、`git …`） | 放行 |
| 指令自己帶 `GH_TOKEN=<值>`，或 pane 環境已有 `GH_TOKEN` | 放行 |
| 指令把 `GH_TOKEN` 清掉（`env -u GH_TOKEN`、`unset GH_TOKEN`、`GH_TOKEN=`） | 擋下 |
| 以上都不是（沒有帳號可用） | 擋下，並提示 `GH_TOKEN=$(gh auth token --user <帳號>) gh …` |
| 輸入不是合法 JSON、或不是 Bash 工具 | 放行（fail open） |

擋下時結束碼 2、說明寫到 stderr。

agy 不認結束碼：`<ws>/.agents/hooks.json` 的指令帶 `--agy`（#629），hook 讀 agy 的輸入（`toolCall.name`、`toolCall.args.CommandLine`），要擋時以結束碼 0 在 stdout 輸出 `{"decision": "deny", "reason": …}`；放行時不輸出，交還 agy 預設流程（實測 `{}` 會被當成拒絕、`"allow"` 會略過 agy 的權限確認）。agy 對非 0 結束碼與輸出錯誤一律放行，所以 agy 模式在輸入壞掉、工具名稱不是 `run_command` 或判定出錯時都輸出 deny（fail-closed）。真實 agy 1.5.26 實測：缺帳號的 `gh` 指令被擋、後面串的 `touch` 沒有執行；一般指令照常執行。

agy 的寫檔範圍（#637）：`<ws>/.agents/hooks.json` 對 `write_file`、`edit_file` 各掛 `edit_scope_guard.py --agy`。範圍來自 pane 環境 `HERDR_TRACKS_EDIT_GUARD`（lead_run 對 agy 的 test_writer 與重播角色傳 `--edit-guard`，herdr_drive 在 pane 初始化時 export；其他 agent 一律 export 為空，重用的 pane 不會留著前一個範圍）。沒有 `HERDR_TRACKS_AGENT=1` 或範圍為空時不輸出；有範圍時以 `toolCall.args.Path` 套用與 claude 相同的寫入判定，未知工具、輸入壞掉、範圍內容不完整或判定出錯一律 deny。agy 只在 cwd 或 `--add-dir` 的目錄找 `.agents/hooks.json`，所以 worker 必須以 `--add-dir <ws>` 啟動（herdr_drive 已帶）。真實 agy 1.5.26 實測：範圍外的 `write_file`、`edit_file` 與測試檔以外的寫入被擋，範圍內照常；子 agent（`invoke_subagent`）的寫入同樣被擋。builder 與遠端（`[machine]`）的 agy 不在此範圍。

## 註冊位置（`<ws>/.claude/settings.json`，#402、#622）
init 的 `ws-harness` 項目把下列 Bash 設定（節錄）寫在 `<ws>/.claude/settings.json`（#622）；路徑是 init 安裝在 `<ws>/.herdr-tracks/app/hooks/` 的絕對路徑，從 `<ws>`、`src` 或任何 worktree 啟動都指向同一份 hook（#624）：

```json
{
  "hooks": {
    "PreToolUse": [
      { "matcher": "Bash", "hooks": [
        { "type": "command", "command": "python3 -I <ws>/.herdr-tracks/app/hooks/gh_explicit_account.py" },
        { "type": "command", "command": "python3 -I <ws>/.herdr-tracks/app/hooks/no_edit_guard.py" },
        { "type": "command", "command": "python3 -I <ws>/.herdr-tracks/app/hooks/policy_guard.py" }
      ] }
    ]
  }
}
```

可與既有的全域 hook 並存（例如 `gh issue create` 必須帶 `--label` 與 `--body-file` 的檢查）：各自獨立判斷，任何一個擋下就會擋下。

預檢以 `<ws>` 設定為準（#402、#648，程式強制：`preflight.check_ws_hook`）：`<ws>/.claude/settings.json` 的 PreToolUse（matcher `Bash`）沒有註冊、指令用 `$CLAUDE_PROJECT_DIR` 或相對路徑、hook 檔不存在都是 ✗；目標 repo 的 `.claude/settings.json` 不算，只裝在全域也不算；全域與 `<ws>` 重複註冊時只給警告（同一個指令會執行兩次），由使用者自行從全域移除。沒設定 `workspace.ws_dir`（含空字串）或指向不存在的目錄時直接 ✗，提示先完成 tdd-workflow-init，不改讀全域設定（#652，程式強制：`preflight.check_policy`，繞過測試在 `tests/test_ws_policy_hooks.py`）。

非 SF 的目標 repo 不需要包含 SF 原始碼目錄 `<clone>/herdr-tracks/`。hook 與工具由 init 安裝到 `<ws>/.herdr-tracks/app/`（#397、#624）。

## 停用
- 標準 hook 由 init 管理（#1157）。只從設定檔移除某一筆時，預檢會列為缺少，下次安裝或升級會補回。
- `PreToolUse` 的標準項目會擋指令，不可停用。列名也無效，仍會補回。
- 其他標準項目（目前只有 `coordinator_stop.py`）由使用者逐項列名停用。先建立委託，再編輯 `<ws>/.herdr-tracks/upgrade-delegation.json`，在 `accepted` 底下該設定檔的 `disabled` 加入「事件 matcher 指令」，沒有 matcher 時寫 `*`。下次安裝或升級會移除該項，之後每次預檢都會列出停用的項目與影響。

  ```json
  {"accepted": {".claude/settings.json": {"disabled": ["Stop * python3 -I <ws>/.herdr-tracks/app/hooks/coordinator_stop.py"]}}}
  ```

  上例只列出相關欄位，請保留檔案的其他內容。比對到腳本路徑為止，後面的參數改版不影響停用。撤回委託會一併刪除停用記錄。
- 未設定 `HERDR_TRACKS_AGENT` 的 pane 只停用 gh 帳號檢查，建立 space 仍須使用者同意。

## 限制
- 以指令文字判斷，行內引號中的 `gh …` 也可能被當成呼叫（偏保守）
- 只攔 Bash 工具；其他方式（例如腳本內部呼叫 gh）要靠預檢的 `ghscan` 掃描
- 只在 Claude session 生效；遠端電腦（`[machine]`）照 #433 以上傳的設定檔帶入

## 與操作邊界政策的關係（#161）
這個 hook 也會檢查 `rm`（#821）。更新工作區後，請在 Codex 重新信任一次 `<ws>/.codex/hooks.json` 中加上 `--codex` 的 `gh_explicit_account.py` 指令。

一般工作階段中，只要有一個 `rm` 目標涉及 Git 工作樹或路徑無法解析，Codex hook 就會把原因寫到 stderr，以結束碼 2 擋下整條指令。Claude 對樹內目標仍回傳 `ask`。所有目標都確認在樹外時，兩者都回傳 `allow`。派工環境另依專屬暫存目錄規則處理。

更完整的允許與禁止範圍（push 主線、`--admin`、改 repo 設定、`rm` 的範圍等）由 `boundaries.md` 的政策檔定義；hook 要套用政策時，呼叫 `policy.decide_command(...)`，或用命令列 `python3 -I .herdr-tracks/app/shared/policy.py check-command --role <角色> "<指令>"`（結束碼 0＝允許、2＝禁止、3＝未涵蓋）。預檢會檢查本 hook 是否已註冊在 `<ws>/.claude/settings.json`（唯讀）。

# policy_guard 對 claude 管理角色套用政策（#1044）

init 在 `<ws>/.claude/settings.json` 的 `PreToolUse`（matcher `Bash`）註冊 `policy_guard.py`。lead、coordinator、admin 的指令由 `hooks/policy_guard.py` 強制套用政策檔，從 `<ws>` 啟動的主控 session 也適用。

角色依下列順序決定：

1. `HERDR_TRACKS_ROLE` 有值時使用該值。
2. 有 `HERDR_TRACKS_AGENT_NAME` 的是派工啟動的 worker，不套用管理角色規則，沿用各自的 shell 檢查。
3. 只有 `HERDR_TRACKS_ISSUE` 的是 `lead.launch` 啟動的 lead。
4. 其餘視為 coordinator。

第 3、4 點只在 hook 由 init 安裝於 `<ws>/.herdr-tracks/app/hooks/` 時適用。

hook 開始時只判定一次角色，派工、提交、合併順序與改派工腳本的檢查都使用這個結果。判定依 hook 程序的環境變數，在指令內清除或改寫 `HERDR_TRACKS_ROLE` 不會改變角色。推斷不出角色時不得派工，訊息會寫明缺少角色設定。

| 情況 | 結果 |
|---|---|
| 命中政策檔 deny、禁止路徑、`<box>` 控制檔或改寫歷史 | 擋下，結束碼 2，原因與可用的固定入口寫到 stderr |
| `git -C`、`timeout` 等包裝程式、命令替換、`bash -c` 內含上述指令 | 展開後再判定，同樣擋下 |
| 政策未涵蓋 | 放行，寫入 `<ws>/.box/approvals-<issue>.jsonl`，沒有 issue 編號時寫入 `approvals-<角色>.jsonl`。無法寫入記錄時擋下 |
| 未加引號的 Shell 群組、程序替換與動態指令名稱 | 擋下，請改成單純的指令 |

限制：只看 Bash 指令文字，腳本內部的呼叫看不到。從 `<ws>` 啟動且沒有角色變數的 Codex session 使用同一支 hook，也視為 coordinator。

# hook 範本：no_edit_guard 擋下編輯與刪除 issue、PR、留言（#224）

`hooks/no_edit_guard.py` 是另一個 PreToolUse hook，可與 [Git 與 GitHub 保護 hook（#157）](../../../herdr-tracks/hooks/README.md) 並用。

| 指令 | 結果 |
|---|---|
| `gh issue／pr edit`，旗標只有 `--add-label`、`--add-assignee`、`--remove-assignee`、`--add-reviewer`、`--remove-reviewer`、`--add-project`、`--remove-project`、`--milestone`、`--remove-milestone`、`-R` | 放行。移除標籤另依下列規則 |
| 移除標籤 | 只放行單一 `gh issue edit 5 --remove-label bug` 或 `gh pr edit 5 --remove-label docs` 形式。編號須為數字，標籤限英數、連字號、冒號、斜線，以逗號分隔。可在後面加固定值 `--add-label`，前面只可加固定值或 `gh auth token` 取得的 `GH_TOKEN`。上報標籤（含舊標籤）請用 `coordinator.py decide` |
| 複雜指令移除標籤、`gh api` 對 `labels` 路徑使用 DELETE 或 PUT | 擋下。指令文字提及 `gh` 和移除標籤的關鍵字也可能被擋，請把說明寫進檔案 |
| `gh api` 的方法含 `$`、大括號或反引號，且路徑是 `labels`、也含這些字元或沒有路徑；方法為 DELETE 或 PUT，且路徑含這些字元 | 擋下。無法確定是否移除標籤，方法與路徑請寫固定文字。`{owner}`、`{repo}` 也算大括號。指令替換含巢狀括號等寫法而讀不到方法或路徑時，讀不到的部分視為無法確定 |
| `gh pr edit` 的 `--base <分支>`、`--base=<分支>`、`-B <分支>`（只改目標分支，**基底不算內容**，#231），可與上面的放行旗標並用 | 放行 |
| `gh pr edit --base` 與 `--title`、`--body`、`--body-file`、`-t`、`-b`、`-F` 或未知旗標混用；`gh issue edit --base`（issue 沒有基底）；`gh api -X PATCH …/pulls/N`（即使只帶 `base`） | 擋下（改基底只走 `gh pr edit --base`） |
| `gh issue／pr edit` 帶 `--title`、`--body`、`--body-file` 或任何不在上面清單的旗標 | 擋下 |
| `gh issue／pr comment --edit-last`、`--delete-last` | 擋下 |
| `gh api` 以 PATCH／PUT／DELETE 打 issues、pulls、comments、reviews；或對 `…/issues/N`、`…/comments/ID` 帶 `-f`／`-F`／`--input` | 擋下 |
| `gh api graphql` 的 update／delete Issue、IssueComment、PullRequest、PullRequestReview 等 mutation，以及 `removeLabelsFromLabelable`、`clearLabelsFromLabelable` | 擋下。以 ID 移除無法辨識標籤名稱，普通標籤請用 `gh issue edit --remove-label` |
| 新增留言、建立 issue／PR、一般標籤與指派、唯讀查詢、非 Bash 工具 | 放行 |
| 輸入不是合法 JSON、Bash 指令不是字串、含 `gh` 但無法解析 | 擋下（**fail-closed**，與 `gh_explicit_account.py` 的 fail-open 相反） |

## 安裝與生效範圍
init 會在 `<ws>/.claude/settings.json` 和 `<ws>/.codex/hooks.json` 的 `PreToolUse`（matcher `Bash`）註冊 `no_edit_guard.py`，請勿重複加入。這支 hook 不檢查 `HERDR_TRACKS_AGENT`，在載入它的所有 session 都生效，包含使用者的主 session。擋下時結束碼為 2，原因寫到 stderr。

## 限制
- 以指令文字判斷：腳本內部、別名、拼接出來的 gh 呼叫看不到；`bash -c`、`eval` 與巢狀只解包到有限層數。
- 只攔 Bash 工具；網頁介面或其他工具的編輯不在範圍。
- 真正的保護是規則加政策檔（`policy.default.toml` 的 deny 規則，供 approvals 與預檢使用）；hook 是輔助。

# coordinator_stop 仍有可展開的 issue 時不允許停下（#317、#771）

`hooks/coordinator_stop.py` 先比對事件的 `session_name`，缺少時從 `transcript_path` 讀取同一 session 的 custom-title 或 agent-name。名稱須符合工作區代號加上 `-coordinator`，沒有代號時使用 `[coordinator] name`。其他 session 在查詢 GitHub 前放行。派工判斷沿用 `coordinator.py expand --dry-run`，只在 hook 程序的 `HERDR_TRACKS_ROLE` 為 `dispatcher` 時執行（#1152）。主 session 沒有這個變數，不會因為佇列可派而被擋下，仍保留討論記錄提醒。

| 情況 | 結果 |
|---|---|
| 主 session，佇列中有能開工的 issue | 放行，由派工 sub agent 的監看派出 |
| 派工角色，佇列中有現在能開工的 issue | 擋下：輸出 `{"decision": "block", "reason": "…先執行 coordinator.py expand --state <檔>…"}` |
| 沒有能開工的 issue（全部相依未解、檔案重疊、名額已滿或佇列為空） | 放行 |
| `stop_hook_active` 為 true | 放行（上一次已擋下並提示 `expand`；避免把 session 困在迴圈），原因寫到 stderr |
| 無法辨識 session 或缺少佇列 | 放行 |
| 有佇列但尚未建立狀態表 | 依空狀態表判斷是否可派工 |
| 沒給 `--state`、或計算失敗（設定、gh） | 放行，原因寫到 stderr（不把 session 困住） |

## init 自動安裝
init 產生的 `<ws>/.claude/settings.json` 包含下列設定，重跑時沿用同一份來源。

```json
{
  "hooks": {
    "Stop": [
      { "hooks": [ { "type": "command", "command": "python3 -I <ws>/.herdr-tracks/app/hooks/coordinator_stop.py --state <ws>/.box/coord/state.json" } ] }
    ]
  }
}
```

`--state` 與 `dispatch`、`expand` 共用狀態表。佇列與設定內容不變時，hook 在 60 秒內重用同目錄的 `state.stop.json`，包含空結果。期間資源或 GitHub 相依關係的變化可能延後反映。

# hook：edit_scope_guard 限制 claude 各角色的檔案編輯與 shell 指令（#428、#433、#1151）

`hooks/edit_scope_guard.py` 是 Claude Code 的 PreToolUse hook。claude 以 `--permission-mode auto` 執行，檔案編輯不出核准提示，approvals 看不到；這個 hook 讓 claude 各角色在 Write、Edit、MultiEdit、NotebookEdit 時套用與 codex 編輯提示相同的判定（`approvals._classify_edit`），builder 另外不可修改測試檔（#1151）。

下表前兩列與 Bash 寫檔目標的兩列是寫測試者的規則，其他角色另列。

| 情況 | 結果 |
|---|---|
| 寫入 worktree 內的測試檔（`pr_gates.TEST_RX`）、自己這一輪的結果檔、`<ws>/.box` 的 commit 訊息檔 | 放行 |
| 寫入實作檔、worktree 與 `<box>` 以外的路徑、`<box>` 的控制檔 | 擋下，結束碼 2，stderr 以「已擋下」開頭 |
| builder（`--role builder`，#1151）寫入 worktree 的非測試檔、自己這一輪的結果檔與留言檔、`<box>` 的非控制檔 | 放行 |
| builder 寫入 worktree 內的測試檔（相對路徑與符號連結先解析成實際位置）、worktree 與 `<box>` 以外的路徑、`<box>` 的控制檔 | 擋下（#1151） |
| researcher（`--role researcher`，#1151）寫入自己這一輪的結果檔與留言檔以外的路徑 | 擋下 |
| Bash 的寫檔目標（重新導向、`tee`、`rm`、`mv` 的來源與目的、`cp`、`touch`、`sed -i`、`perl -i`、`truncate`、`dd of=`，含 `cd`、`sh -c`、`env` 前綴）是測試檔或 `<box>` 的非控制檔（#433，`approvals.test_writer_shell`） | 放行 |
| Bash 的寫檔目標是實作檔、範圍外或 `<box>` 控制檔；含 `$( )`、反引號、子 shell、`xargs` 交給寫檔程式、`find -exec／-delete` 看不出目標 | 擋下（#433） |
| 驗收 tester、reviewer（spec、standards、最後把關）與 researcher 的 Bash（`--role tester`／`reviewer`／`researcher`，#609、#1151）：以 `approvals.decide` 判定，與 codex 指令核准提示同一條路徑；只有放行（approve）通過，拒絕與上報都擋下（hook 沒有可上報的對象）。`accept.py --replay` 對驗收 tester 與 reviewer 放行，`probe.py` 的固定寫法只對驗收 tester 放行（#1223），`post_review.py` 只對 reviewer 放行；`gh pr comment --body-file`、唯讀 `git`／`gh` 放行；`git` 寫入、檔案寫入、`commit_tdd.py`、環境變數前綴、絕對路徑與複合指令擋下；帶 `--repo` 時指向其他 repo 的 `gh` 指令擋下 | 依判定 |
| 其他工具（Read 等） | 放行 |
| 輸入不是 JSON、格式不符、沒有寫入路徑或指令 | 擋下（fail-closed） |

## 安裝（由程式做）
不改任何 `settings.json`。`lead_run` 派出任何 claude 角色都以 `herdr_drive.py --edit-guard "<hook 指令>" --shell-guard "<hook 指令>"` 啟動，檢查角色取自 `CLAUDE_GUARD_ROLES`，不在表內的角色拒絕啟動（#1151）。`herdr_drive` 把 PreToolUse（matcher `Write|Edit|MultiEdit|NotebookEdit` 與 `Bash` 各一筆）併入既有關閉提示建議的同一個 `--settings` JSON。遠端（`--machine`）改把同一份設定寫成 `<box>/<agent>.settings.json`、以 scp 上傳到遠端暫存目錄，再以 `--settings <遠端路徑>` 啟動；上傳失敗就不啟動（#433）。遠端啟動前另做 hook 自我檢查：以 ssh 在遠端執行每個 hook 指令原字串，經 stdin 送兩個假事件，Write 沒有路徑必須回 2、Read 必須回 0，不符或逾時就不啟動並以結束碼 4 回報原因（#437）。hook 指令帶 `--role <檢查角色> --worktree <worktree> --box <box> --ws <ws> --agent <名稱>`（有 repo 時加 `--repo <owner/name>`），不依賴環境變數。`--role` 為 `test_writer`、`builder`、`tester`、`reviewer` 或 `researcher`（#428、#470、#609、#1151）。

## 限制
- 遠端的 hook 指令要在遠端機器可執行（路徑與 python）。`lead_run` 對標為遠端的角色（`remote_roles`，目前沒有任何流程會設定，`lead_run` 仍不派遠端角色）改以 `[machine] remote_home` 為遠端 `<ws>` 組指令：skill、worktree、`--policy` 以相對 `<ws>` 的路徑接到 `remote_home`（一律斜線），`--box` 為 `remote_home/herdr_box`（與 driver 預設 `--remote-box` 相同），`--ws` 為 `remote_home`；`remote_home` 是磁碟機代號開頭（Windows）用 `python`，否則用 `python3`。路徑不在 `<ws>` 底下（例如 `[policy] file` 放在 `<ws>` 外）就拒絕組指令，不退回本機路徑；本機角色維持原指令（#612）。自我檢查經 ssh 的預設 shell 執行，抓得到沒有 python3、hook 路徑錯誤、hook 回 0；抓不到 claude 在遠端執行 hook 時所用 shell 的引號差異與 claude 版本對 hook 協定的變更（#437）。
- 以直譯器腳本（`python3 -c`、自製腳本）間接寫檔看不出目標，不在範圍，仍由 `commit_tdd` 與 PR 閘門的測試檔限制擋下。
- 實測（#433）：丟棄式非 git 目錄以 `--settings` 帶兩筆 hook 啟動 claude，Write 測試檔成功；Write 實作檔、`echo z > src/b.py`、`mv tests/test_x.py src/c.py` 都以「已擋下」被擋，實作檔沒有產生。

## worker 載入 ws 層 harness（#623）

`lead_run` 交給 `herdr_drive.py` 的參數一律帶 `--ws <ws>`。本機 worker 依 CLI 加上（#621 實測）：

- claude：`--add-dir <ws>`（載入 `<ws>/.claude/skills` 與往上找到的 `CLAUDE.md`），並把 `<ws>/.claude/settings.json` 的 hooks、關閉提示建議與上面的 edit／shell guard 合併成**一份** `--settings` JSON。CLI 只認最後一個 `--settings`，所以不另加第二個；`--add-dir` 不會載入該目錄的 settings。`<ws>/.claude/settings.json` 不存在或無法解析時不啟動。lead_run 傳入的授權目錄若實際路徑在 `<ws>` 底下就不再另帶 `--add-dir`（#660）：claude 2.1.351 對含 `.git` 的附加目錄會停在「Adding a new directory」確認畫面，而 `.box` 與 `replay` 固定含 `.git`；只帶 `<ws>` 時不提示，`.box` 與 worktree 的共用 `.git` 仍可寫。`<ws>` 以外的目錄照帶；確認畫面出現時 herdr_drive 不送任何輸入，以 `trust_folder` 回報。
- codex：`-c 'project_root_markers=[".herdr-tracks"]'`，讓 AGENTS.md、`.agents/skills` 與 `.codex/hooks.json` 從 `<ws>` 載入；可寫範圍不變（仍是 cwd 與 `--add-dir`）。hook 要使用者在 init 時信任一次。
- agy：`--add-dir <ws>`。
- 遠端（`--machine`）不帶這些參數，維持上傳設定檔的做法。
