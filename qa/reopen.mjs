// Real Chromium process restarts with disposable user directories, no user's Chrome/Edge profile.
import { chromium } from 'playwright-core'
import { mkdirSync, writeFileSync } from 'node:fs'
import { randomUUID } from 'node:crypto'
import { join } from 'node:path'
import assert from 'node:assert/strict'
const site = process.argv[2] || 'http://127.0.0.1:39563/shixu-dispatch/'
assert(new URL(site).protocol === 'https:' || new URL(site).hostname === '127.0.0.1')
const origin = new URL(site).origin
const dir = join(import.meta.dirname, '..', 'tmp', 'reopen-' + randomUUID().slice(0, 8))
mkdirSync(dir, { recursive: true })
process.env.TEMP = process.env.TMP = dir
const details = { site, visits: [], issues: [] }
const fake = 'temporary-' + randomUUID(),
  again = 'other-' + randomUUID()
const used = []
let intent
async function visit(device, work) {
  const b = await chromium.launchPersistentContext(join(dir, device), {
    channel: process.env.DISPATCH_QA_BROWSER || 'msedge',
    headless: true,
    viewport: { width: 1440, height: 940 },
    locale: 'zh-CN',
    serviceWorkers: 'block',
    ignoreHTTPSErrors: false,
  })
  const started = Date.now()
  try {
    await b.route('**/*', async (route) => {
      const r = route.request(),
        u = new URL(r.url()),
        h = await r.allHeaders()
      if (
        u.origin === origin &&
        r.method() === 'GET' &&
        !h.authorization &&
        !h['x-api-key'] &&
        !u.href.includes(fake) &&
        !u.href.includes(again)
      )
        return route.continue()
      if (u.href === 'https://isolated.invalid/v1/chat/completions' && r.method() === 'POST') {
        if (!intent || h.authorization !== 'Bearer ' + intent) details.issues.push('wrong device key')
        used.push(device)
        return route.fulfill({
          status: 200,
          contentType: 'application/json',
          headers: { 'access-control-allow-origin': origin },
          json: {
            choices: [
              {
                message: {
                  tool_calls: [{ function: { name: 'check_connection', arguments: '{"status":"ok"}' } }],
                },
                finish_reason: 'tool_calls',
              },
            ],
          },
        })
      }
      details.issues.push('unexpected request')
      return route.abort()
    })
    const p = b.pages()[0] || (await b.newPage())
    p.setDefaultTimeout(90000)
    p.on('pageerror', () => details.issues.push('page error'))
    p.on('dialog', (d) => d.accept())
    const netBefore = used.length
    await p.goto(site, { waitUntil: 'domcontentloaded' })
    await p.waitForSelector('#gate-secret, #board .execution-entry, #gate-retry')
    assert.equal(await p.locator('#gate-retry').count(), 0)
    assert.equal(used.length, netBefore)
    const first = !!(await p.locator('#gate-secret').count())
    const info = { device, first, timeMs: Date.now() - started }
    details.visits.push(info)
    await work(p, first)
    console.log('PASS', JSON.stringify(info))
  } finally {
    intent = null
    await b.close()
  }
}
async function enroll(p, model, key) {
  await p.waitForSelector('#gate-progress .available')
  assert.equal(await p.inputValue('#gate-secret'), '')
  if (!(await p.locator('#gate-settings').evaluate((el) => el.open))) await p.click('#gate-settings summary')
  await p.selectOption('#gate-provider', 'compatible')
  await p.fill('#gate-url', 'https://isolated.invalid/v1')
  await p.fill('#gate-model', model)
  await p.fill('#gate-secret', key)
  await p.click('#gate-form .gate-primary')
  await p.waitForSelector('#board .execution-entry')
}
async function check(p, model, key) {
  assert.equal(await p.locator('.profile-pick').innerText(), model)
  intent = key
  await p.click('.profile-pick')
  assert.equal(await p.inputValue('#profile-form [name=key]'), '')
  await p.click('[data-act=probe]')
  await p.waitForSelector('#probe-result.success')
  intent = null
  await p.keyboard.press('Escape')
}
try {
  await visit('device-a', async (p, first) => {
    assert(first)
    await enroll(p, 'machine-a', fake)
    await p.click('[data-act=walkthrough]')
    await p.waitForSelector('.xg-route')
    await p.click('[data-ex=tour][data-id="1"]')
    await p.click('[data-ex=reply-move]')
    await p.waitForSelector('.xp-checked')
    await p.click('[data-ex=keep][data-id=flow]')
    await p.waitForSelector('.ex-branch-caption')
    await p.click('[data-ex=save]')
    await p.fill('#ex-name', 'S2 浏览器重启复核')
    await p.click('#ex-name-form .primary')
    await p.waitForSelector('.ex-branch-caption:has-text("重启复核")')
    assert.equal(used.length, 0)
  })
  await visit('device-b', async (p, first) => {
    assert(first)
    await enroll(p, 'machine-b', again)
    await check(p, 'machine-b', again)
    await p.click('nav [data-id=history]')
    await p.click('[data-act=archive-lab]')
    await p.waitForSelector('#overlay[open]')
    assert(!(await p.locator('#overlay').innerText()).includes('重启复核'))
  })
  await visit('device-a', async (p, first) => {
    assert(!first)
    await check(p, 'machine-a', fake)
    await p.click('nav [data-id=history]')
    await p.click('[data-act=archive-lab]')
    await p.waitForSelector('#overlay:has-text("S2 浏览器重启复核")')
    await p.keyboard.press('Escape')
    await p.click('[data-act=system]')
    await p.click('#forget-workspace')
    await p.waitForSelector('#gate-secret')
  })
  await visit('device-a', async (p, first) => {
    assert(first)
  })
  await visit('device-b', async (p, first) => {
    assert(!first)
    await check(p, 'machine-b', again)
    await p.click('[data-act=system]')
    await p.click('#forget-workspace')
    await p.waitForSelector('#gate-secret')
  })
  assert.deepEqual(used, ['device-b', 'device-a', 'device-b'])
  assert.deepEqual(details.issues, [])
  details.passed = true
} catch (err) {
  details.passed = false
  process.exitCode = 1
  console.log(String(err.stack).replaceAll(fake, '[test]').replaceAll(again, '[test]').slice(0, 640))
} finally {
  console.log(dir)
  writeFileSync(join(dir, 'result.json'), JSON.stringify(details, null, 2))
}
