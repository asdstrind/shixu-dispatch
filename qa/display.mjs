// Check the actual CSS, SVG labels and control hit areas at phone, tablet and desktop sizes.
import { strict as assert } from 'node:assert'
import { mkdirSync, writeFileSync } from 'node:fs'
import { randomUUID } from 'node:crypto'
import { join } from 'node:path'
import { browserSession, shots } from './browser-kit.mjs'
const instance = 'layout-' + randomUUID().slice(0, 8)
const dir = join(shots, instance)
mkdirSync(dir, { recursive: true })
const sizes = [
  [320, 640],
  [360, 780],
  [390, 844],
  [430, 932],
  [600, 800],
  [768, 1024],
  [900, 760],
  [940, 780],
  [941, 768],
  [1024, 768],
  [1160, 780],
  [1280, 720],
  [1366, 768],
  [1440, 900],
  [1536, 864],
  [1920, 1080],
]
const results = []
const warnings = []
function measure() {
  const el = (s) => document.querySelector(s)
  const all = (s) => Array.from(document.querySelectorAll(s))
  const box = (s) => el(s)?.getBoundingClientRect()
  const issues = []
  const margin = (title, n) => {
    if (n > 1.5) issues.push([title, Math.round(n)])
  }
  margin('body', document.documentElement.scrollWidth - innerWidth)
  for (const q of [
    '#board',
    '.ex-head',
    '.ex-stage',
    '.ex-transport',
    '.xv-forecast',
    '.xl-panel',
    '.ex-track-rail',
    '.ex-branch-caption',
    '.ex-summary',
    '.ex-counts',
    '.ex-mobile',
    '.xp-head',
    '.xp-tabs',
    '.xp-bottom',
    '.xp-fields',
    '.xp-adjust',
    '.xp-form',
    '.xs-comparison',
    '.ex-delivery',
    '.ex-kpis',
    '.execution-entry',
  ]) {
    const item = el(q)
    if (item?.offsetWidth) margin(q, item.scrollWidth - item.clientWidth)
  }
  for (const q of [
    '.ex-station-label b',
    '.ex-station-label em',
    '.ex-station-readout strong',
    '.ex-toggle',
    '.ex-time',
    '.xp-reservation',
    '.xp-status',
    '.xl-block span',
    '.xv-route button',
    '.ex-tool',
    '.xp-keep',
  ]) {
    for (const item of all(q)) {
      if (!item.offsetWidth) continue
      margin(q + '-text', item.scrollWidth - item.clientWidth)
      if (!item.closest('.xl-block')) continue
      const parent = item.parentElement
      const a = item.getBoundingClientRect(),
        b = parent.getBoundingClientRect()
      margin(
        q + ':' + item.textContent,
        Math.max(b.x - a.x, a.right - b.right, b.y - a.y, a.bottom - b.bottom),
      )
    }
  }
  const stage = box('.ex-stage'),
    stageRows = all('.ex-station').length
  const panel = box('.xl-chart')
  const last = all('.xl-block').reduce((y, b) => Math.max(y, b.getBoundingClientRect().bottom), 0)
  const info = box('.xv-forecast')
  const heading = box('.ex-head')
  const hasDesk = box('#assistant')?.width > 0
  const wide = !!el('.ex-wide')
  if (hasDesk && el('.xp-checked')) {
    const area = box('.xp-scroll')
    for (const item of all('.xp-keep,.xp-consequence,.xp-checked')) {
      const b = item.getBoundingClientRect()
      margin('hidden preview ' + item.className, Math.max(area.top - b.top, b.bottom - area.bottom))
    }
  }
  if (panel?.width && Number(el('#ex-scrub')?.value) >= 1440) {
    const needle = box('.xl-needle b'),
      pane = box('.xl-scroll'),
      labels = box('.xl-label')
    margin('clock partly hidden', Math.max(labels.right - needle.left, needle.right - pane.right))
  }
  if (stage?.width && stageRows && innerWidth >= 941) {
    if (!wide && !hasDesk) issues.push(['missing assistant', 1])
    margin('kpi outside window', info.bottom - innerHeight)
    if (wide && last && innerHeight >= 720 && innerWidth >= 1280)
      margin('last task outside presentation', last - innerHeight)
  }
  return {
    width: innerWidth,
    height: innerHeight,
    wide,
    stageRows,
    lastTaskY: Math.ceil(last),
    kpiY: Math.ceil(info?.bottom || 0),
    workspace: Math.round(heading?.width || 0),
    gantt: Math.round(panel?.width || 0),
    assistant: hasDesk,
    issues,
  }
}
await browserSession(
  async ({ page, click, wait, shot, errors, browser }) => {
    console.log(instance)
    const grab = async (view, size, picture = false) => {
      const [width, height] = size
      await page.setViewportSize({ width, height })
      await page.evaluate(() => document.fonts.ready)
      await page.evaluate(
        () => new Promise((ok) => requestAnimationFrame(() => requestAnimationFrame(() => ok(true)))),
      )
      const entry = { view, ...(await page.evaluate(measure)) }
      results.push(entry)
      if (entry.issues.length) {
        warnings.push(entry)
        console.log(view, width, entry.issues)
      }
      if (picture || entry.issues.length > 0) await shot(instance + '/' + view + '-' + width + 'x' + height)
    }
    const grid = async (view, pictures = [], widths = null) => {
      for (const size of sizes)
        if (!widths || widths.includes(size[0])) await grab(view, size, pictures.includes(size[0]))
    }
    const change = async (id) => {
      await click('[data-act=scenes]')
      await click('#overlay [data-act=scene][data-id=' + id + ']')
      await wait('.switcher:has-text("' + id + '")')
      await click('[data-act=execution]')
      await wait('.ex-stage')
    }
    const go = async (name, id) => click('[data-ex=' + name + ']' + (id ? '[data-id="' + id + '"]' : ''))
    try {
      await grid('welcome', [390, 1440], [320, 390, 768, 941, 1024, 1366, 1440])
      await change('S2')
      await grid('s2', [320, 390, 768, 1024, 1366, 1440, 1920])
      await go('dispatch')
      await wait('.ex-track [data-id=substitute][aria-pressed=true]')
      await page.locator('#ex-scrub').fill('750')
      await go('lens', 'parallel')
      await grid('paired', [390, 1024, 1440])
      await go('snapshot')
      await go('lens', 'machines')
      await click('.xl-block[data-id=T05]')
      await go('nudge', 10)
      await wait('.xp-checked')
      await grid('preview', [941, 1280, 1366, 1440], [941, 1024, 1160, 1280, 1366, 1440, 1536, 1920])
      await page.setViewportSize({ width: 390, height: 844 })
      await click('[data-act=mobile-chat]')
      await grid('phone-editor', [320, 390], [320, 360, 390, 430, 768, 940])
      for (const [width, height] of [
        [320, 640],
        [390, 844],
        [1280, 720],
      ]) {
        await page.setViewportSize({ width, height })
        await go('reset-move')
        await go('nudge', 10)
        await wait('.xp-checked')
        await grab('direct-edit', [width, height], true)
      }
      await page.setViewportSize({ width: 390, height: 844 })
      await go('keep', 'flow')
      await wait('.ex-branch-caption')
      await grid('edited', [390, 1024, 1280, 1440])
      await go('wide')
      await grid('edit-full', [1280, 1920], [1280, 1366, 1440, 1536, 1920])
      await go('wide')
      await change('E02')
      await grid('extended', [320, 390, 768, 1024, 1280, 1440, 1920])
      await go('wide')
      await grid('extended-full', [1280, 1366, 1536, 1920], [1024, 1280, 1366, 1440, 1536, 1920])
      await page.keyboard.press('Escape')
      await page.locator('.ex-wide').waitFor({ state: 'detached' })
      await change('E04')
      await go('lens', 'orders')
      await grid('turning', [390, 1440], [390, 941, 1024, 1280, 1440])
      await go('lens', 'delta')
      await grid('delivery', [390, 1440], [320, 390, 941, 1280, 1440])
      await go('lens', 'events')
      await grid('events', [390, 1440], [320, 390, 941, 1280, 1440])
      await page.setViewportSize({ width: 1440, height: 940 })
      await go('lens', 'machines')
      await go('conditions')
      await page.fill('#ex-fault-0', '12:00')
      await page.selectOption('#ex-fault-0-day', '1')
      await go('replan')
      await wait('[data-ex=replanned][data-id=right_shift]')
      await go('replanned', 'right_shift')
      await wait('.ex-branch-caption')
      await page.locator('#ex-scrub').fill('1500')
      await grid('overnight', [390, 1280, 1440], [320, 390, 941, 1024, 1280, 1440, 1920])
      for (const [width, height] of [
        [320, 640],
        [390, 844],
        [1280, 720],
      ]) {
        await page.setViewportSize({ width, height })
        await page.locator('#ex-scrub').fill('1580')
        await page.locator('#ex-scrub').fill('1500')
        await grab('direct-clock', [width, height], true)
      }
      assert.deepEqual(errors, [])
    } catch (e) {
      await shot(instance + '/failure', true)
      console.log((await page.locator('body').innerText()).slice(-600))
      throw e
    } finally {
      const report = { version: browser.version(), results, errors }
      writeFileSync(join(dir, 'layout.json'), JSON.stringify(report, null, 2) + '\n')
      console.log(instance, results.length, 'layouts', warnings.length, 'warnings')
    }
    assert.equal(warnings.length, 0)
  },
  instance,
  { offline: true },
)
