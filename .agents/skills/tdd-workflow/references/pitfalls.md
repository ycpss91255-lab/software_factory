# 已知的坑

## 遠端與 herdr

- `--remote-box` 必須在遠端 agent 的 cwd 底下，否則 blocked（讀取工作目錄外的權限提示）。
- 信任資料夾提示（Quick safety check）每個新 cwd 都會出現一次，只能由使用者在遠端按；driver 遇到會回傳 blocked（exit 3）。
- 遠端預設 shell 是 cmd，不是 PowerShell：不能用 `;` 串命令、巢狀 `mkdir` 要用反斜線（driver 已處理）。
- cmd 輸出是 cp950，Python 解碼需 `errors="replace"`（driver 已處理），否則 `UnicodeDecodeError`。
- 遠端路徑：scp 用相對家目錄的路徑（`herdr_ctest/.box/x`），給遠端 agent 看的訊息用絕對路徑（`C:/Users/<user>/...`）。
- agent 啟動被擋（herdr 回 `agent_not_ready`／`blocked during startup`）或執行中 blocked 時，driver 會讀 pane 最後 80 行、遮蔽 token，歸類後以 exit 3 回報 `{"status":"blocked","reason":…,"hint":…,"screen":…}`；driver 只讀不按鍵，不代使用者確認任何提示（唯一例外：任務內容改變而 agent 停在舊任務的核准提示時只送 `esc` 拒絕，絕不批准，見 `lead.md`「核准提示」，#535）。
  - `reason`：`trust_folder`（資料夾未信任，補法見 init 的信任步驟）、`outside_cwd`（讀取工作目錄外）、`login_required`（CLI 未登入）、`unknown`（讀 `screen` 判斷）。
  - 歸類規則集中在 `herdr_drive.BLOCK_RULES`，新增提示樣式只需加一列；處理完後以相同參數重跑即可接續。
- 讀取被擋畫面的來源（#196）：Windows 上 `agent read --source recent-unwrapped` 常只回空白，同一個 pane 用 `--source visible`（或 `pane read`）才讀得到完整對話框。driver 與 coordinator 都先讀 `visible`，空白才退回 `recent-unwrapped`；兩者都只讀不按鍵，讀到的內容一律先經 `redact`。注意已結束的 agent 另當別論：讀最後回報仍用 `recent-unwrapped`（需要完整對話，`--lines` 要夠大）。
- `herdr machine reconnect` 與 `herdr machine add` 需使用者互動輸入密碼，agent 不代跑。
- 遠端 gh 帳號需在遠端自己登入。
- herdr 轉發連線失敗不代表遠端沒套用變更；重試前先檢查遠端狀態。
- 裸 `herdr`（沒有子命令）會開 TUI，不要拿來探測。
- agent 完成回報是 `idle`／`done`；啟動 `--wait` 前剛送出時可能仍是 idle，所以用 `prompt --wait` 確認真的開始動作。
- fish＋Tide 的 prompt worker 殭屍會讓 `herdr agent start` 回 `agent_pane_busy`，只有 pane 收到下一行輸入才會回收（#471）。新建的 pane 一律「busy → 送一行內建 marker（settle）→ 重試」；重用的 slot pane 與 `--use-pane` 只在 `herdr pane process-info` 證實前景全是 shell 本身（shell_pid 在前景、其餘前景行程與 shell 同名）時才 settle 並重試，讀不到或前景有其他程式就不送任何輸入、直接回報；重用 pane settle 失敗不關 pane（#534）。`herdr_drive.ensure_agent`、`lead.launch`、`coordinator.dispatch` 共用 `start_with_retry`。
- 上一條的根因（#548）：Tide 的 `fish_prompt` 每次重畫都在背景開 `fish -c … _tide_2_line_prompt` 並 disown，結束後留成前景殭屍；settle 行本身會觸發重畫、換一個新殭屍，所以重試幾乎贏不了（實測 10 個新 pane 經 4 次重試全部 busy）。本機初始化行（`pane_init_cmd`、`coordinator.dispatch` 的 `shell_ready_cmd`）最前面以 `QUIET_PROMPT` 只在 `$FISH_VERSION` 非空時把該 session 的 `fish_prompt` 換成簡單 prompt，舊殭屍在這行執行時回收、之後不再產生；不改使用者全域 fish 設定，bash／sh 下略過，remote（PowerShell）不變。settle＋重試保留為後備。修正後實測 10 個新 pane＋10 次重用 pane 第一次 agent start 全部成功。

## agent 與流程

- codex 的 sandbox 連不到 docker socket，每個指令需個別批准（supervisor 只按單次 `y`）。
- workflow 原生 subagent 無法中途傳訊；要改規則必須停掉重啟。herdr pane 內的 agent 可即時引導。
- sub-issue 連結只由 owner 帳號（admin）處理。#53 實測：只有 pull 權限的 agent 無法建立 sub-issue 關聯；agent 至少要 triage（builder 要 write），但 agent 不開 issue、不連結 sub-issue、不合併，由 admin 處理。
- 不使用 fork：seggpt 專案原本讓 agent 只有 pull、把分支推到自己的 fork 再開 PR；本工具依 #53 改成 builder 有 write、直接推 feature branch 到主 repo（`push origin <branch>`）。fork 的 PR 會被視為外部 PR，受 #83（外部 PR 不可用 self-hosted runner）限制；同 repo 的 feature branch 不受影響。代價是 builder 對主 repo 有寫入權，所以 `main` 必須有 ruleset（需 PR、禁直接 push 與 force push，見 #96），agent 帳號不得為 admin、不得在 bypass 名單。
- 預設不要讓 agent 修改 SSH 授權、`~/.bashrc`、`curl | sh`；使用者明確允許才做。

## 全域 Bash hook（global_guard）

- `gh issue create` 必須帶 `--label` 與 `--body-file`。
- body 檔不可和 `gh issue create`／`gh issue comment` 寫在同一個 command：先用 Write 工具寫檔，再用另一個命令呼叫 gh。
- `--body-file` 的路徑必須是字面值，不可含 `$VAR`、`$(...)` 等 shell 展開，否則 hook 判定讀不到而擋下。
- 標題含 shell 展開也會被擋。
- `git commit` 必須明示作者：`git -c user.name=<name> -c user.email=<id>+<name>@users.noreply.github.com commit ...`；不使用私人 email。`<id>` 用 `gh api user --jq .id` 取得（先單獨執行取得，再把數字字面寫進 commit 命令）。builder 例外：不直接 `git commit`，經 `commit_tdd.py` 以 pane 預設的 noreply 身分提交（見 `boundaries.md`「commit 的方式」，#303）。
- 全域 hook 與使用者設定屬於「閘門」，agent 不自行修改。

## 已關閉未合併的舊 PR 永久擋住重做（#216）

續跑偵測原本只看 PR 內文的 `Closes #<n>`，不看分支名；舊 PR 關閉未合併後，改用乾淨分支重做仍找到舊 PR，判為「已關閉未合併，無法續跑」而 blocked（第七次試跑 #157、#158 的 #194、#195）。

- 規則：只有 head 分支名等於本次分支的 PR 才是「同一次工作」；分支名不同的已關閉舊 PR 視為可新開
- 同分支名的舊 PR 要重做時，用 `lead_run.py --ignore-pr <n>` 明確放棄（只限已關閉未合併；issue 留下記錄與機器標記，重跑自動讀回）；放棄後新一輪改用 `-r<k>` 分支，不重用同名分支，避免推送非快轉（#521）
- 不要用刪除或改寫舊 PR 的方式繞過；舊 PR 與遠端分支保留作為歷史
- **行為變更（#243）：** 同分支名的 PR 已關閉未合併，現在不再 blocked，而是 lead 自動整組關閉 issue team；同分支名的舊 PR 要重做時務必先 `--ignore-pr <n>`，否則剛啟動的 team 會被關掉（重跑冪等，補 `--ignore-pr` 後重新 `dispatch` 即可）；新一輪會改用 `-r<k>` 分支（#521）

## 其他

- 不用 `git add -A` 把 `__pycache__` 帶進 commit；用 `python3 -I`、明確指定要 add 的路徑。
- 空的 repo 沒有任何分支；第一次 push 直接建立分支，不會有 PR 的 base。

## gh 的 stderr hint 會破壞 JSON 解析（#204）

新版 `gh`（例如 `gh pr view`）會在 **stderr** 印「hint: if you need to wait…gh event listen…」。若把 stdout 與 stderr 合併後再 `json.loads`，會得到 `Extra data`，lead 在 builder 之後的步驟全部中斷。

- 規則：解析 JSON 只用 stdout；成功（結束碼 0）時 `lead_io._default_run`、`coordinator._herdr_run`、`cleanup._run(stdout_only=True)` 都只回 stdout，失敗時才合併 stderr 供錯誤訊息使用
- 防禦：`lead_io._parse_json` 容忍前後混入的文字，仍無法解析就丟含片段的 `GhError`，不丟 `JSONDecodeError`
- `worktree-prune.sh` 等腳本的警告在 stderr，清理留言要看得到，所以 `cleanup._run` 預設仍合併兩者，只有解析 JSON 的呼叫加 `stdout_only=True`
