## 任務目標
<一句話說明要達成什麼>

## 內容
<做什麼；大型 issue 改開 parent／sub-issue>

## Test seams
<!-- 寫程式之前先約定要測的公開介面；每個 seam 一行：介面｜抓得到：…｜抓不到：…
     由 admin 或 triage 角色在開 issue 時填寫；builder 認為不合適時在 issue 留言，經 admin 同意後才修改。
     沒有行為變更的 issue（只改文件）請在啟動 workflow 時標示 noBehavior。 -->
- demo.run(x)｜抓得到：輸入輸出對應、空輸入｜抓不到：效能與並行
- demo.cli --json｜抓得到：參數解析與結束碼｜抓不到：與實際檔案系統的互動

## 驗收標準
- [ ] <可驗證的條件>

## 相關
- 上層：#<parent>

<!-- 來源與檢查：
     網頁開 issue 用 .github/ISSUE_TEMPLATE/ 的 YAML forms（由 init_templates.py 建立到目標 repo），渲染成「### 標題」；
     gh issue create --body-file 會繞過 forms，所以用本檔的「## 標題」格式寫 body 檔，
     並先跑 python3 -I <ws>/.herdr-tracks/app/gates/body_lint.py issue <body 檔> [--kind feature|bug|research]。
     兩種標題層級（## 與 ###）檢查都接受。
     research 類（掛 research 標籤，或 --kind research／--labels research）的 Test seams 免填；既有 issue（編號小於 issue_lint_since）豁免檢查。 -->
