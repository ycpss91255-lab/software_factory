export const meta = {
  name: 'codex-herdr-tracks',
  description: '一個 workflow 負責一個 issue：依設定檔的角色與帳號，在 herdr 內由 builder 以 TDD 實作並開單一 PR，supervisor 監督、reviewer 與 tester 並行驗證，進度全部記錄在 GitHub',
  whenToUse: '單一小 issue 要交給 agent 實作或調查；大型 issue 會回傳拆分提示，請先由 owner 拆成 parent／sub-issue 再各自啟動',
  phases: [
    { title: 'Research', detail: '調查 issue：研究 agent 查資料並把結論貼到 issue' },
    { title: 'Build', detail: 'supervisor 監督 builder（TDD、單一 PR）' },
    { title: 'Review', detail: 'reviewer（每個視角一個）與 tester（若設定了 tester 帳號）並行' },
    { title: 'Fix', detail: '有 blocker/major 時回到 builder 修正' },
  ],
}

/*
args（一個 workflow 只負責 args.issue 這一個 issue；個資與專案專屬值以佔位表示）：
{
  repo: '<org>/<repo>', base: 'main', workspace: 'w1',
  cwd: '<工作目錄>',                     // agent 的工作目錄
  ws: '<name>_ws',                       // 可省略，預設同 cwd；佈局 <ws>/src（只放 main）與 <ws>/worktree/<issue>/<slug>（#26、#105、#238）
  wtDir: 'worktree',                     // 可省略；固定為 worktree（其他值報錯，#238）
  wtAdd: '<tools>/worktree-add.sh',      // 可省略；#35 的建立腳本，沒給就用等價的 git 指令
  wtPrune: '<tools>/worktree-prune.sh',  // 可省略；#36 的清理腳本，merge 後由 admin 執行
  repoDir: '<name>_ws/src',              // 可省略，預設 <ws>/src
  box: '<name>_ws/.box',                  // 任務檔與結果檔；預設 <ws>/.box，不得放在 src 或 worktree 內（#211）
  driver: '<herdr-tracks>/use/herdr_drive.py',
  brief: '<規格檔路徑>',                  // 可省略
  extraRules: '專案特有的核准準則',        // 可省略
  dryRun: true,                          // 只組出計畫，不啟動任何 agent、不碰 GitHub
  machine: { label, sshTarget, sshKey, remoteHome, remoteBox },   // 可省略；有值就在遠端電腦執行
  resolved: <python3 use/roles.py <設定檔> 的輸出 JSON>,         // 必填：角色→agent、角色→帳號、啟動參數
  issue: {
    number: 35, slug: 'example', kind: 'implement' | 'research',
    branchType: 'feat',   // 可省略；feat|fix|docs|chore|test|refactor，分支名為 <type>/<number>-<slug>
    goal: '...', tdd: '...', lenses: [{ key: 'logic', prompt: '...' }],   // implement
    task: '...',                                                          // research
    subIssues: [36, 37],   // 有值代表這是大型 issue：workflow 不執行，只回傳拆分提示
  },
}
agent 命名：i<issue>-<agent>-<任務>（例 i35-codex-builder）；每個 issue 一個 herdr 分頁，標籤 i<issue>。
*/

const A = args
if (!A || !A.issue) throw new Error('缺少 issue：一個 workflow 只負責一個 issue（args.issue）')
if (!A.resolved) throw new Error('缺少 resolved：請先執行 python3 use/roles.py <設定檔> 取得角色、帳號與啟動參數，放進 args.resolved')
const R = A.resolved
if ((R.separation_violations || []).length) {
  const v = R.separation_violations.map(x => `${x[0]}≠${x[1]}（共用 ${x[2]}）`).join('、')
  throw new Error(`相對角色共用同一個帳號：${v}。請在設定檔改成不同帳號`)
}
if ((R.vendor_violations || []).length) {
  const v = R.vendor_violations.map(x => `${x[0]}≠${x[1]}（都是 ${x[2]}）`).join('、')
  throw new Error(`review 與 coding 同廠牌（#308）：${v}。請在設定檔 [roles] 改成不同廠牌的 agent`)
}
const ROLES = R.roles
const ACCT = R.accounts || {}
const I = A.issue
const n = I.number
if (!/^[a-z0-9]+(-[a-z0-9]+)*$/.test(I.slug || '')) throw new Error(`slug 只能是小寫英數與 -（例 onnx-export）：'${I.slug}'`)
const BRANCH_TYPES = ['feat', 'fix', 'docs', 'chore', 'test', 'refactor']
const branchType = I.branchType || 'feat'
if (!BRANCH_TYPES.includes(branchType)) throw new Error(`branchType 必須是 ${BRANCH_TYPES.join('／')} 之一：'${branchType}'`)
const base = A.base || 'main'
const workspace = A.workspace || 'w1'
const cwd = A.cwd
if (!cwd) throw new Error('缺少 cwd（agent 的工作目錄）')
const ws = A.ws || cwd
const wtDir = A.wtDir || 'worktree'
if (wtDir !== 'worktree') {
  throw new Error(`wtDir 固定為 worktree（路徑必須是 <ws>/worktree/<issue>/<slug>，#238）：${wtDir}`)
}
const repoDir = A.repoDir || `${ws}/src`
const box = A.box || `${ws}/.box`
const driver = A.driver
const toolsDir = driver ? driver.replace(/[^/]+$/, '') : ''
if (!driver) throw new Error('缺少 driver（herdr_drive.py 的路徑）')
const tab = `i${n}`
const builderKind = ROLES.coding
const builderName = `i${n}-${builderKind}-builder`
const builderAcct = ACCT.builder
const supAcct = ACCT.supervisor

// ---- 佈局（#26、#105）：一個 issue 一條 feature branch、一個 worktree；src 只放 main ----
const branch = `${branchType}/${n}-${I.slug}`
// 新結構（#238）：<ws>/worktree/<issue>/<slug>/，第二層必有；slug 就是分支描述的部分（分支 fix/1073-review → worktree/1073/review）
const issueDir = String(n)
const slug = I.slug
const wtPath = `${ws}/${wtDir}/${issueDir}/${slug}`
const addCmd = A.wtAdd
  ? `${A.wtAdd} ${ws} ${branch}`
  : `mkdir -p ${ws}/${wtDir}/${issueDir} && git -C ${repoDir} fetch origin ${base} && git -C ${repoDir} worktree add ${wtPath} -b ${branch} origin/${base}`
const pruneCmd = A.wtPrune
  ? `${A.wtPrune} ${ws} --issue ${n}`
  : `git -C ${repoDir} worktree remove ${wtPath} && git -C ${repoDir} branch -d ${branch}`

// 各角色的 model／effort（#117）：未指定就不傳旗標，由各 agent 的預設值決定；薄驅動預設 sonnet／low
const AS = R.agent_settings || {}
const settingsOf = role => AS[role] || {}
const DRIVER = { model: settingsOf('driver').model || 'sonnet', effort: settingsOf('driver').effort || 'low' }
// 產出語言（#127）：由設定檔 [language] 決定，resolved.language 是這次實際使用的語言代碼
const LANG_NAMES = { 'zh-TW': '繁體中文', 'zh-CN': '簡體中文', en: 'English', ja: '日本語' }
const LANG = R.language || 'zh-TW'
const LANG_TEXT = LANG_NAMES[LANG] || LANG
const startArgsFor = (kind, name) => (R.start_args[kind] || []).map(x => x.replace('{name}', name))
// 各 agent 在 herdr 下 blocked 時的「單次」批准做法（references/agents.md 實測）
const APPROVE_KEY = {
  codex: '核准只用 herdr agent send-keys <agent> y（絕不用 p，p 是永久批准）；拒絕用 esc 再 herdr agent prompt 說明原因與改法。',
  claude: '核准只選「單次允許」的選項（讀工作目錄外的提示按 4），絕不選「不再詢問」；信任資料夾的提示不要代按，回報給使用者；拒絕用 esc 再 herdr agent prompt 說明。',
  agy: '本機實測沒遇到 blocked；若出現批准畫面，先讀清楚畫面，只准唯讀動作，不確定就拒絕並回報。',
}

const RULES = `
【共同規則】
- ${LANG === 'en' ? 'All GitHub text in English' : `所有 GitHub 文字用${LANG_TEXT}`}，進度記錄在對應 issue／PR。
- 帳號：每個 gh 指令都以 GH_TOKEN=$(gh auth token --user <帳號>) 在行程內指定；絕不 gh auth switch/login、不把 token 寫進檔案或貼到任何地方、不改 git 全域設定。
  supervisor=${supAcct}、builder=${builderAcct || '（未設定）'}、reviewer=${ACCT.reviewer || supAcct}${ACCT.tester ? '、tester=' + ACCT.tester : ''}。立場相對的角色絕不共用帳號。
- issue 的開立與 parent/sub 關係只由 admin（${ACCT.admin || '主控帳號'}）處理：agent 不開 issue、不連結 sub-issue、不合併 PR、不排 merge queue。
- 合併規則：只允許 merge commit（由 admin 以 gh pr merge --merge 合併；不 squash、不 rebase）；不直接 push 到 ${base}，所有變更先有 issue、再以 feature branch 開 PR。
- 一個 issue 一個 PR（Closes #<issue>）；git push 一律用：
  git -c credential.helper= -c credential.helper='!f() { echo username=x-access-token; echo "password=$(gh auth token --user ${builderAcct})"; }; f' push origin <branch>
- TDD：每個行為先寫會失敗的測試並 commit（test(<scope>): red — ...）、先實際看到失敗，再寫最小實作讓它通過並 commit（feat/fix(<scope>): ...）。證據寫在 commit 訊息，PR 描述只放 commit 對照表。
- REFACTOR：整理程式碼（不改行為）時另成一個 commit，主旨含「（REFACTOR）」，例如 refactor(<scope>): （REFACTOR）...；該 commit 不得改變行為，也不得新增或修改測試的斷言（不動任何測試檔），整理前後測試都要是綠的。大型整理另開 issue，不混在原本的 PR（一個 PR 一個事件）。不設獨立的 refactor 角色，是否需要整理由 reviewer 的 Standards 面向提出。
- 單一職責 commit：一個 commit 只做一件事；訊息中文、結尾引用 issue；不署名；作者信箱用 noreply 信箱。
- 隱私：issue、PR、留言、commit、檔案中不放個資（真實姓名與信箱、主機名、內網 IP、登入名稱與家目錄路徑、token）；範例與證據一律用 <user>、<host>、<workdir> 這類佔位。
- 交接留言：階段結束時在該 issue 或 PR 留一則交接留言（做了什麼、決定與理由、證據連結、未涵蓋、下一步；完整敘述、聚焦重點、不寫客套與重貼），結尾附機器可讀 JSON 區塊（phase、role、issue、pr、head_sha、status、decisions、blockers、next、task_hash）；只寫角色與編號，不寫 agent 名稱與版本，task_hash 已貼過就不重貼。格式見 references/handoff.md。
- 決策記錄：任何影響結果的決定（批准、拒絕、退回、跳過、範圍或 seam 變更）都要留決策留言（標題「<角色> 決定（日期）」，寫決定、理由、依據，並帶 [decision:<id>] 標記），並列入交接留言的 decisions 欄；只在 pane 或對話裡做的決定視為沒發生。權限：admin 全部；supervisor 只能單次批准、拒絕、退回；builder、tester、reviewer 只能提出，不能自行放行。格式見 references/decisions.md。
- herdr agent 命名：i<issue>-<agent>-<任務>。查資料一律先用 agy（agy -p "<問題，附來源 URL>" --mode plan），agy 沒有 token 才自己查。
${A.brief ? `- 規格與專案限制：${A.brief}（先讀）。` : ''}
${A.extraRules || ''}
`

const APPROVE = `
【審核 ${builderKind} 指令的準則】（以 on-request 類模式執行，提權指令會跳出核准畫面）
可核准：只讀寫 ${cwd} 內的指令；容器內的套件安裝與下載；本 track 分支上的本地 commit；builder 帳號的 gh（PR 建立/編輯/留言、issue 留言）；push origin 到本 track 的 feature branch（不是 ${base}）；唯讀 agy 查詢；以及專案規則允許的 docker/just 指令。
必須拒絕：push 到 ${base}、gh pr merge/merge queue、gh issue create、builder 用 supervisor 或 admin 身分、gh auth switch/login、寫入 ${cwd} 以外、主機層級的 apt/pip/cargo install、sudo、--privileged、force push 到本 track 分支以外、刪除非 builder 產生的檔案、違反 TDD 或單一職責（例如一個 commit 同時加測試和實作）。疑慮就拒絕並說明。
${APPROVE_KEY[builderKind] || ''}
`

const SUP = {
  type: 'object',
  properties: {
    status: { type: 'string', enum: ['done', 'blocked_real', 'stalled'] },
    summary: { type: 'string' },
    pr: { type: 'string' },
    blockers: { type: 'array', items: { type: 'string' } },
    approvals: { type: 'array', items: { type: 'string' } },
    // 本機測試與紅綠證據（#118）：證據不齊 workflow 判定未完成
    evidence: {
      type: 'object',
      properties: {
        local_tests: { type: 'boolean' },
        behavior_change: { type: 'boolean' },
        red: { type: 'boolean' },
        green: { type: 'boolean' },
        red_reason: { type: 'string' },
        pairs: { type: 'integer' },
      },
      required: ['local_tests', 'behavior_change', 'red', 'green', 'red_reason', 'pairs'],
    },
  },
  required: ['status', 'summary', 'pr', 'blockers', 'approvals', 'evidence'],
}
const FIND = {
  type: 'object',
  properties: {
    axis: { type: 'string', enum: ['spec', 'standards', 'tester'] },
    findings: { type: 'array', items: { type: 'object', properties: { file: { type: 'string' }, issue: { type: 'string' }, fix: { type: 'string' }, severity: { type: 'string', enum: ['blocker', 'major', 'minor'] } }, required: ['file', 'issue', 'fix', 'severity'] } },
    // 逐項回答是／否並寫一句理由（#119）；未通過的項目由 workflow 轉成 major 意見
    checks: { type: 'array', items: { type: 'object', properties: { id: { type: 'string' }, pass: { type: 'boolean' }, reason: { type: 'string' } }, required: ['id', 'pass', 'reason'] } },
  },
  required: ['axis', 'findings', 'checks'],
}
const REQUIRED_CHECKS = {
  spec: ['requirements_met', 'evidence_verified', 'single_event'],
  standards: ['seam_only', 'no_internal_mock', 'independent_expected', 'red_reason_match', 'slice_pairs'],
  tester: [],
}
const RES = { type: 'object', properties: { summary: { type: 'string' }, posted: { type: 'string' } }, required: ['summary', 'posted'] }

function driveCommand(name, kind, ghUser, role) {
  let c = `python3 ${driver} --name ${name} --task-file ${box}/${name}.task.md --schema-file ${box}/${name}.schema.json`
    + ` --tab ${tab} --workspace ${workspace} --kind ${kind} --gh-user ${ghUser} --cwd ${cwd} --box ${box} --poll-s 480`
  const st = settingsOf(role)
  if (st.model) c += ` --model ${st.model}`
  if (st.effort) c += ` --effort ${st.effort}`
  const m = A.machine
  if (m) {
    c += ` --machine ${m.label} --ssh-target ${m.sshTarget} --remote-home ${m.remoteHome}`
    if (m.sshKey) c += ` --ssh-key ${m.sshKey}`
    if (m.remoteBox) c += ` --remote-box ${m.remoteBox}`
  }
  return c
}

const EVIDENCE = `
【TDD 證據記錄在 commit 訊息，PR 描述只放對照表】
- 證據一律寫在 commit 訊息本文（範本 skills/tdd-workflow/templates/commit-red.txt、commit-green.txt、commit-refactor.txt；格式檢查 gates/commit_lint.py）。
- 紅 commit：主旨 test(<範圍>): red — <行為>（#n）；本文必填：指令、失敗輸出摘要（已遮蔽）、為何因預期的原因失敗、對應 seam。
- 綠 commit：主旨 feat|fix(<範圍>): <行為>（#n）；本文必填：同一指令的通過輸出，以及 Red: <紅 commit SHA>。
- 整理（可選）：主旨 refactor(<範圍>): （REFACTOR）<整理>（#n）；本文必填：整理前後測試皆綠的指令與結果、確認未改行為與未動測試檔，以及 Green: <綠 commit SHA>。
- 紅燈若是靠修改程式或 fixture 才製造出來的，在紅 commit 本文附 diff 證明該修改確實生效。輸出先遮蔽 secret 與個資（<REDACTED>、<user>、<host>）。
- 一個行為對應一組紅綠 commit：先寫一個會失敗的測試、看它失敗、再寫最小實作；不先寫完所有測試再寫實作。
- PR 描述在建立時一次寫好：Closes #n，加上 ## 事件（單一事件說明）、## Commit 對照表（每個行為的紅／綠／整理 SHA 與連結）、## Test seams、## 未涵蓋、## 檢查結果（一行：隱私掃描與全部測試的結論）。不重貼測試輸出；描述建立後不得編輯（不用 gh pr edit）。
- 之後的補充、退回修正新增的 commit 對照，一律用留言；修正以新增 commit 完成，各自先紅後綠。
- 格式檢查（建立前）：commit 訊息可用 python3 -I herdr-tracks/gates/commit_lint.py --repo . --range <base>..HEAD 檢查；PR 描述先寫成檔，跑 python3 -I herdr-tracks/gates/body_lint.py pr <描述檔>，通過後才 gh pr create --body-file；沒通過就依輸出的範例修正（描述建立後不得編輯，所以建立前一次寫對）。
- 宣告完成前，必須在本機實際跑過全部相關測試；沒在本機跑過的測試不算數。只改文件或註解、沒有行為變更時不需要紅綠，但仍要在本機跑相關檢查並回報。
- 監督者驗收：builder 回報完成時，逐項核對上述證據與 evidence 欄位（local_tests、behavior_change、red、green、red_reason、pairs）；證據不齊就退回 builder 補齊，不要回報 done。
`

function evidenceGaps(ev) {
  if (!ev) return ['缺 evidence 欄位（本機測試與紅綠證據）']
  const g = []
  if (!ev.local_tests) g.push('缺本機測試記錄')
  if (ev.behavior_change) {
    if (!ev.red) g.push('缺紅燈記錄')
    if (!ev.green) g.push('缺綠燈記錄')
    if (!String(ev.red_reason || '').trim()) g.push('缺紅燈原因')
    if (!(ev.pairs >= 1)) g.push('缺紅綠 commit 對')
  }
  return g
}

function seamBlock() {
  const l = seamList()
  if (!l) return ''
  return `Test seams（issue 約定的 seam，測試只能經由這些介面）：
${l}
builder 只測約定的 seam；若認為 seam 不合適，不自行更改，在 issue 留言請 admin 同意後再改，等回覆才繼續。`
}

function supervisorTask(goal) {
  const wt = wtPath
  const sa = startArgsFor(builderKind, builderName).concat(builderKind === 'codex' ? ['--add-dir', ws] : []).concat(settingsOf('coding').args || [])
  return `${RULES}${APPROVE}
你是 issue #${I.number} 的監督者（repo ${A.repo}）。
builder agent 名為 "${builderName}"：
- 若 herdr agent get ${builderName} 不存在：
  若 ${wt} 不存在就建立（一個 issue 一個 worktree，src 只放 ${base}、不在 src 修改或 commit）：${addCmd}；
  herdr pane split --current --direction right --cwd ${wt} --no-focus（取 .result.pane.pane_id）；
  herdr agent start ${builderName} --kind ${builderKind} --pane <pane> --timeout 90000 -- ${sa.join(' ')}
- 存在就沿用（先 herdr agent read 了解現況）。
目標（交給 builder，並監督到完成）：
${goal}
${seamBlock()}
${I.tdd ? 'TDD 項目（每項先 red 再 green）：\n' + I.tdd : ''}
交付：分支 ${branch} push origin 到本 track 的 feature branch，開一個 PR 到 ${base}（Closes #${I.number}），描述含 commit 對照表與結果一行（不重貼測試輸出）；每個里程碑由 builder 以 ${builderAcct} 在 #${I.number} 留進度。
迴圈：herdr agent wait ${builderName} --timeout 3000000 → blocked：依準則批准或拒絕 → idle/done：讀畫面（herdr agent read ${builderName} --source recent-unwrapped --lines 60）判斷；未完成就 herdr agent prompt ${builderName} 給明確指示。不替它寫程式碼。
${EVIDENCE}
結束時以 ${supAcct} 在 PR 留監督摘要（含核准/拒絕清單、TDD 遵守情況），並回報 PR 的 CI 狀態。`
}

const FRESH = `你用全新的 context 審查，不要參考其他 reviewer 的結論；結果只回報本面向，不與另一個面向合併或排序。`

function reviewTask(lens, build) {
  return `${RULES}
你是 PR ${build.pr}（issue #${I.number}）的 reviewer，面向「Spec」，視角「${lens.key}」，帳號 ${ACCT.reviewer || supAcct}（不是 builder 的帳號）。不要改任何檔案、不要操作 builder。實作摘要：${build.summary}
${FRESH}
Spec 面向：實作是否符合 issue 的需求與驗收標準。審查重點：${lens.prompt}
一律檢查並在 checks 逐項回答（pass 是／否，reason 一句話）：
- requirements_met：是否滿足 issue #${I.number} 的需求與每一項驗收標準；
- evidence_verified：紅綠證據是否真實——自己重跑紅 commit 的測試確認它在實作前確實失敗、綠 commit 之後通過，而不是只看 commit 訊息與描述的自述（SHA 取自 commit 訊息的 Red:）；
- single_event：PR 是否只處理 #${I.number}，沒有夾帶無關修改或個資。
只回報有證據、影響正確性或可重現性的問題。axis 填 spec。完成後以 gh pr review --comment 對 PR 送出 review，標題註明面向「Spec」與視角「${lens.key}」。`
}

function standardsTask(build) {
  return `${RULES}
你是 PR ${build.pr}（issue #${I.number}）的 reviewer，面向「Standards」，帳號 ${ACCT.reviewer || supAcct}（不是 builder 的帳號）。不要改任何檔案、不要操作 builder。實作摘要：${build.summary}
${FRESH}
Standards 面向：是否符合 repo 的規範與慣例，以及測試與程式碼品質。以 code smell 清單（例如重複、過長函式、過大類別、發散的修改、依戀情結）當判斷題，repo 規範優先；refactor 需求只提出，不自己改。若 PR 含「（REFACTOR）」commit，用 python3 ${A.refactorCheck || 'refactor_check.py'} <base>..<head> 驗證它們沒有修改測試檔，並確認整理後測試仍全綠。
${seamBlock() ? seamBlock().split('\n').slice(0, -1).join('\n') + '\n檢查測試只用了約定的 seam，沒有繞過它們測內部細節。\n' : ''}一律檢查並在 checks 逐項回答（pass 是／否，reason 一句話，未通過要在 findings 附證據）：
- seam_only：測試只透過 issue 約定的公開介面，不測 private 方法、不斷言呼叫次數或順序；
- no_internal_mock：不 mock 自己的模組或內部協作者，只在系統邊界（外部 API、時間與隨機、檔案系統）mock；
- independent_expected：期望值來自獨立來源（字面值、手算範例、規格），不是用與實作相同的算法算出；
- red_reason_match：紅燈的失敗原因與預期行為吻合，不是別的原因的紅；
- slice_pairs：以 commit 歷史確認一個行為對應一組紅綠 commit，沒有先寫完所有測試再寫實作。
另外檢查 commit 是否單一職責、是否含個資。axis 填 standards。完成後以 gh pr review --comment 對 PR 送出 review，標題註明面向「Standards」。`
}

function testerTask(build) {
  return `${RULES}
你是 PR ${build.pr}（issue #${I.number}）的 tester，帳號 ${ACCT.tester}（與 builder 立場相對，不是 builder 的帳號）。獨立驗證，不信任 builder 的自述：
1. 在拋棄式 worktree（在 ${ws}/${wtDir}/${issueDir}/ 底下另開一個乾淨的 worktree，第二層 slug 用 verify 之類的名稱，不要用 builder 的）檢出紅 commit 的 SHA，確認它的測試確實失敗；再檢出綠 commit 的 SHA，確認同一指令通過；SHA 取自 commit 訊息的 Red: 與對照表。結果、指令與輸出（個資用佔位）以留言記錄在 PR，不編輯任何既有留言或描述。同時自己跑測試與驗收項目。
2. 另外試至少三個 builder 沒涵蓋的邊界或反例。
3. 只讀不改：不修改 PR 分支、不操作 builder。
實作摘要：${build.summary}
完成後以 gh pr review --comment 送出 tester 結果（附指令與輸出，輸出中的個資用佔位），並回報發現。axis 填 tester，checks 填空陣列。`
}

function researchTask() {
  const inner = `i${n}-${ROLES.research}-research`
  return `${RULES}
你負責調查 issue #${n}。資料查找交給 ${ROLES.research}：herdr agent "${inner}"——若不存在，herdr pane split --current --direction down --cwd ${cwd} --no-focus 後 herdr agent start ${inner} --kind ${ROLES.research} --pane <pane>；存在就先 herdr agent read 看它做到哪。提問用 herdr agent prompt ${inner} "<問題>" --wait --timeout 900000；只准唯讀查詢。
調查內容：${I.task}
附來源 URL，區分「事實」與「推論」。完成後以 ${ACCT.researcher || supAcct} 把結論貼到 #${n}（已貼過就補充，不重複）。`
}

// ---- 計畫：純資料，dry-run 與實跑共用 ----
function mkStep(name, kind, ghUser, phase, schemaName, task, role, axis) {
  return { name, kind, ghUser, tab, phase, schemaName, task, command: driveCommand(name, kind, ghUser, role), ...(axis ? { axis } : {}) }
}
const SCHEMAS = { SUP, FIND, RES }

// issue 須先約定 Test seams（#121）；研究、無行為變更（noBehavior）與大型 issue 不適用
function seamGate() {
  if (I.kind === 'research' || I.noBehavior) return null
  const sm = I.seams || []
  if (!sm.length) return `#${n} 沒有約定 Test seams：不能進入 builder 階段。請 admin 或 triage 角色在 issue 的「## Test seams」欄位補上（介面｜抓得到｜抓不到），再重新啟動。`
  const bad = sm.find(x => !x.interface || !x.catches || !x.misses)
  if (bad) return `#${n} 的 Test seams 不完整（${bad.interface || '?'} 缺介面、抓得到或抓不到）：不能進入 builder 階段，請 admin 或 triage 角色補齊。`
  return null
}
const seamList = () => (I.seams || []).map(x => `- ${x.interface}｜抓得到：${x.catches}｜抓不到：${x.misses}`).join('\n')

function buildPlan() {
  if ((I.subIssues || []).length) return { kind: 'split', steps: [], conditional: [] }
  if (I.kind === 'research') {
    return { kind: 'research', steps: [mkStep(`i${n}-${ROLES.triage}-research`, ROLES.triage, ACCT.researcher || supAcct, 'Research', 'RES', researchTask(), 'triage')], conditional: [], driver: DRIVER }
  }
  const blocked = seamGate()
  const supName = `i${n}-${ROLES.supervise}-supervisor`
  const steps = [mkStep(supName, ROLES.supervise, supAcct, 'Build', 'SUP', supervisorTask(I.goal), 'supervise')]
  const stub = { number: n, pr: '<PR>', summary: '<實作摘要>' }
  for (const l of I.lenses || []) {
    steps.push(mkStep(`i${n}-${ROLES.review}-review-${l.key}`, ROLES.review, ACCT.reviewer || supAcct, 'Review', 'FIND', reviewTask(l, stub), 'review', 'spec'))
  }
  steps.push(mkStep(`i${n}-${ROLES.review}-review-standards`, ROLES.review, ACCT.reviewer || supAcct, 'Review', 'FIND', standardsTask(stub), 'review', 'standards'))
  if (ACCT.tester) steps.push(mkStep(`i${n}-${ROLES.review}-tester`, ROLES.review, ACCT.tester, 'Review', 'FIND', testerTask(stub), 'tester', 'tester'))
  return {
    kind: 'implement', steps, driver: DRIVER, ...(blocked ? { blocked } : {}),
    conditional: [{ name: supName, phase: 'Fix', when: '有 blocker/major 的 review 或 tester 意見時，由同一個 supervisor 驅動 builder 逐條修正（同樣 TDD）' }],
    worktree: { ws, dir: wtDir, branch, issueDir, slug, path: wtPath, src: repoDir, add: addCmd },
    audit: {
      fetch: `GH_TOKEN=$(gh auth token --user ${ACCT.admin || '<admin>'}) gh api repos/${A.repo}/issues/${n}/comments --paginate --jq '[.[].body]' > ${box}/i${n}.comments.json`,
      command: `python3 -I ${toolsDir}decisions.py audit --comments-file ${box}/i${n}.comments.json`,
      when: '收尾前由 admin 執行：交接留言裡的每個決定都要有決策留言與權限，缺就標未完成（#124）',
    },
    cleanup: {
      run: `python3 -I ${toolsDir}cleanup.py --issue ${n} --pr <PR> --repo ${A.repo} --gh-user ${ACCT.admin || '<admin>'} --ws ${ws} --branch ${branch} --prune ${A.wtPrune || '<tools>/worktree-prune.sh'} --box ${box}${A.machine ? ` --machine ${A.machine}` : ''}`,
      execute: '同上指令加 --execute；預設只 dry-run，PR 必須已合併才會清；清完把 --comment-out 的留言貼到該 issue（內容為 phase=cleanup 的交接留言）',
      command: pruneCmd, when: '清理範圍與步驟見 references/cleanup.md。PR 以 merge commit 合併後由 admin 執行；只清已併入 ' + base + ' 的 worktree 與本機分支，有未提交變更或未推送提交的不會刪（#36）；#37／#38 的 hook 實作後會自動觸發' },
  }
}

// 薄驅動：寫任務/schema 檔 → herdr_drive.py（確定性、可重入、schema 驗證）→ 結果經 schema 回到 workflow
function drive(step, task, schema) {
  return agent(`你是薄驅動器，不做任務內容。
1. 用 Write 工具把下方「任務」原文（一字不改）寫到 ${box}/${step.name}.task.md；把 SCHEMA 寫到 ${box}/${step.name}.schema.json。
2. 執行（Bash 前景、timeout 600000；**不要用 run_in_background**，不要在拿到結束碼 0/3/4 前結束）：
   ${step.command}
   腳本可重入：同一任務不會重複交派，已完成的直接回傳快取。
3. 結束碼 5（running）→ agent 還在工作：立刻用同一個指令重跑第 2 步，重複直到拿到 0、3 或 4（可能要重跑很多次，這是正常的）。
   結束碼 0 → stdout 的 .result 原樣作為你的結構化輸出。
   3（blocked）→ 看 .screen：權限/提問畫面若依任務規則答案明確就用 herdr agent send-keys ${step.name} <鍵> 或 herdr agent prompt ${step.name} "<回答>" 處理後重跑第 2 步；不明確就在 summary/issue 欄位寫「needs_user：<畫面重點>」，其餘填空值。
   4（failed）→ 可修就 herdr agent prompt ${step.name} 說明後重跑第 2 步（最多 2 次），否則把錯誤寫進回傳欄位。
不要關閉 pane 或 agent。

SCHEMA：
${JSON.stringify(schema)}

任務：
-----
${task}
-----`, { label: `drive:${step.name}`, phase: step.phase, model: DRIVER.model, effort: DRIVER.effort, schema })
}

const plan = buildPlan()

if (plan.kind === 'split') {
  return {
    mode: 'split', issue: n, subIssues: I.subIssues, plan,
    note: `#${n} 是大型 issue：workflow 不直接執行。請 admin 帳號確認 parent／sub-issue 連結後，對每個 sub-issue（${I.subIssues.map(x => '#' + x).join('、')}）各啟動一個 workflow、各開一個 PR。`,
  }
}

if (A.dryRun) {
  return { mode: 'single', issue: n, dryRun: true, plan }
}

// ---- 實跑 ----
if (plan.kind === 'research') {
  const s = plan.steps[0]
  phase('Research')
  return { mode: 'single', issue: n, research: await drive(s, s.task, RES) }
}

if (plan.blocked) return { mode: 'single', issue: n, blocked: plan.blocked }

phase('Build')
const sup = plan.steps[0]
const build = await drive(sup, sup.task, SUP)
log(`#${n} build: ${build ? build.status + ' ' + build.pr : 'null'}`)
if (!build || build.status !== 'done') return { mode: 'single', issue: n, build }
const gaps = evidenceGaps(build.evidence)
if (gaps.length) return { mode: 'single', issue: n, build, incomplete: `證據不齊：${gaps.join('；')}` }

phase('Review')
const reviewers = (I.lenses || []).map(l => () => {
  const s = plan.steps.find(x => x.name === `i${n}-${ROLES.review}-review-${l.key}`)
  return drive(s, reviewTask(l, build), FIND)
})
const standards = plan.steps.find(x => x.name === `i${n}-${ROLES.review}-review-standards`)
const tester = plan.steps.find(x => x.name === `i${n}-${ROLES.review}-tester`)
const jobs = reviewers.concat([() => drive(standards, standardsTask(build), FIND)])
if (tester) jobs.push(() => drive(tester, testerTask(build), FIND))
const results = (await parallel(jobs)).filter(Boolean)

// 兩個面向分開回報、不合併排序（#119）；未通過的檢查項轉成 major 意見，缺必填檢查項視為 review 不完整
const reviews = { spec: [], standards: [], tester: [] }
const missingChecks = []
for (const r of results) {
  const axis = r.axis
  reviews[axis] = reviews[axis] || []
  reviews[axis].push(...r.findings)
  const ids = (r.checks || []).map(c => c.id)
  for (const id of REQUIRED_CHECKS[axis] || []) if (!ids.includes(id)) missingChecks.push(`${axis}:${id}`)
  for (const c of r.checks || []) {
    if (!c.pass) reviews[axis].push({ file: '(檢查項)', issue: `${axis}:${c.id} 未通過：${c.reason}`, fix: '依理由修正後重新驗證', severity: 'major' })
  }
}
if (missingChecks.length) {
  return { mode: 'single', issue: n, build, reviews, reviewIncomplete: `review 缺必填檢查項：${missingChecks.join('、')}` }
}
const findings = Object.values(reviews).flat()
const major = findings.filter(f => f.severity !== 'minor')
log(`#${n} review/test: ${major.length} blocker/major, ${findings.length - major.length} minor`)

let fix = null
if (major.length) {
  phase('Fix')
  const list = major.map((f, i) => `${i + 1}. [${f.severity}] ${f.file}: ${f.issue} → ${f.fix}`).join('\n')
  const fixStep = { ...sup, phase: 'Fix' }
  const fixTask = supervisorTask(`逐條處理 PR ${build.pr} 上的 review／tester 意見（每個修正同樣 TDD、單一職責 commit；不同意就在 PR 回覆理由），重跑受影響的驗證，更新 PR 描述數字，push origin 到本 track 的 feature branch，並以 ${builderAcct} 在 PR 逐條回覆：\n${list}`)
  fix = await drive(fixStep, fixTask, SUP)
  const fixGaps = fix && fix.status === 'done' ? evidenceGaps(fix.evidence) : []
  if (fixGaps.length) return { mode: 'single', issue: n, build, findings, fix, incomplete: `修正後證據不齊：${fixGaps.join('；')}` }
}
return { mode: 'single', issue: n, build, reviews, findings, fix, worktree: plan.worktree, cleanup: plan.cleanup }
