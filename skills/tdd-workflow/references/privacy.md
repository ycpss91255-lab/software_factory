# 隱私規則

repo、issue、PR、留言、commit 訊息**不放**：

- 真實姓名與電子郵件（commit 作者用 `<id>+<name>@users.noreply.github.com`）
- 主機名稱、內網 IP（`10.x`、`172.16–31.x`、`192.168.x`）
- 作業系統登入名稱與家目錄路徑（`/home/<name>`、`C:\Users\<name>`）
- token 與任何密鑰

範例與證據一律用佔位：`<user>`、`<host>`、`<workdir>`、`C:/Users/<user>`、`<user>@<host>`。預設值不寫死個人路徑，改由參數、環境變數或設定檔提供（例如 `--cwd` 預設為目前目錄、`--gh-user` 讀 `HERDR_GH_USER`）。

## 自動檢查

`tests/test_privacy.py` 掃描 `<clone>/herdr-tracks/` 底下所有檔案，命中內網 IP、家目錄路徑、非 noreply 信箱、Windows 登入名、主機名就失敗。新增範例時先自己跑：

```
python3 -I -m unittest discover -s tests -p "test_privacy.py"
```

## 貼證據到 issue 之前

實測輸出（路徑、版本號、主機資訊）先換成佔位再貼。已洩漏的留言不得編輯或刪除。發現者立即向 owner 通報，在 issue 記錄處理狀態，避免重貼敏感內容。

## 已知限制

git 歷史、已貼出的舊 commit 不會因為本檔的規則而改變；是否改寫歷史由 owner 決定。
