# 如何驗證

## 一鍵驗收

從乾淨的 linked worktree 根目錄執行，驗收對象就是該 worktree（#657）。腳本在檢出前拒絕主工作樹，並在驗收 worktree 留下 detached HEAD。`--branch` 必須以 `--base <ref>` 指定比較基底（PR 的目標分支，例如 `origin/agent` 或 `origin/milestone/vX.Y.0`），沒給就以參數錯誤拒絕；`--pr` 使用 `refs/remotes/origin/<基底分支>`，也可用 `--base` 覆寫。驗收前請更新基底 ref。

```sh
python3 -I <ws>/.herdr-tracks/app/tools/accept.py --branch '<分支>' --base 'origin/<PR 目標分支>'
```

## 重跑紅綠（reviewer、驗收 tester，#572）

spec、standards、最後把關 reviewer 與驗收 tester 重跑紅綠只用這個固定入口；lead_run 的任務文字已帶入字面值，照原樣單獨執行：

```sh
python3 -I <ws>/.herdr-tracks/app/tools/accept.py --replay --worktree <worktree> --branch <分支> --base origin/<基底> --box <box> [--head <審查對象 40 位 SHA>]
```

- 參數照此順序；政策只放行這個形狀給 reviewer 與 tester，`--pr` 與其他形狀、自己用 `mktemp`、`git worktree add`、`git archive` 建快照都拒絕。
- 只讀 `--worktree` 所在 repo，不檢出、不改 HEAD、不動 worktree 清單；給 `--head` 時分支不等於它就拒絕。
- 在 `<box>` 下建拋棄式快照（`git clone --shared --no-checkout`，物件經 alternates 共用，依賴 git 的測試照常可跑），跑完刪除，失敗或例外也刪。
- 對 `<基底>..<分支>` 內每個綠 commit 的每一行 `Red:`，以紅 commit「指令」段的指令在紅、綠各跑一次：紅須非 0、綠須為 0。指令只接受 `[PYTHONDONTWRITEBYTECODE=1] python3 [-I] -m unittest|pytest …`（可帶 `cd <相對目錄> &&`、`TMPDIR=…`（改用快照內暫存）與結尾 `2>&1`、`| tail …`；多行逐行執行，略過括號說明；也接受指令與標題同一行、內容未縮排到空行為止，#664），以 argv 執行、不經 shell、不帶 token。
- 重跑指令以封閉環境執行（#594）：只保留 `PATH`、`HOME`、`LANG`、`LANGUAGE`、`LC_*`、`TZ`、`USER`、`LOGNAME`、`TERM`，加上指令的 `PYTHONDONTWRITEBYTECODE` 與快照內 `TMPDIR`；呼叫者的 `HERDR_*`、`CLAUDE*` 等 session 變數一律不帶，結果不受 reviewer 的 agent 環境、也不受該提交是否已有 #556 影響。
- 縮小到紅 commit 的測試（#594）：`unittest discover` 指令沒有 `-k` 時，改跑紅 commit 改到的測試方法（`-p <檔名> -k '*.<類別>.<方法>'`，紅綠兩端同一組），以「實跑：」印出；找不到改到的測試方法、或是 pytest 等其他形狀時照原指令。重跑驗證的是「這組紅燈測試在紅失敗、在綠通過」，分支上紅綠交錯也能逐組判讀；全套是否全綠由一鍵驗收與 CI 把關。
- 設定 `[remote_test]` 時，紅燈與綠燈都在遠端測試機執行，各組平行，同時數取 `max_parallel` 與遠端當下可用資源的較小值，結果仍依提交順序印出，判定規則與本機相同（#1228）。遠端快照只有單一提交，依賴提交歷史的測試結果可能與本機不同。沒有設定時在本機逐組執行。
- 遠端重跑的所有組別共用少量 SSH 連線，工具檢查、資源查詢與過期清理各只做一次。`[remote_test]` 的 `max_connections` 是連線數上限，`max_prepare` 是本機同時準備快照與打包的上限，兩者預設 4，只影響重跑。連線中斷時降低同時組數，只重試中斷的組別，仍失敗才回報可重試，沒有判定結果（#1260）。
- 遠端執行未完成時不印出任何一組的判定，也不改在本機執行（#1228）。結束碼 `75` 是連不上、中斷或遠端可用記憶體不足，可以重試。結束碼 `78` 是設定錯誤、缺少工具、結果不完整或遠端仍有殘留，須先排除。兩者都不是審查不通過。
- 逐組印出 `紅 <SHA> 綠 <SHA>：通過／不通過`、指令（與實跑指令）、紅綠各自的退出碼、`結果：`（從完整輸出擷取 `Ran N tests`、`OK`／`FAILED (...)`）與非空的輸出末 20 行；結束碼 `0` 全部通過、`1` 有不通過。
- 紅燈原因（#594）：紅 commit「失敗輸出摘要」列出 `test_*` 名稱時，在紅端完整輸出找 `FAIL:`／`ERROR: <名稱>`（pytest 為 `FAILED …::<名稱>`），至少一個出現印「符合」並列出未出現者，一個都沒出現印「不符」並判該組不通過；沒列名稱印「未比對」，不影響判定。指令含 `just test system` 或 `bats test/bats/system/<檔案>.bats` 時以 `[test] command` 逐檔執行，每個檔案在紅端都要失敗且出現摘要列出的名稱，任一檔不符就判該組不通過。沒有設定 `[test] command` 時印出原因並判不通過（#1029）。其他形狀的指令、`Red:` 不在本分支之前、範圍內沒有紅綠對都印出原因並判不通過；reviewer 照實回報「無法重跑」，不改用其他方式。

## 執行反例（驗收 tester，#1223）

驗收 tester 執行反例只用這個固定入口，lead_run 的任務文字已帶入工作樹與 head：

```sh
python3 -I <ws>/.herdr-tracks/app/tools/probe.py --worktree <worktree> --head <審查對象 40 位 SHA> --timeout <秒數> <<'PY'
assert 1 + 1 == 2
PY
```

- 反例是 Python 程式，從標準輸入提供。副本建在 `<box>/replay`，內容是 `--head` 的提交，不含 worktree 未提交的修改，目前目錄是副本根目錄。
- box 取自 `HERDR_TRACKS_BOX`，沒有設定時用 `HERDR_TRACKS_WS` 下的 `.box`。
- 環境變數只保留重跑紅綠的那份清單，另設副本內的 `TMPDIR`，帳號 token 不帶入。家目錄沿用原值，CLI 已存的登入不在清除範圍。
- `--timeout` 為 1 到 600 秒。逾時或收到 SIGINT、SIGTERM、SIGHUP 時停止反例的程序群組。反例自行建立新 session 的程序不在群組內，不會一併停止。
- 結束時刪除副本，末行印出結束碼。反例自己的結束碼照原值回傳，`124` 是逾時，`125` 是反例沒有執行或副本沒有刪除，參數錯誤是 `2`。
- 副本只隔離目前目錄。反例以絕對路徑寫入其他位置時，這個入口不會阻擋。

## 驗收 PR

有權限的驗收者可明確指定 GitHub 帳號後驗收 PR。Builder 依操作政策執行本機測試。

```sh
GH_TOKEN=$(gh auth token --user '<user>') python3 -I <ws>/.herdr-tracks/app/tools/accept.py --pr '<PR編號>'
```

檢出失敗或 HEAD 不符即中止。檢出後逐項列出兩套測試、隱私掃描、ghscan、提交作者信箱、追蹤的 `.pyc` 與提交訊息個資掃描的結果。退出碼 `0` 表示全部通過，`1` 表示驗收失敗。

## 單元測試（不連真實主機、不跑真實 agent）

在 `<clone>/herdr-tracks/` 目錄：

```
python3 -I -m unittest discover -s tests -v
```

確認 `Ran … tests` 顯示有執行測試、測試摘要以 `OK` 開頭，且指令結束碼為 `0`。只需 Python 3.11 以上（用到 `tomllib`），不需額外套件。

## 預檢

```
python3 -I .herdr-tracks/app/use/preflight.py <clone>/herdr-tracks/config.example.toml
```

範例檔使用佔位值 `owner/repo` 和 `example-*` 帳號，預檢可能不通過。檢查項目和結果會隨設定與執行環境而變。請改用實際設定檔，依結束碼判讀：

- `0`：全部通過，末行的通過數等於總數。
- `1`：有項目未通過。依各個 `✗` 下方的 `→` 提示修正後重跑。
- `2`：無法讀取設定檔，請檢查路徑、讀取權限與 TOML 格式。

## Windows 端對端

前置：已完成 `references/remote-windows.md`，遠端有一個已信任的資料夾，且該資料夾的 pane 內已有 claude agent（或讓 driver 啟動）。

task.md：

```
這是連線測試。不要修改任何檔案，只需回報目前的作業系統名稱與目前工作目錄。
```

schema.json：

```
{"type":"object","required":["os","cwd"],"properties":{"os":{"type":"string"},"cwd":{"type":"string"}}}
```

執行：

```
python3 -I .herdr-tracks/app/use/herdr_drive.py --name ctest-claude --task-file $PWD/task.md --schema-file $PWD/schema.json \
  --use-pane <遠端 pane id> --machine <label> --ssh-target <user@host> --ssh-key ~/.ssh/id_ed25519_herdr \
  --remote-home C:/Users/<user> --remote-box <遠端工作資料夾>/.box --cwd 'C:\Users\<user>\<遠端工作資料夾>' \
  --box $PWD/.box --timeout-s 240
```

預期輸出（欄位值依機器而異）：

```
{"status": "ok", "result": {"os": "Windows 11 Pro (win32, 10.0.26300)", "cwd": "C:\\Users\\<user>\\<遠端工作資料夾>"}, "cached": false}
```

相同參數重跑：`"cached": true`，不會重新交派。

## 免密碼登入與傳檔

```
ssh -i ~/.ssh/id_ed25519_herdr -o IdentitiesOnly=yes -o BatchMode=yes <user@host> 'echo ok'
scp -i ~/.ssh/id_ed25519_herdr -o IdentitiesOnly=yes -o BatchMode=yes -q <本機檔> <user@host>:<相對家目錄的路徑>
```

## 本次已驗證 vs 未驗證

- 已驗證：herdr 轉發（agent list／pane list／pane run／agent start／prompt --wait／wait）、免密碼 SSH、scp 雙向、driver 端對端 `status: ok`。
- 未驗證：遠端 pane 以遠端 `gh auth token` 設定 `GH_TOKEN`（遠端 gh 帳號未登入）、codex 與 agy 在 herdr 下的批准與完成偵測（#88）。

## lead_run 的 dry-run 驗證（不啟動任何 agent、不碰 GitHub）

```
python3 -I -m unittest discover -s tests -p test_lead_run.py -v          # dry-run 計畫、slug、帳號分離、builder／reviewer／tester 任務
python3 -I -m unittest discover -s tests -p test_single_source.py -v     # 流程規則單一來源：無 JS 流程腳本、交接驗證只有一套（#316）
```

預期：測試全過；dry-run 只印出計畫，不呼叫 herdr 與 gh。
