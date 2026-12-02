export const meta = {
  name: 'codex-herdr-tracks',
  description: '依 issue 平行開發：每個 sub-issue 一個 herdr 分頁，codex 以 TDD 實作並開單一 PR，Claude 監督／review，agy 調查',
  whenToUse: '一個 parent issue 底下有多個 sub-issue 要平行實作；codex 實作、Claude 監督與 review、agy 查資料、所有進度記錄在 GitHub',
  phases: [
    { title: 'Research', detail: '每個調查 issue：i<n>-claude-research 驅動 i<n>-agy-research' },
    { title: 'Build', detail: '每個實作 issue：i<n>-claude-supervisor 監督 i<n>-codex-builder（TDD、單一 PR）' },
    { title: 'Review', detail: '每個 PR：多個 i<n>-claude-review-<視角> 並行' },
    { title: 'Fix', detail: '有 blocker/major 時回到 codex 修正' },
    { title: 'Report', detail: '彙整 issue：同樣 build → review → fix' },
  ],
}

/*
args 範例（個資與專案專屬值以佔位表示）：
{
  repo: '<org>/<repo>', parent: 31, base: 'main', workspace: 'w1',
  ws: '<工作區根目錄>', repoDir: '<工作區根目錄>/src/<repo>',
  brief: '<工作區根目錄>/report/codex-brief.md',
  ids: { codex: '<builder 帳號>', claude: '<supervisor 帳號>', owner: '<admin 帳號>', author: '<作者> <<noreply 信箱>>' },
  extraRules: '專案特有的核准準則',
  research: [{ issue: 37, task: '...' }],
  tracks: [{ issue: 35, slug: 'example', goal: '...', tdd: '...', lenses: [{ key: 'example', prompt: '...' }] }],
  report: { issue: 38, slug: 'report', goal: '...', lenses: [...] },   // 可省略
}
herdr agent 命名：i<issue>-<角色>-<任務>；每個 issue 一個 herdr 分頁，標籤 i<issue>。
*/

const A = args
const BOX = `${A.ws}/.cache/agents`
const DRIVER = `${A.ws}/tools/herdr_drive.py`

const RULES = `
【共同規則】
- 所有 GitHub 文字用繁體中文。所有進度記錄在對應 issue／PR。
- GitHub 身分：你的 pane 已設好 GH_TOKEN=${A.ids.claude}；codex 的 gh 指令一律帶 GH_TOKEN=$(gh auth token --user ${A.ids.codex})。絕不 gh auth switch/login、不改 git 全域設定。
- issue 的開立與 parent/sub 關係只由 ${A.ids.owner}（主 Claude）處理：agent 不開 issue（禁止 gh issue create）、不合併 PR、不排 merge queue。
- 一個 issue 一個 PR（Closes #<issue>）。${A.prFrom === 'fork' ? `PR 從 ${A.ids.codex} 的 fork 開（push 到 fork remote）` : `分支推到 repo 本身（origin），從同一個 repo 開 PR（fork PR 不會觸發 CI）`}；git push 一律用：
  git -c credential.helper= -c credential.helper='!f() { echo username=x-access-token; echo "password=$(gh auth token --user ${A.ids.codex})"; }; f' push <remote> <branch>
- TDD：每個行為先寫會失敗的測試並 commit（test(<scope>): red — ...），再寫最小實作讓它通過並 commit（feat/fix(<scope>): ...），必要時 refactor commit。PR 描述要列出 red→green 的 commit 對。
- 單一職責 commit：一個 commit 只做一件事（不要把測試、實作、格式化、文件混在一起）；作者 ${A.ids.author}。
- herdr agent 命名：i<issue>-<角色>-<任務>（例 i35-codex-builder）。查資料一律先用 agy（agy -p "<問題，附來源 URL>" --mode plan --print-timeout 900s），agy 沒有 token 才自己查。
- 規格與專案限制：${A.brief}（先讀）。
${A.extraRules || ''}
`

const APPROVE = `
【審核 codex 指令的準則】（codex 以 -a on-request 執行，提權指令會跳出核准畫面）
可核准：只讀寫 ${A.ws} 內的指令；容器內的 pip/cargo/下載；本 track 分支上的本地 commit；${A.ids.codex} token 的 gh（fork、PR 建立/編輯/留言、issue 留言）；push 到 PR 規則指定的 remote（fork 或 origin 上本 track 的分支，非 base 分支）；唯讀 agy 查詢；以及專案規則允許的 docker/just 指令。
必須拒絕：push 到 base 分支（${A.base}）、gh pr merge/merge queue、gh issue create、codex 用 ${A.ids.owner} 或 ${A.ids.claude} 身分、gh auth switch/login、寫入 ${A.ws} 以外、主機 apt/pip/cargo install、sudo、--privileged、force push 到本 track 分支以外、刪除非 codex 產生的檔案、違反 TDD 或單一職責（例如一個 commit 同時加測試和實作）。疑慮就拒絕並說明。
核准只用 herdr agent send-keys <codex> y（絕不用 p）；拒絕用 esc 再 herdr agent prompt <codex> "（Claude 審核）原因 + 改法"。
`

const SUP = {
  type: 'object',
  properties: {
    status: { type: 'string', enum: ['done', 'blocked_real', 'stalled'] },
    summary: { type: 'string' },
    pr: { type: 'string' },
    blockers: { type: 'array', items: { type: 'string' } },
    approvals: { type: 'array', items: { type: 'string' } },
  },
  required: ['status', 'summary', 'pr', 'blockers', 'approvals'],
}
const FIND = {
  type: 'object',
  properties: { findings: { type: 'array', items: { type: 'object', properties: { file: { type: 'string' }, issue: { type: 'string' }, fix: { type: 'string' }, severity: { type: 'string', enum: ['blocker', 'major', 'minor'] } }, required: ['file', 'issue', 'fix', 'severity'] } } },
  required: ['findings'],
}
const RES = { type: 'object', properties: { summary: { type: 'string' }, posted: { type: 'string' } }, required: ['summary', 'posted'] }

// 薄驅動：寫任務/schema 檔 → herdr_drive.py（確定性、可重入、schema 驗證）→ 結果經 schema 回到 workflow
function drive(name, tab, task, schema, phaseName) {
  return agent(`你是薄驅動器，不做任務內容。
1. 用 Write 工具把下方「任務」原文（一字不改）寫到 ${BOX}/${name}.task.md；把 SCHEMA 寫到 ${BOX}/${name}.schema.json。
2. 執行（Bash 前景、timeout 600000；**不要用 run_in_background**，不要在拿到結束碼 0/3/4 前結束）：
   python3 ${DRIVER} --name ${name} --task-file ${BOX}/${name}.task.md --schema-file ${BOX}/${name}.schema.json --tab ${tab} --workspace ${A.workspace} --poll-s 480
   腳本可重入：同一任務不會重複交派，已完成的直接回傳快取。
3. 結束碼 5（running）→ agent 還在工作：立刻用同一個指令重跑第 2 步，重複直到拿到 0、3 或 4（可能要重跑很多次，這是正常的）。
   結束碼 0 → stdout 的 .result 原樣作為你的結構化輸出。
   3（blocked）→ 看 .screen：Claude 的權限/提問畫面若依任務規則答案明確就用 herdr agent send-keys ${name} <鍵> 或 herdr agent prompt ${name} "<回答>" 處理後重跑第 2 步；不明確就在 summary/issue 欄位寫「needs_user：<畫面重點>」，其餘填空值。
   4（failed）→ 可修就 herdr agent prompt ${name} 說明後重跑第 2 步（最多 2 次），否則把錯誤寫進回傳欄位。
不要關閉 pane 或 agent。

SCHEMA：
${JSON.stringify(schema)}

任務：
-----
${task}
-----`, { label: `drive:${name}`, phase: phaseName, model: 'sonnet', effort: 'low', schema })
}

function supervisorTask(t, goal) {
  const n = t.issue
  const codex = `i${n}-codex-builder`
  const wt = `${A.ws}/.worktrees/i${n}-${t.slug}`
  return `${RULES}${APPROVE}
你是 issue #${n} 的監督者（parent #${A.parent}，repo ${A.repo}）。
codex agent 名為 "${codex}"：
- 若 herdr agent get ${codex} 不存在：
  git -C ${A.repoDir} fetch origin；若 ${wt} 不存在就 git -C ${A.repoDir} worktree add ${wt} -b i${n}-${t.slug} origin/${A.base}；
  herdr pane split --current --direction right --cwd ${wt} --no-focus（取 .result.pane.pane_id）；
  herdr agent start ${codex} --kind codex --pane <pane> --timeout 90000 -- -s workspace-write -a on-request --add-dir ${A.ws}
- 存在就沿用（先 herdr agent read 了解現況）。
目標（交給 codex，並監督到完成）：
${goal}
${t.tdd ? 'TDD 項目（每項先 red 再 green）：\n' + t.tdd : ''}
交付：分支 i${n}-${t.slug} 依 PR 規則 push，開一個 PR 到 ${A.base}（Closes #${n}），描述含 red→green commit 對照與結果數字；每個里程碑由 codex 以 ${A.ids.codex} 在 #${n} 留進度。
迴圈：herdr agent wait ${codex} --timeout 3000000 → blocked：依準則 y 或 esc+說明 → idle/done：讀畫面（herdr agent read ${codex} --source recent-unwrapped --lines 60）判斷；未完成就 herdr agent prompt ${codex} 給明確指示。不替它寫程式碼。
結束時以 ${A.ids.claude} 在 PR 留監督摘要（含核准/拒絕清單、TDD 遵守情況），並回報 PR 的 CI 狀態。`
}

function reviewTask(t, lens, build) {
  return `${RULES}
你是 PR ${build.pr}（issue #${t.issue}）的 reviewer，視角「${lens.key}」。不要改任何檔案、不要操作 codex。實作摘要：${build.summary}
審查重點：${lens.prompt}
另外一律檢查：是否真的 TDD（red commit 的測試在 green 前會失敗）、commit 是否單一職責、PR 是否只處理 #${t.issue}。
只回報有證據、影響正確性或可重現性的問題。完成後以 gh pr review --comment 對 PR 送出 review（必要時 gh api 加行內留言），標題註明視角「${lens.key}」。`
}

async function runTrack(t, phases) {
  const n = t.issue
  const tab = `i${n}`
  const build = await drive(`i${n}-claude-supervisor`, tab, supervisorTask(t, t.goal), SUP, phases.build)
  log(`#${n} build: ${build ? build.status + ' ' + build.pr : 'null'}`)
  if (!build || build.status !== 'done') return { issue: n, build }
  const reviews = await parallel(t.lenses.map(l => () =>
    drive(`i${n}-claude-review-${l.key}`, tab, reviewTask(t, l, build), FIND, phases.review)))
  const findings = reviews.filter(Boolean).flatMap(r => r.findings)
  const major = findings.filter(f => f.severity !== 'minor')
  log(`#${n} review: ${major.length} blocker/major, ${findings.length - major.length} minor`)
  let fix = null
  if (major.length) {
    const list = major.map((f, i) => `${i + 1}. [${f.severity}] ${f.file}: ${f.issue} → ${f.fix}`).join('\n')
    fix = await drive(`i${n}-claude-supervisor`, tab, supervisorTask(t,
      `逐條處理 PR ${build.pr} 上的 Claude review 意見（每個修正同樣 TDD、單一職責 commit；不同意就在 PR 回覆理由），重跑受影響的驗證，更新 PR 描述數字，依 PR 規則 push，並以 ${A.ids.codex} 在 PR 逐條回覆：\n${list}`), SUP, phases.fix)
  }
  return { issue: n, build, findings, fix }
}

// 調查：不等待，和實作平行
const research = (A.research || []).map(r => drive(`i${r.issue}-claude-research`, `i${r.issue}`, `${RULES}
你負責調查 issue #${r.issue}（parent #${A.parent}）。資料查找交給 agy：herdr agent "i${r.issue}-agy-research"——若不存在，herdr pane split --current --direction down --cwd ${A.ws} --no-focus 後 herdr agent start i${r.issue}-agy-research --kind agy --pane <pane>；存在就先 herdr agent read 看它做到哪。提問用 herdr agent prompt i${r.issue}-agy-research "<問題>" --wait --timeout 900000；agy 跳核准只准唯讀查詢。
調查內容：${r.task}
附來源 URL，區分「事實」與「推論」。完成後把結論貼到 #${r.issue}（已貼過就補充，不重複）。`, RES, 'Research'))

phase('Build')
const tracks = await parallel((A.tracks || []).map(t => () => runTrack(t, { build: 'Build', review: 'Review', fix: 'Fix' })))

let report = null
if (A.report) {
  phase('Report')
  const res = (await Promise.all(research)).filter(Boolean)
  const ctx = tracks.filter(Boolean).map(t => `#${t.issue}：${t.build ? t.build.pr + '｜' + t.build.summary : '未完成'}`).join('\n')
  const rsum = res.map(r => r.summary).join('\n')
  report = await runTrack({ ...A.report, goal: `${A.report.goal}\n\n各實作 issue 結果：\n${ctx}\n\n調查結果：\n${rsum}` },
    { build: 'Report', review: 'Report', fix: 'Report' })
}

return { tracks, research: (await Promise.all(research)), report }
