# 預檢（preflight.py）

唯讀：不修改 SSH 授權、shell 設定、登入狀態，也不啟動或移除任何 herdr machine。

```
python3 -I tools/preflight.py herdr-tracks.toml
```

結束碼 0＝全部通過、1＝有失敗。每個失敗項會印「→ 補法」。補法由使用者決定、執行；skill 不代做授權類動作。

| 失敗項 | 補法 |
|---|---|
| herdr 已安裝 | 安裝 herdr；在 herdr pane 內執行（`HERDR_ENV=1`） |
| herdr server 可連線 | 啟動 herdr（不要在沒有 server 時直接執行裸 `herdr`，會開 TUI） |
| agent CLI：claude／codex／agy | 安裝該 CLI 並確認在 PATH |
| gh 帳號 `<角色>=<帳號>` | 使用者自己 `gh auth login` 登入該帳號（不用 `gh auth switch`） |
| repo 可存取 | 確認 admin 帳號對 repo 有權限；repo 名稱是否正確 |
| forge：gitlab | 尚未實作（#91） |
| herdr machine：`<label>` | 使用者自己執行 `herdr machine add <user@host> --label <label>`（Windows 為密碼登入，須由使用者輸入密碼） |
| SSH 私鑰存在 | `ssh-keygen -t ed25519 -N '' -f ~/.ssh/id_ed25519_herdr`（見 remote-windows.md） |
| SSH 免密碼登入 | 把公鑰加進遠端的 authorized_keys；管理員群組帳號要寫 `administrators_authorized_keys`（見 remote-windows.md） |
| 遠端 herdr 轉發 | 遠端要先啟動 herdr；斷線時由使用者執行 `herdr machine reconnect <label>`（互動式，agent 不代跑） |
| 遠端 CLI：claude／codex／agy／git／gh | 在遠端安裝 |
| 遠端 gh 帳號 <角色>=<帳號> | 在遠端自己 `gh auth login` 登入該帳號；預檢只看 `gh auth token --user` 的結束碼，token 不離開遠端 |


## 行為保證

`tests/test_preflight.py` 驗證：預檢執行的命令不含 add、remove、enable、disable、reconnect、login、switch、start、run、prompt 等會修改狀態的子命令。
