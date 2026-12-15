// Exercise the actual production worker and device UI. No real API key or model.
// Browser profiles are temporary. Non-site requests can only reach the local
// test double below and are never forwarded to a provider.
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { readFileSync, writeFileSync, mkdirSync } from 'node:fs'
import { join, resolve } from 'node:path'
import { chromium } from 'playwright-core'

const site = new URL(process.argv[2] || 'http://127.0.0.1:39563/shixu-dispatch/')
assert(site.protocol === 'https:' || site.hostname === '127.0.0.1')
const beijing = 'https://dashscope.aliyuncs.com'
const target = 'https://provider.invalid'
const other = 'https://second.invalid'
const channel = process.env.DISPATCH_QA_BROWSER || 'chrome'
const tmp = resolve(import.meta.dirname, '..', 'tmp', 'web-' + randomUUID().slice(0, 8))
mkdirSync(tmp, { recursive: true })
process.env.TMP = process.env.TEMP = tmp
const browser = await chromium.launch({ channel, headless: true })
const testKey = 'test-' + randomUUID()
const nextKey = 'test-' + randomUUID()
const passphrase = randomUUID()
const sensitive = [testKey, nextKey, passphrase]
const containsPrivate = (s) => sensitive.some((key) => String(s).includes(key))
const checks = [],
  errors = [],
  requests = []
const state = { channel, version: browser.version(), site: site.href, checks, errors, requests }
const pass = (label) => {
  checks.push(label)
  console.log('PASS', label)
}
let behavior = 'ok',
  unblock,
  requireKey = testKey,
  created = 0
const answers = {
  check_connection: { status: 'ok' },
  inspect_execution: { action: 'cause', query: 'T06 工序 等待' },
  interpret_report: {
    action: 'schedule',
    topic: 'orders',
    changes: [{ target: 'M01', kind: 'fault', start: 600, end: 720 }],
    goals: ['urgent', 'due'],
    allow: true,
    subjects: ['M01', 'T02'],
    queries: [
      '原计划保护 执行状态 直接影响 后序工序',
      '设备故障 任务右移 设备替代 连续空闲窗口',
      '紧急任务 交期 延期 变更 偏移',
    ],
  },
  choose_repair: { strategy: 'right_shift', task: '', rule: 'D03' },
  recommend_plan: { strategy: 'substitute', criterion: 'late_orders', references: ['D07'] },
}

async function testRoute(route) {
  const req = route.request()
  const u = new URL(req.url())
  const method = req.method()
  const headers = await req.allHeaders()
  const payload = req.postData() || ''
  if (containsPrivate(u.href) || containsPrivate(payload)) errors.push('secret in URL or body')
  if (u.origin === site.origin) {
    if (
      !['GET', 'HEAD'].includes(method) ||
      headers.authorization ||
      headers['x-api-key'] ||
      containsPrivate(JSON.stringify(headers)) ||
      u.pathname.includes('/api/')
    ) {
      errors.push('credential or POST at static host')
      return route.abort()
    }
    return route.continue()
  }
  if (![target, other, beijing].includes(u.origin) || behavior === 'redirected') {
    errors.push('unexpected destination')
    return route.abort()
  }
  const cors = {
    'access-control-allow-origin': site.origin,
    'access-control-allow-headers': '*',
    'access-control-allow-methods': 'POST,OPTIONS',
  }
  if (method === 'OPTIONS') return route.fulfill({ status: 204, headers: cors })
  const anthropic = u.pathname.endsWith('/messages')
  const embedding = u.pathname.endsWith('/embeddings')
  const ok = anthropic
    ? headers['x-api-key'] === requireKey && !headers.authorization
    : headers.authorization === 'Bearer ' + requireKey && !headers['x-api-key']
  if (!ok || method !== 'POST' || headers.referer || headers.cookie) errors.push('wrong transport headers')
  if (anthropic && headers['anthropic-dangerous-direct-browser-access'] !== 'true')
    errors.push('missing CORS opt-in')
  const body = JSON.parse(payload)
  if (u.origin === beijing) {
    assert.equal(u.pathname, '/compatible-mode/v1/' + (embedding ? 'embeddings' : 'chat/completions'))
    assert.equal(body.model, embedding ? 'text-embedding-v4' : 'qwen3.7-flash')
    if (!embedding) assert.equal(body.enable_thinking, false)
  }
  const tool = embedding ? 'embed' : anthropic ? body.tools?.[0]?.name : body.tools?.[0]?.function?.name
  requests.push({
    kind: tool,
    status: behavior,
    protocol: anthropic ? 'anthropic' : 'openai',
    stream: !!body.stream,
  })
  if (behavior === 'slow')
    await new Promise((r) => {
      unblock = r
    })
  if (behavior === 'unauthorized')
    return route.fulfill({ status: 401, headers: cors, json: { error: { message: requireKey } } })
  if (behavior === 'redirect') {
    behavior = 'redirected'
    return route.fulfill({ status: 307, headers: { ...cors, location: other + '/forbidden' } })
  }
  if (behavior === 'echo') return route.fulfill({ status: 200, headers: cors, json: { invalid: requireKey } })
  if (embedding)
    return route.fulfill({
      status: 200,
      headers: cors,
      json: {
        data: body.input.map((text, i) => ({ index: i, embedding: [text.length + 1, 2, 4] })),
        usage: { total_tokens: 3 },
      },
    })
  if (!answers[tool]) {
    errors.push('unknown tool')
    return route.abort()
  }
  if (anthropic) {
    return route.fulfill({
      status: 200,
      headers: cors,
      json: {
        content: [{ type: 'tool_use', name: tool, input: answers[tool] }],
        usage: { input_tokens: 6, output_tokens: 2 },
      },
    })
  }
  const data = {
    tool_calls: [
      { index: 0, type: 'function', function: { name: tool, arguments: JSON.stringify(answers[tool]) } },
    ],
  }
  const message = {
    choices: [{ [body.stream ? 'delta' : 'message']: data, finish_reason: 'tool_calls' }],
    usage: { total_tokens: 11 },
  }
  if (body.stream)
    return route.fulfill({
      status: 200,
      headers: cors,
      contentType: 'text/event-stream',
      body: 'data: ' + JSON.stringify(message) + '\n\ndata: [DONE]\n\n',
    })
  return route.fulfill({ status: 200, headers: cors, json: message })
}

async function device() {
  const ctx = await browser.newContext({
    viewport: { width: 1440, height: 940 },
    locale: 'zh-CN',
    acceptDownloads: true,
  })
  await ctx.route('**/*', (r) =>
    testRoute(r).catch(() => {
      errors.push('request interception failed')
      return r.abort().catch(() => {})
    }),
  )
  ctx.on('page', (p) => {
    p.setDefaultTimeout(20000)
    p.on('console', (msg) => {
      if (containsPrivate(msg.text())) errors.push('private console output')
    })
    p.on('pageerror', (e) => errors.push(containsPrivate(e.message) ? 'private error' : e.message.slice(0, 80)))
    p.on('dialog', (d) => d.accept())
  })
  created++
  return ctx
}

const first = async (p) => {
  await p.goto(site.href, { waitUntil: 'domcontentloaded', timeout: 90000 })
  await p.waitForSelector('#gate-secret', { timeout: 60000 })
  await p.waitForSelector('#gate-progress .available', { timeout: 120000 })
  assert.equal(await p.locator('#board').count(), 0)
  assert.equal(await p.inputValue('#gate-secret'), '')
}
async function fill(p, mode = 'device', key = testKey) {
  if (!(await p.locator('#gate-settings').evaluate((el) => el.open))) await p.click('#gate-settings summary')
  await p.selectOption('#gate-provider', 'compatible')
  await p.fill('#gate-url', target + '/v1')
  await p.fill('#gate-model', 'qa-model')
  await p.fill('#gate-secret', key)
  await p.selectOption('#gate-policy', mode)
  if (mode === 'passphrase') await p.fill('#gate-password', passphrase)
}
async function enter(p, mode = 'device', key = testKey) {
  await fill(p, mode, key)
  await p.click('#gate-form .gate-primary')
  await p.waitForSelector('#board .execution-entry')
  assert.match(await p.locator('.profile-pick').innerText(), /qa-model/)
}
async function inspect(p) {
  return p.evaluate(async (values) => {
    const has = (x) => values.some((v) => String(x).includes(v))
    const dbName = (await indexedDB.databases()).find((d) => d.name.startsWith('shixu-device-v1:')).name
    const db = await new Promise((ok, no) => {
      const q = indexedDB.open(dbName)
      q.onsuccess = () => ok(q.result)
      q.onerror = () => no()
    })
    async function load(x) {
      return new Promise((ok, no) => {
        const q = db.transaction('local', 'readonly').objectStore('local').get(x)
        q.onsuccess = () => ok(q.result)
        q.onerror = () => no()
      })
    }
    const c = await load('vault')
    const files = await load('workspace')
    db.close()
    const leaks =
      has(document.documentElement.outerHTML) ||
      has(location.href) ||
      has(JSON.stringify(localStorage)) ||
      has(JSON.stringify(sessionStorage)) ||
      has(JSON.stringify(c)) ||
      Object.values(files || {}).some((file) => has(new TextDecoder().decode(file)))
    const historyHash = files
      ? Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', files['history.sqlite3']))).join('.')
      : ''
    return {
      leaks,
      historyHash,
      mode: c?.mode || 'none',
      keys: Object.keys(c || {}).sort(),
      cipher: c?.cipher?.byteLength,
      extractable: c?.key?.extractable,
      algorithm: c?.key?.algorithm?.name,
      files: Object.keys(files || {}).length,
    }
  }, sensitive)
}
const visible = (p, s) => p.locator(s).first().waitFor({ state: 'visible' })
const click = (p, s) => p.locator(s).first().click()
const body = (p) => p.locator('body').innerText()
const close = (p) => p.keyboard.press('Escape')
const px = (p, file) => p.screenshot({ path: join(tmp, file + '.png'), fullPage: true })
const waitForWork = async (p) => p.waitForSelector('#board .execution-entry, .validated', { timeout: 120000 })
const waitForCall = async (type, count) => {
  const start = Date.now()
  while (requests.filter((q) => q.kind === type).length < count && Date.now() - start < 10000)
    await new Promise((r) => setTimeout(r, 80))
  assert(requests.filter((q) => q.kind === type).length >= count)
}

let p
try {
  const a = await device()
  p = await a.newPage()
  const started = Date.now()
  await first(p)
  state.firstLoadMs = Date.now() - started
  await p.click('[data-case=right_shift]')
  assert.match(await p.innerText('#case-impact'), /15:30/)
  await p.click('[data-case=substitute]')
  assert.match(await p.innerText('#case-impact'), /13:30/)
  for (const [width, height] of [
    [1440, 900],
    [1280, 720],
    [1024, 768],
    [920, 800],
    [390, 844],
    [320, 700],
  ]) {
    await p.setViewportSize({ width, height })
    assert(await p.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1))
    if ([1440, 390].includes(width)) await px(p, 'start-' + width)
  }
  await p.setViewportSize({ width: 1440, height: 940 })
  await p.click('#gate-form .gate-primary')
  assert.equal(await p.locator('#board').count(), 0)
  await fill(p)
  await p.fill('#gate-url', 'http://provider.invalid/v1')
  assert.equal(await p.inputValue('#gate-secret'), '')
  await p.fill('#gate-secret', testKey)
  await p.click('#gate-form .gate-primary')
  await visible(p, '#gate-error:not([hidden])')
  assert.equal(await p.locator('#board').count(), 0)
  await enter(p)
  assert.equal(requests.length, 0)
  const vault = await inspect(p)
  assert.equal(vault.leaks, false)
  assert.equal(vault.extractable, false)
  assert.equal(vault.algorithm, 'AES-GCM')
  assert(vault.cipher > 100)
  assert.equal(vault.mode, 'device')
  pass('Fresh profile requires a key, no charge on entry, HTTPS validation, local ciphertext')
  const second = await a.newPage()
  await second.goto(site.href)
  await visible(second, '#gate-action h2:has-text("已有工作台")')
  await second.close()
  await p.reload()
  await waitForWork(p)
  assert.equal(await p.locator('#gate-secret').count(), 0)
  assert.equal(requests.length, 0)
  pass('Refresh restores the connection and another tab cannot overwrite this workspace')

  await click(p, '.profile-pick')
  await click(p, '[data-act=probe]')
  await visible(p, '#probe-result.success')
  assert.equal(requests[0].kind, 'check_connection')
  for (const [scenario, label] of [
    ['unauthorized', '401'],
    ['echo', '敏感内容'],
    ['redirect', '无法直连'],
  ]) {
    behavior = scenario
    await click(p, '[data-act=probe]')
    await visible(p, '#probe-result.danger-link:has-text("' + label + '")')
    assert(!containsPrivate(await body(p)))
  }
  behavior = 'ok'
  await p.fill('#profile-form [name=key]', testKey)
  await p.fill('#profile-form [name=url]', other + '/v1')
  assert.equal(await p.inputValue('#profile-form [name=key]'), '')
  await click(p, '#profile-form button[type=submit]')
  await visible(p, '#probe-result.danger-link:has-text("重新填写")')
  await close(p)
  pass('Direct OpenAI-compatible probe, no raw error body, no redirect and endpoint change requires a new key')

  await click(p, '[data-act=scene][data-id=S2]')
  await visible(p, '.run-prompt:has-text("S2")')
  await click(p, '.run-prompt')
  await visible(p, '.validated')
  for (const name of ['interpret_report', 'choose_repair', 'recommend_plan'])
    assert.equal(requests.filter((r) => r.kind === name).length, 1)
  const id = await p.getAttribute('#main', 'data-run')
  await click(p, '[data-act=export]')
  const download = p.waitForEvent('download')
  await click(p, '[data-act=download-json]')
  const file = await download
  const raw = readFileSync(await file.path(), 'utf8')
  assert(!containsPrivate(raw))
  const run = JSON.parse(raw)
  assert.equal(run.result.recommended, 'substitute')
  assert.equal(run.result.candidates.substitute.metrics.total_delay, 0)
  assert.equal(run.result.candidates.right_shift.metrics.total_delay, 90)
  assert.equal(run.profile.model, 'qa-model')
  await close(p)
  await p.reload()
  await visible(p, '.validated')
  assert.equal(await p.getAttribute('#main', 'data-run'), id)
  const stored = await inspect(p)
  assert(!stored.leaks && stored.files === 1)
  pass('Three streamed tool decisions, independent validation, JSON download and persisted S2 history')
  await click(p, '[data-act=execution]')
  await click(p, '[data-ex=panel][data-id=chat]')
  await p.selectOption('#ex-model', 'live')
  await p.fill('#ex-question', 'T06 为什么还在等待？')
  await click(p, '#ex-question-form button[type=submit]')
  await visible(p, '.xp-model:has-text("qa-model")')
  assert.equal(requests.filter((r) => r.kind === 'inspect_execution').length, 1)
  behavior = 'slow'
  await p.fill('#ex-question', 'T06 为什么还没有加工？')
  await click(p, '#ex-question-form button[type=submit]')
  await waitForCall('inspect_execution', 2)
  await click(p, '[data-ex=stop-question]')
  await p.waitForSelector('[data-ex=stop-question]', { state: 'hidden' })
  unblock?.()
  behavior = 'ok'
  await click(p, '[data-ex=exit]')
  await visible(p, '.validated')
  pass('Sandbox asks a live-mode tool and cancels a stalled question independently')
  const calls = requests.length
  await click(p, '[data-act=replay]')
  await p.waitForFunction(
    (key) => document.querySelector('#main').dataset.run !== key && !!document.querySelector('.validated'),
    id,
  )
  assert.equal(requests.length, calls)
  await click(p, '[data-act=system]')
  const archive = p.waitForEvent('download')
  await click(p, '[data-act=backup]')
  const zip = await archive
  assert.match(zip.suggestedFilename(), /^dispatch-.*\.zip$/)
  await zip.saveAs(join(tmp, 'local-history.zip'))
  await close(p)
  pass('Offline replay performs no new inference and backup downloads locally')
  await click(p, '.profile-pick')
  await click(p, '[data-act=add-profile]')
  await p.fill('#profile-form [name=name]', 'Second')
  await p.selectOption('#profile-form [name=protocol]', 'anthropic')
  await p.fill('#profile-form [name=url]', other + '/v1')
  await p.fill('#profile-form [name=model]', 'qa-messages')
  await p.fill('#profile-form [name=key]', nextKey)
  await p.uncheck('#profile-form [name=stream]')
  await click(p, '#profile-form button[type=submit]')
  await visible(p, '#probe-result.success')
  requireKey = nextKey
  await click(p, '[data-act=probe]')
  await visible(p, '#probe-result.success:has-text("连接成功")')
  assert.equal(requests.at(-1).protocol, 'anthropic')
  await click(p, '.profile-list [data-act=profile]:not(.selected)')
  await click(p, '[data-act=select-profile]')
  await visible(p, '#probe-result.success')
  requireKey = testKey
  await click(p, '[data-act=probe]')
  await visible(p, '#probe-result.success:has-text("连接成功")')
  assert.equal(requests.at(-1).protocol, 'openai')
  await click(p, '.profile-list [data-act=profile]:not(.selected)')
  await click(p, '[data-act=delete-profile]')
  await visible(p, '#probe-result.success:has-text("已删除")')
  assert.equal(await p.locator('.profile-list [data-act=profile]').count(), 1)
  // Deleting an active connection must not delete or overwrite the remaining one.
  await click(p, '[data-act=add-profile]')
  await p.fill('#profile-form [name=name]', 'Temporary')
  await p.fill('#profile-form [name=url]', other + '/v1')
  await p.fill('#profile-form [name=model]', 'qa-alternative')
  await p.fill('#profile-form [name=key]', nextKey)
  await p.selectOption('#profile-form [name=protocol]', 'anthropic')
  assert.equal(await p.inputValue('#profile-form [name=key]'), '')
  await p.fill('#profile-form [name=key]', nextKey)
  await click(p, '#profile-form button[type=submit]')
  await visible(p, '#probe-result.success')
  assert.equal(await p.inputValue('#profile-form [name=model]'), 'qa-alternative')
  await click(p, '[data-act=delete-profile]')
  await visible(p, '#probe-result.success:has-text("已删除")')
  assert.equal(await p.inputValue('#profile-form [name=model]'), 'qa-model')
  assert.equal(await p.locator('.profile-list [data-act=profile]').count(), 1)
  await p.fill('#profile-form [name=key]', nextKey)
  await p.fill('#profile-form [name=embedding]', 'embedding-sample')
  await click(p, '#profile-form button[type=submit]')
  await visible(p, '#probe-result.success')
  await close(p)
  await p.reload()
  await visible(p, '.validated')
  await click(p, '.profile-pick')
  requireKey = nextKey
  await click(p, '[data-act=probe]')
  await visible(p, '#probe-result.success:has-text("embedding-sample（3 维）")')
  assert.equal(requests.at(-1).kind, 'embed')
  assert(!(await inspect(p)).leaks)
  await close(p)
  pass('Anthropic Messages, multiple providers, selecting, removing, rotating and restoring a key, embeddings')

  const b = await device()
  const fresh = await b.newPage()
  await first(fresh)
  assert.equal((await inspect(fresh)).mode, 'none')
  await enter(fresh, 'passphrase')
  const protectedState = await inspect(fresh)
  assert.equal(protectedState.mode, 'passphrase')
  assert(!protectedState.keys.includes('key') && !protectedState.leaks)
  await fresh.reload()
  await visible(fresh, '#gate-password')
  await visible(fresh, '#gate-progress .available')
  await fresh.fill('#gate-password', 'wrong-local-passphrase')
  await click(fresh, '#gate-form button[type=submit]')
  await visible(fresh, '#gate-error:has-text("口令")')
  assert.equal(await fresh.locator('#board').count(), 0)
  await fresh.fill('#gate-password', passphrase)
  await click(fresh, '#gate-form button[type=submit]')
  await waitForWork(fresh)
  requireKey = testKey
  await click(fresh, '.profile-pick')
  await click(fresh, '[data-act=probe]')
  await visible(fresh, '#probe-result.success')
  await click(fresh, '[data-act=delete-profile]')
  await visible(fresh, '#gate-secret')
  assert.equal((await inspect(fresh)).mode, 'none')
  await b.close()
  requireKey = nextKey
  await click(p, '.profile-pick')
  await click(p, '[data-act=probe]')
  await visible(p, '#probe-result.success')
  await close(p)
  pass(
    'Independent device forces its own key, local passphrase, bad unlock, delete last profile with other device unaffected',
  )

  const before = requests.length
  await click(p, '[data-act=system]')
  await click(p, '#forget-credentials')
  await visible(p, '#gate-secret')
  await visible(p, '#gate-progress .available')
  const cleared = await inspect(p)
  assert.equal(cleared.mode, 'none')
  assert(cleared.files === 1)
  await enter(p, 'session')
  await click(p, '[data-act=mode]')
  await click(p, '[data-act=set-mode][data-id=offline]')
  await click(p, '.run-prompt')
  await visible(p, '.validated')
  const transient = await p.getAttribute('#main', 'data-run')
  assert.equal((await inspect(p)).historyHash, cleared.historyHash)
  assert.equal(
    await p.evaluate(() => Object.keys(sessionStorage).some((k) => k.startsWith('shixu-v5/'))),
    false,
  )
  await p.reload()
  await visible(p, '#gate-secret')
  await visible(p, '#gate-progress .available')
  assert.equal((await inspect(p)).mode, 'none')
  assert.equal(requests.length, before)
  await enter(p, 'device')
  await click(p, 'nav [data-id=history]')
  await visible(p, '#history-query')
  const history = await inspect(p)
  assert.equal(history.files, 1)
  assert.equal(history.historyHash, cleared.historyHash)
  assert.equal(await p.evaluate((id) => document.body.innerText.includes(id), transient), false)
  assert.equal(requests.length, before)
  await click(p, '[data-act=system]')
  await click(p, '#forget-workspace')
  await visible(p, '#gate-secret')
  const clean = await inspect(p)
  assert.equal(clean.mode, 'none')
  assert.equal(clean.files, 0)
  assert.equal(await p.inputValue('#gate-secret'), '')
  pass('Forget connection only, one-session offline calculation, refresh prompts again and full local reset')

  await a.close()

  const course = await device()
  p = await course.newPage()
  await first(p)
  const previousCalls = requests.length
  requireKey = testKey
  assert.equal(await p.locator('#gate-form input:visible').count(), 1)
  assert.equal(await p.inputValue('#gate-model'), 'qwen3.7-flash')
  assert.equal(await p.inputValue('#gate-embedding'), 'text-embedding-v4')
  assert.equal(await p.inputValue('#gate-url'), beijing + '/compatible-mode/v1')
  await p.fill('#gate-secret', testKey)
  await click(p, '#gate-form .gate-primary')
  await waitForWork(p)
  assert.equal(requests.length, previousCalls)
  await click(p, '.profile-pick')
  await click(p, '[data-act=probe]')
  await visible(p, '#probe-result.success:has-text("text-embedding-v4（3 维）")')
  assert.deepEqual(requests.slice(previousCalls).map((r) => r.kind), ['check_connection', 'embed'])
  await p.fill('#profile-form [name=model]', 'qwen-plus')
  await p.fill('#profile-form [name=embedding]', '123456')
  await click(p, '#profile-form button[type=submit]')
  await visible(p, '#probe-result.success')
  await p.reload()
  await waitForWork(p)
  await click(p, '.profile-pick')
  assert.equal(await p.inputValue('#profile-form [name=model]'), 'qwen-plus')
  await click(p, '#use-bailian')
  assert.equal(await p.inputValue('#profile-form [name=embedding]'), 'text-embedding-v4')
  await click(p, '#profile-form button[type=submit]')
  await visible(p, '#probe-result.success')
  await click(p, '[data-act=probe]')
  await visible(p, '#probe-result.success:has-text("qwen3.7-flash")')
  await click(p, '[data-act=add-profile]')
  assert.equal(await p.inputValue('#profile-form [name=model]'), 'qwen3.7-flash')
  await p.fill('#profile-form [name=url]', other + '/v1')
  await p.fill('#profile-form [name=key]', nextKey)
  await click(p, '#use-bailian')
  assert.equal(await p.inputValue('#profile-form [name=key]'), '')
  await course.close()
  pass('Key-only setup, both Beijing models, saved profile restore and destination isolation')
  assert.deepEqual(errors, [])
  state.devices = created
  state.passed = true
} catch (err) {
  const clean = (s) => sensitive.reduce((s, k) => s.replaceAll(k, '[redacted]'), String(s))
  console.log('FAIL', clean(err.stack).slice(0, 740))
  if (p && !p.isClosed()) {
    const message = await p
      .locator('#gate-error,#gate-reason,#probe-result,#notification, .xp-message-error,.message-error')
      .allTextContents()
    console.log('ui', clean(message).slice(-360))
    await p.locator('input').evaluateAll((inputs) =>
      inputs.forEach((x) => {
        if (x.type === 'password') x.value = ''
      }),
    )
    if (!containsPrivate(await body(p))) await px(p, 'failure')
  }
  state.passed = false
  process.exitCode = 1
} finally {
  unblock?.()
  await browser.close()
  if (!containsPrivate(JSON.stringify(state)))
    writeFileSync(join(tmp, 'results.json'), JSON.stringify(state, null, 2))
  console.log(
    'results',
    tmp.split(/[\\/]/).at(-1),
    'calls to controlled doubles',
    requests.length,
    'issues',
    errors.length,
  )
}
