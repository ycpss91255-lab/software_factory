# Pilot 8 實跑證據：tdd-workflow 已可實際使用

本文件記錄 Pilot 8 以 tdd-workflow（`.agents/skills/tdd-workflow`）實際跑 issue 的結果，證明 skill 已可端到端使用：
coordinator 派工 → issue lead 帶 builder／寫測試 tester／驗收 tester／reviewer 走紅綠 TDD → 閘門與兩段審查 → lead 自行以 merge commit 合併 → 清理。
每一筆都附可在 forge 查核的 issue、PR、commit SHA 或留言連結；鏈路設計見 #413。

## 執行環境與角色

- 每組一個工作區，各自以 `herdr-tracks/use/coordinator.py dispatch` 派工，lead 以 `herdr-tracks/use/lead_run.py` 驅動整個 issue。
- 帳號分工：admin 開 issue；lead 帳號留 lead 留言並合併；builder 帳號提交綠燈、推送、開 PR；tester／reviewer 帳號提交紅燈、驗收與審查。
- coordinator（main session）只派工與下決定；所有決定以 `lead_run.py --decision` 傳入，並記在 issue 留言。
- 核准由 `approvals.py` 依政策檔自動放行／拒絕／上報，每筆寫入 `approvals-<n>.jsonl`，最終交接留言附統計。

## 各組結果

### A：#395（feature，session message 收件驗證）

- PR：#565，builder 帳號開立；合併 commit `9bd9b74`（2026-12-08T00:32:26Z，merge commit，由 lead 帳號合併），issue 自動關閉。
- 紅燈：寫測試的 tester 提交 14 個 `test(...): red — …（#395）`，例如 `cfa4ff4`、`4eba7b8`、`b6fc2ce`、`d435ea1`、`c7fc901`、`212fd9a`。
- 綠燈：builder 提交 `06207f8`、`bc4eba9`、`8838165`、`51f6d5d`、`fa87915`，以 `Red:` 對應紅燈；`bc4eba9` 一個綠燈對應多個紅燈（#555 允許多行 `Red:`）。
- 驗收 tester r1–r6 結果留言於 PR #565；builder 退回修正 3 次。
- 審查 6 輪，每輪以全新 reviewer／tester agent 啟動，review 綁定 head：`fa87915` → `f649339` → `fdc8d57`。
- 合併前與整合分支衝突：builder 以 merge commit `fdc8d57` 併入整合分支後重開審查，再合併。
- 最終交接：[issuecomment-7500804779](https://github.com/ycpss91255-lab/software_factory/issues/395#issuecomment-7500804779)；清理結果：[issuecomment-7500804163](https://github.com/ycpss91255-lab/software_factory/issues/395#issuecomment-7500804163)。
- 核准紀錄 152 次：批准 139、拒絕 9、上報 4（自動放行 25；拒絕 unverifiable 8、superseded 1；上報 collapsed 4）。

### D：#403（research，三種 CLI 的跨 session 寄件者限制）

- PR：#479（`722d199`，研究報告），builder 帳號提交並開 PR；合併 commit `c0c7801`（2026-12-07T21:43:15Z，merge commit，由 lead 帳號合併），issue 關閉。
- research issue 依 #447 不派寫測試的 tester；驗收 tester r1–r4 結果留言於 PR #479，spec／standards／final review 綁定 head `722d199`。
- 最終交接：[issuecomment-7497059782](https://github.com/ycpss91255-lab/software_factory/issues/403#issuecomment-7497059782)。
- 核准紀錄 65 次：批准 44、拒絕 18、上報 3。

### B：#391（feature，掃描並拒絕未說明的家目錄路徑）

- PR：#533，builder 帳號開立；合併 commit `b7bba08`（2026-12-08T04:42:34Z，merge commit，由 lead 帳號合併），issue 關閉。
- 紅燈：寫測試的 tester 提交 14 個 `test(home-paths): red — …（#391）`，例如 `2bb2671`、`7fb1690`、`169014f`、`1d44141`、`0f94d85`、`8618c6e`、`70dadcd`、`5bd37a4`。
- 綠燈：builder 提交 `29c61bc`、`ca38642`、`fc97d1f`、`c464b87`、`4bc75bd`、`fe24acd`，以 `Red:` 對應紅燈；`ca38642` 依 coordinator 決定把掃描邏輯從紅燈測試檔移到產品模組 `herdr-tracks/gates/home_paths.py`，builder 不改紅燈測試檔。
- 範圍決定：審查陸續提出新的路徑寫法，coordinator 定案以已列紅燈樣本為準，其餘寫法拆到 #578，不作為退回理由。
- 審查：reviewer 以固定入口 `accept.py --replay` 重跑紅綠驗證；最後一輪 review 綁定 head `86c97f5`（builder 以 merge commit 併入整合分支後）。
- 最終交接：[issuecomment-7506196170](https://github.com/ycpss91255-lab/software_factory/issues/391#issuecomment-7506196170)；清理結果：[issuecomment-7506195551](https://github.com/ycpss91255-lab/software_factory/issues/391#issuecomment-7506195551)。
- 核准紀錄 217 次：批准 197、拒絕 17、上報 3（自動放行 71；拒絕 role 3、unverifiable 9；上報 ambiguous 3）。

### C：#396（bug，只有全域同名 skill 時錯誤訊息誤寫為 init 未完成）

- PR：#574，builder 帳號開立；合併 commit `c41e776`（2026-12-08T02:56:51Z，merge commit，由 lead 帳號合併），issue 關閉。
- 紅燈：寫測試的 tester 提交 `238b4d6`、`67900a1`、`278a6e6`、`f2e3395`、`b34ff29`、`c1a7e4d`、`8e8edb6`、`6701435`、`67cf7d7`。
- 綠燈：builder 提交 `e9c7cdc`、`55c98f4`、`9ffb4cf`、`26494e5`，以 `Red:` 對應紅燈。
- 補紅燈證據而不改寫歷史：審查發現 `e9c7cdc` 的錯誤前綴修正沒有對應紅燈，coordinator 決定分兩輪處理：builder 先以 `b375655` 還原該修改，tester 補紅燈 `6701435`、`67cf7d7`，builder 再以 `26494e5` 重新套用並引用 `Red:`。
- 審查 3 輪，每輪以全新 reviewer／tester agent 啟動，review 綁定 head：`e9c7cdc` → `55c98f4` → `26494e5`。
- 最終交接：[issuecomment-7504141891](https://github.com/ycpss91255-lab/software_factory/issues/396#issuecomment-7504141891)；清理結果：[issuecomment-7504141414](https://github.com/ycpss91255-lab/software_factory/issues/396#issuecomment-7504141414)。
- 核准紀錄 76 次：批准 74、拒絕 2（superseded）、上報 0。

## 實跑中發現並修正的缺陷

每項都先開 issue，再以紅綠 commit 修正並附回歸測試，經 merge commit 合併進整合分支；後續不應再發生。

| issue | 缺陷 | 修正 PR | 合併 commit |
|---|---|---|---|
| #404 | 分支保護與 merge queue 檢查寫死 main | #407 | `6cce5c1` |
| #408 | codex 互動模式看不到 GIT_AUTHOR_*，commit_tdd 拒絕提交 | #416 | `7a4e474` |
| #410 | agy 未加 --add-dir，寫入 .box 卡在核准畫面 | #412 | `69a1048` |
| #411 | codex reviewer／tester 寫自己的結果檔被拒 | #421 | `e2dd973` |
| #422 | approvals 沒接到 tester 的 pane | #424 | `7f8729d` |
| #440 | init 提示的互動指令沒帶 --config | #441 | `b74bbd3` |
| #445 | init 每題提問改為一行 | #454 | `aa80238` |
| #446 | 分支沒有自己的 commit 時 --abandon 仍要求推送 | #450 | `8d631b2` |
| #447 | 文件與研究 issue 不派寫測試的 tester | #451 | `7409bb9` |
| #448 | 上報的家目錄路徑改為遮蔽 | #453 | `1a4d09c` |
| #449 | herdr_drive 未預期錯誤輸出 JSON 並保留錯誤碼 | #452 | `6a37403` |
| #457 | 新 pane shell 未就緒時 dispatch 直接失敗 | #460 | `863f7fd` |
| #459 | 跑測試允許 pipefail 前綴與過濾輸出 | #462 | `93a1e9b` |
| #504 | 已收尾的關閉 PR 讓重新派工整組關閉 | #518 | `489d273` |
| #505 | 找不到本機分支時拒絕整組關閉 | #515 | `33c76d7` |
| #509 | init --apply --yes 後仍有缺項時結束碼應為 3 | #537 | `a977e61` |
| #513 | 矮 pane 收合的編輯提示解析不出寫入路徑 | #519 | `f367200` |
| #514 | tests_wrong 上報後續跑未回到寫測試的 tester | #516 | `7b10585` |
| #517 | 上一輪完成回報讓新一輪被判為完成 | #520 | `87ff029` |
| #521 | --ignore-pr 沿用同名分支推送非快轉 | #540 | `1c1a8e4` |
| #522 | worker pane 太矮，核准提示被收合 | #529 | `6ca648e` |
| #523 | 編輯提示路徑換行斷在 / 被拆成兩個路徑 | #541 | `6b8a7da` |
| #525 | merge commit 把紅燈測試檔改名移走時閘門仍放行 | #538 | `71ef9bb` |
| #527 | 收合的指令核准提示改為上報，不送 esc | #528 | `29b35a8` |
| #530 | agent 留言與 review 一律 --body-file | #532 | `bb1ce60` |
| #531 | team 版面缺最小欄寬 | #543 | `c90e256` |
| #534 | 重用 pane 的 fish 殭屍讓 agent start 回 busy | #539 | `79fff6d` |
| #535 | 新任務取代舊任務時 agent 停在核准提示 | #542 | `cb64a9f` |
| #545 | 既有 team 重跑時不套用欄寬重新平衡 | #546 | `23cd241` |
| #547 | 長字詞被硬切的指令提示先加寬 pane 重讀 | #549 | `fb9f01b` |
| #548 | team pane 初始化時換掉 fish／Tide prompt | #551 | `20da2cb` |
| #550 | 送出交派後 state.json 未更新，結果檔被拒 | #552 | `dd15cab` |
| #553 | 多個 Destination: 的編輯提示被黏成一個路徑 | #554 | `beb5037` |
| #555 | commit_chain 讀取綠燈的每一行 Red: | #559 | `c8da906` |
| #556 | 測試不受 agent session 的 HERDR_* 影響 | #560 | `29f033a` |
| #557 | 收合又硬切的提示同時調高與加寬 pane | #562 | `3536fb1` |
| #558 | reviewer 以固定入口 post_review.py 送出 review | #564 | `23cf734` |
| #561 | 測試使用固定 /tmp 檔名互相干擾 | #567 | `df0564b` |
| #563 | builder 以固定入口 open_pr.py 開 PR | #569 | `4178c68` |
| #566 | 派下一步前收掉已完成的寫測試 tester pane | #568 | `2b8b1a7` |
| #570 | 修正輪重跑時不執行未完成或重開的寫測試輪 | #571 | `d507bab` |
| #572 | reviewer／驗收 tester 以 accept.py --replay 重跑紅綠 | #573 | `5fcec25` |
| #575 | compare 失敗或回應過大不得中止 lead | #577 | `ebcb288` |
| #576 | GhError 訊息只留前 300 字，stderr 被擠掉 | #587 | `98f31b2` |
| #579 | 合併前讀可合併狀態，確認排入 merge queue | #580 | `213cba0` |
| #581 | 拒絕 agent 以 GraphQL mutation 合併或排入 merge queue | #586 | `56d77a7` |
| #582 | builder 以固定入口 merge_base.py 完成合併 base | #583 | `4824d52` |
| #584 | uncovered 允許指令清單補上固定入口 | #585 | `8c4b06e` |
| #588 | 新一輪寫測試前收掉上一輪 review 的 pane | #593 | `ca8d989` |
| #589 | 通用唯讀規則擋下 -fquery= 緊貼寫法 | #591 | `54a384e` |
| #590 | lead_io 其餘錯誤訊息截斷點保留頭尾 | #592 | `389f5bd` |
| #594 | --replay 以封閉環境重跑並逐組印出紅綠輸出 | #596 | `3700175` |
| #595 | --replay 的 --worktree 相對路徑 | #597 | `57b123f` |
| #600 | reviewer／tester 只取得 `<box>/replay` 寫入權以執行 --replay | #601 | `9dbbf99` |
| #604 | codex 沙箱暫用資料夾競態讓 tester 無法開始回合 | #605 | `5bb6977` |

尚未關閉的後續（非阻擋，各有 issue 追蹤）：#578 家目錄路徑掃描補涵蓋更多寫法（依 #391 範圍決定拆出）；#603 驗收 tester 只讀與政策允許寫入不一致；#606 寫入角色共用可寫根的同類競態（尚未重現）。

## 查核方式

```bash
gh pr view <PR> -R ycpss91255-lab/software_factory --json state,mergeCommit
gh issue view <issue> -R ycpss91255-lab/software_factory --json state
gh pr view <PR> -R ycpss91255-lab/software_factory --json commits -q '.commits[]|.oid[:7]+" "+.messageHeadline'
```
