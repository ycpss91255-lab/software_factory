# 完成後清理並明確記錄（#114）

workflow 完成後，本機 worktree、herdr 的 tab／pane／agent、遠端暫存都要關閉，並把清理結果寫回 issue。實作在 `tools/cleanup.py`。遠端分支由平台刪除（repo 設定 `delete_branch_on_merge`，見 #115），不在本工具範圍。

## 清理範圍

| 對象 | 動作 | 依據 |
|---|---|---|
| 本機 worktree 與本機分支 | 呼叫 `worktree-prune.sh <ws> --branch <分支>`：已併入 main 才刪；有未提交變更或未推送提交的保留並警告 | #35、#36 |
| herdr tab（標籤 `i<n>`） | `herdr tab close`；tab 內有非本 issue 的 agent 時不關 tab，只關本 issue 的 pane，並記為未清理 | 一個 issue 一個 tab |
| herdr pane 與 agent | 名稱符合 `i<n>-<agent>-<任務>` 的 agent，關閉其 pane；`i7` 不會誤中 `i70` | agent 命名規則 |
| 資料夾信任記錄 | 加 `--trust-script <trust.py>` 時，worktree 刪除之後呼叫 `trust.py --path <ws>/.worktree/<分支> --remove --apply`：只移除該 worktree 精確路徑的記錄（寫前備份），不動上層與其他路徑；失敗不中止其餘清理 | #168 |
| 遠端機器 | `herdr --machine <標籤>` 同樣關 tab 與 pane；刪除遠端暫存目錄中的 `i<n>-*` 檔（只刪本 issue 的）；以 `--remote-worktree` 指定時，用 `rmdir /s /q` 刪遠端 `.worktree` 底下的 worktree（路徑不含 `\.worktree\` 就拒絕，絕不動 `src`） | #86、#151 |
| driver 的 state、result、task 檔 | 只有 **issue 已關閉**才刪本 issue 的檔案；未關閉就保留並記為未清理 | `herdr_drive.py` |

## 安全
1. PR 必須已合併（以 `gh pr view` 查證），否則整份計畫拒絕；唯一例外見下方「PR 已關閉未合併（`--closed-unmerged`，#217）」。
2. 只動屬於該 issue 的資源，不動其他 issue 或使用者自己開的 tab 與 agent。
3. 預設只 dry-run（唯讀預覽，worktree 只跑 `--dry-run`）；加 `--execute` 才動手。
4. 單項失敗不中止其餘項目；失敗項會列在留言的「未清理」並使結束碼為 1。
5. 不使用 `rm`；沒有 `branch -D`（`--closed-unmerged` 的情形除外）；`git worktree remove --force` 只在一般移除失敗、且已確認無未提交與未推送內容時才重試。
6. 每個外部指令都有逾時（`worktree-prune.sh` 的每個 git 步驟預設 60 秒，由 `WT_TIMEOUT` 調整；外層另有總時限），不讀 stdin、git 不跳互動提示；逾時結束碼 124，記為失敗並繼續。順序固定：關 pane 與 agent → 刪 worktree → 刪本機分支 → prune。卡點與處理見 `boundaries.md`。

## 用法
```bash
# 先 dry-run（預設）
python3 -I tools/cleanup.py --issue 7 --pr 12 --repo <org>/<repo> --gh-user <admin帳號> \
  --ws <name>_ws --branch feat/7-demo --prune tools/../worktree-tools/scripts/worktree-prune.sh --box <box>
# 確認後執行，並輸出清理留言
python3 -I tools/cleanup.py ... --execute --comment-out <box>/i7.cleanup.md
```
遠端另加 `--machine <標籤> --ssh-target <user@host> --ssh-key <私鑰> --remote-box <遠端家目錄下的相對目錄>`。`--gh-user` 的 token 只在行程內取得，不出現在參數列與輸出。

## PR 已關閉未合併（`--closed-unmerged`，#217）

PR 關閉但未合併（例如決定改用乾淨分支重做）時，worktree 與信任記錄仍要清。預設仍拒絕（狀態為 `CLOSED` 時拒絕訊息會提示此旗標）；明確加 `--closed-unmerged` 才放行，且同時要符合：

- 該 PR 的狀態是 `CLOSED`（開著的 PR 即使加旗標也拒絕；已合併的照一般流程，不需要旗標）
- 本機分支 tip 已在遠端：`git ls-remote --heads origin <分支>` 的 tip 等於本機 tip（查不到遠端、遠端沒有同名分支或 tip 不同，都視為不符，不猜）
- worktree 沒有未提交內容（`git status --porcelain` 為空）

任一不符就**整份計畫拒絕**，不關 pane、不刪任何東西，並在輸出的 `reason` 列出所有原因（先推送或處理未提交內容再重試）。放行後 worktree 以 `worktree-prune.sh --branch <分支> --closed-unmerged` 刪除（唯一用 `branch -D` 的情形，prune 自己仍檢查未提交與未推送），其餘項目（pane、信任記錄等）與一般清理相同。遠端分支與舊 PR 不動。

```bash
python3 -I tools/cleanup.py --issue 7 --pr 12 ... --closed-unmerged            # 先 dry-run
python3 -I tools/cleanup.py --issue 7 --pr 12 ... --closed-unmerged --execute
```

## 清理留言
`--comment-out` 產生的留言同時是一則 `phase=cleanup` 的交接留言（格式見 `handoff.md`）：

- 人看的清單：已清理的 worktree 與分支、tab、pane 與 agent（名稱與 id）、遠端暫存檔、driver 檔案；以及**未清理的項目與原因**。
- 路徑一律改寫成相對於 `<name>_ws` 的形式，不留絕對家目錄路徑；通過隱私掃描。
- 機器區塊：有失敗項 `status` 為 `failed`，否則 `ok`；`task_hash` 為 `cleanup-i<n>-pr<m>`，重跑不重貼。

貼到 issue 的指令（admin 帳號）：

```bash
GH_TOKEN=$(gh auth token --user <admin帳號>) gh issue comment <n> -R <org>/<repo> --body-file <box>/i<n>.cleanup.md
```

## 完成即關閉、不保留（#188）
issue 完成後，與它相關的 herdr agent、pane、tab 全部關閉，不留閒置：

| 時機 | 誰關 | 關什麼 |
|---|---|---|
| 階段結果收齊後 | `lead_run.py` | 剛完成的 builder、tester、reviewer 的 agent pane（只關名稱完全相符者）；退回修正需要時由 herdr_drive 重新啟動 |
| 本 issue 清理時 | `cleanup.py` | 本 issue 的其餘 pane 與 tab；結束後再讀一次 agent 清單，列出殘留 |
| 收到 `done` 回報後 | coordinator | lead 與 `i<n>` tab（lead 無法關閉自己） |
| 收到 `blocked`、`needs-decision` | 不關 | 保留 lead 與 tab，等使用者決定 |

關閉後依命名（`i<n>-` 前綴、`i<n>` 標籤）檢查 `herdr agent list` 與 `tab list`，仍有殘留就重試一次，仍在的記在狀態表（`closed.residual`）與清理留言「關閉後仍存在的 agent」。不動其他 issue 或使用者自己開的 tab（tab 內有別人的 agent 時只關本 issue 的 pane）。

孤兒掃描：`coordinator.py sweep --state <狀態檔>` 預設只列出已完成卻還存在的 agent 與 tab，加 `--close` 才關閉並記錄；`--done 7,9` 可補上呼叫端已確認完成的 issue。

## 與自動清理的分工
#37（`post-merge` hook）與 #38（`gh pr merge` 後同步 `src`）實作後會自動觸發本機 worktree 的清理；herdr 資源與清理留言仍由本工具負責。

## 刪除後驗證路徑已消失（#197）

只看結束碼不可靠：Windows 上資料夾被 pane 的工作目錄或程序占用時，`rmdir /s /q` 會刪光內容、資料夾本身刪不掉，印出「檔案正由另一個程序使用」，結束碼卻是 0。

- 遠端 worktree：刪除後以 `if exist "<路徑>" (exit 1) else (exit 0)` 驗證；仍存在就重試一次，仍存在則該項記為失敗，原因寫「仍存在（可能被 pane 或程序占用）」，並列入清理留言的「未清理的項目與原因」
- 本機 worktree：`worktree-prune.sh` 輸出「已刪除：<路徑>」的路徑必須真的不存在，否則記為失敗；輸出「警告：」的保留項目（未提交變更、未推送提交）不算失敗
- 順序不變：先關閉該資料夾內的 pane 與 agent，再刪除；占用多半就是 pane 沒關乾淨
- dry-run 不刪除也不驗證；單項失敗不中止其餘清理
