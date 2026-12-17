# 遠端 Windows 電腦建置

herdr 的全域參數 `herdr --machine <label> <子命令>` 會把指令轉發到已存的 SSH machine。檔案不共用，所以 driver 另用 scp 同步 task、schema、結果。

## 需求

- 本機：herdr、ssh、scp；遠端：Windows OpenSSH server 在跑、herdr server 在跑（遠端與本機的 herdr 都要支援 machine API 轉發）。
- 遠端 CLI：claude、codex、agy、git、gh（本次實測為 PowerShell 7.6、Windows 11）。
- 遠端 gh 帳號需在遠端自己登入；token 不從本機傳過去。

## 步驟（使用者做的標 ★）

1. ★ 加入 machine（密碼登入，需使用者輸入密碼，agent 不能代勞）：
   `herdr machine add <user@host> --label <label>`
   確認：`herdr machine list --json`、`herdr --machine <label> agent list`、`herdr --machine <label> pane list`。
2. 本機產生專用金鑰（無 passphrase）：
   `ssh-keygen -t ed25519 -N '' -C 'herdr-workflow@<host>' -f ~/.ssh/id_ed25519_herdr`
3. ★ 判斷遠端帳號是否在 Administrators 群組。**不要**用 `IsInRole(Administrator)`：未提權的 token 會回傳 False 而誤判。改用：
   `net localgroup administrators`（列出的成員就是管理員群組帳號）。
4. ★ 把公鑰加到遠端（`<公鑰>` 是 `~/.ssh/id_ed25519_herdr.pub` 的整行）：

   一般帳號（不在 Administrators）：

   ```powershell
   New-Item -ItemType Directory -Force "$HOME\.ssh" | Out-Null
   Add-Content -Path "$HOME\.ssh\authorized_keys" -Value '<公鑰>' -Encoding ascii
   ```

   管理員群組帳號：sshd 的 `Match Group administrators` 只讀 `administrators_authorized_keys`，必須在**以系統管理員身分執行**的 PowerShell：

   ```powershell
   $f = 'C:\ProgramData\ssh\administrators_authorized_keys'
   Add-Content -Path $f -Value '<公鑰>' -Encoding ascii
   icacls $f /inheritance:r /grant 'Administrators:F' /grant 'SYSTEM:F'
   ```

   只附加、不覆蓋既有金鑰。
5. 驗證免密碼登入：
   `ssh -i ~/.ssh/id_ed25519_herdr -o IdentitiesOnly=yes -o BatchMode=yes <user@host> 'echo ok'`
   遠端預設 shell 是 cmd，所以 `echo ok; hostname` 會原樣印出，不要用分號串命令。若被拒，檢查 `C:\ProgramData\ssh\sshd_config` 的 `Match Group administrators` 與授權檔位置、`icacls` 權限、`Get-WinEvent -LogName OpenSSH/Operational`；公鑰內容可用雜湊與本機比對。
6. ★ 遠端第一次在新資料夾啟動 claude 會跳「信任這個資料夾」；由使用者在遠端 pane 按 `Yes, I trust this folder`。agent 不替使用者按。
7. 閒置約 10 分鐘會斷線：★ 使用者執行 `herdr machine reconnect <label>`（互動式驗證）。

## driver 參數

```
python3 -I .herdr-tracks/app/use/herdr_drive.py --name <agent> --task-file <本機 task.md> --schema-file <本機 schema.json> \
  --use-pane <遠端 pane id> --machine <label> --ssh-target <user@host> --ssh-key ~/.ssh/id_ed25519_herdr \
  --remote-home C:/Users/<user> --remote-box <遠端 cwd 底下的相對路徑> --cwd 'C:\Users\<user>\<工作資料夾>'
```

- `--remote-box`：遠端暫存目錄，**必須在遠端 agent 的 cwd 底下**，例如 cwd 為 `herdr_ctest` 則用 `herdr_ctest/.box`；否則 agent 讀 task 會觸發「讀取工作目錄外」權限提示而 blocked。
- 遠端 pane 初始化用 PowerShell 語法：`$env:GH_TOKEN=(gh auth token --user <帳號>)`，token 在遠端取得。
- 結果 JSON 由 agent 寫在遠端，driver 以 scp 取回本機後用 schema 驗證，最多重新提示 3 次。
- 結束碼：0 ok、3 blocked（印出畫面，處理後以相同參數重跑會接續）、4 failed。
- 遠端 claude 帶 `--edit-guard`／`--shell-guard` 時，啟動前以 ssh 在遠端實際執行 hook 指令做自我檢查（假事件 Write 沒有路徑要回 2、Read 要回 0）；遠端沒有 python3、hook 路徑錯誤、hook 回 0 或 ssh 逾時都不啟動，結束碼 4，訊息帶回傳碼與原因（#437）。hook 指令要寫成遠端可執行的路徑與直譯器；`lead_run` 的遠端角色指令組法見 `hooks.md`「限制」（#612）。

## 資料夾信任（#160）

遠端 Windows 的 claude、codex、agy 同樣會問信任，設定檔位置與本機相同（在遠端使用者家目錄下）。

- 遠端 `~/.claude.json` 含非 cp950 字元，用 Python 讀寫時要明確指定 UTF-8（`python -X utf8`、`encoding="utf-8"`），否則 `UnicodeDecodeError`
- 路徑是 `C:\...` 形式；信任工具把反斜線視同 `/` 比對並不分大小寫，寫入 TOML 時會跳脫反斜線
- `trust.py` 的輸出在 Windows 預設 cp950 的 stdout 會因 `✓`／`✗` 而 `UnicodeEncodeError`：工具啟動時已把 stdout 與 stderr 設成 UTF-8（容錯），不需要另外設定 `PYTHONIOENCODING`（#198）
- claude 的專案 key：真實 `.claude.json` 的 key 絕大多數是斜線形式（`C:/…`），工具寫入 Windows 路徑時統一用斜線形式；比對時斜線、反斜線、大小寫視為同一路徑，既有的反斜線 key 也算已信任（冪等）。codex 的 TOML 與 agy 的 JSON 維持原有跳脫。
- **待真實環境驗證：** claude 是否把斜線 key 視為已信任（不再詢問），需在 Windows 以真實 claude 實測；步驟：以 `--role init --apply` 寫入某資料夾後，在該資料夾啟動 claude，確認不出現信任提示。實測前不要假設。
- 目前預檢只檢查本機；遠端請在遠端的 herdr pane 內執行 `python <clone>\herdr-tracks\shared\trust.py --path <遠端 ws>`（先 dry-run，再 `--apply`）
- 實測：遠端 claude 已有信任記錄的格式；codex 的設定檔存在但沒有任何 `trust_level` 項目，需要寫入

## 金鑰設定可省略（#199）

設定檔 `[machine] ssh_key` 可省略。省略時預檢與 driver 的 ssh／scp 都不帶 `-i`，由 `~/.ssh/config` 的 IdentityFile 決定使用哪把金鑰。設了 `ssh_key` 但檔案不存在時，預檢改為不帶 `-i` 測試登入：登入成功只警告、登入失敗才判 ✗；但 driver 仍會依設定帶 `-i`，所以請更新或移除該設定（driver 對不存在金鑰的處理不在本次範圍）。輸出中的家目錄一律顯示為 `<home>`。

## 遠端刪除被占用時結束碼仍為 0（#197）

實測：資料夾是某個 pane 的工作目錄時，`rmdir /s /q` 內容刪光、資料夾刪不掉，結束碼為 0。`cleanup.py` 刪除後會用 `if exist` 驗證並重試一次；仍存在就記為失敗並說明原因。補法：先關閉占用的 pane 再刪（關閉後即可成功）。

## 暫存位置（#211）

遠端 `--remote-box` 是遠端 agent cwd 底下的相對路徑，應是專用資料夾（例如 `herdr_ctest/.box`），不要放在遠端的 git 工作樹（src 或 worktree）之內；本機的暫存預設放 `<ws>/.box`，見 `worktree.md`。
