#!/bin/sh
# commit-msg hook 範本（#226）：檢查 commit 訊息格式；有錯誤時結束碼 1，commit 會被中止。
# 安裝（由你自己做）：把 <repo> 換成本 repo 的實際路徑，複製為 .git/hooks/commit-msg 並 chmod +x。
# 也可用：git config core.hooksPath 指到放有本檔（檔名 commit-msg）的目錄。
exec python3 -I "<repo>/herdr-tracks/gates/commit_lint.py" "$1"
