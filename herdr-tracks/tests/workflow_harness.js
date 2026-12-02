// 測試用：把 Workflow 腳本（含 export const meta、頂層 return）包成 async function 執行。
// 用法：node workflow_harness.js <script> --check          只編譯（語法檢查）
//       node workflow_harness.js <script> '<args JSON>'    以假的 agent/parallel/phase/log 執行並印出回傳值 JSON
//       node workflow_harness.js <script> '<args JSON>' '<假回應 JSON 陣列>'
//                                                  agent() 依序回傳陣列中的元素（測試實跑流程用）；沒給陣列時
// 任何 agent() 呼叫都視為錯誤（dry-run 不得啟動 agent）。
const fs = require('fs')
const [, , file, arg, cannedArg] = process.argv
const src = fs.readFileSync(file, 'utf8').replace(/^export\s+const\s+meta/m, 'const meta')
const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor
let fn
try {
  fn = new AsyncFunction('args', 'agent', 'parallel', 'pipeline', 'phase', 'log', src)
} catch (e) {
  console.error('SyntaxError: ' + e.message)
  process.exit(3)
}
if (arg === '--check') process.exit(0)
const calls = []
const schemas = []
const canned = cannedArg ? JSON.parse(cannedArg) : null
const agent = async (prompt, opts) => {
  calls.push(prompt.slice(0, 40))
  schemas.push((opts && opts.schema) || null)
  if (!canned) throw new Error('agent() 不應被呼叫')
  if (!canned.length) throw new Error('假 agent 回應用完了')
  return canned.shift()
}
const parallel = (fns) => Promise.all(fns.map((f) => f()))
fn(JSON.parse(arg), agent, parallel, null, () => {}, () => {})
  .then((r) => { console.log(JSON.stringify({ result: r, agentCalls: calls.length, schemas })) })
  .catch((e) => { console.log(JSON.stringify({ error: String(e.message || e), agentCalls: calls.length })); process.exit(1) })
