// Observe real animation frames, never drive the engine with a mocked clock.
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
process.env.DISPATCH_QA_ANIMATIONS = '1'
const { browserSession, shots } = await import('./browser-kit.mjs')
const name = 'playback-' + randomUUID().slice(0, 8)
const dir = join(shots, name)
mkdirSync(dir, { recursive: true })

function recordPlay() {
  return new Promise((resolve, reject) => {
    const toggle = document.querySelector('.ex-toggle')
    const scrub = document.getElementById('ex-scrub')
    let values = [],
      times = [],
      start,
      backward = 0,
      old = Number(scrub.value)
    const timeout = setTimeout(() => reject(Error('Playback did not stop')), 20000)
    toggle.addEventListener(
      'click',
      () => {
        start = performance.now()
        function tick() {
          const v = Number(scrub.value)
          if (v < old) backward++
          old = v
          times.push(performance.now())
          values.push(v)
          if (toggle.dataset.playing === 'true') requestAnimationFrame(tick)
          else {
            clearTimeout(timeout)
            const gaps = times
              .slice(1)
              .map((t, i) => t - times[i])
              .sort((a, b) => a - b)
            const percentile = (p) =>
              Number((gaps[Math.min(gaps.length - 1, Math.floor(gaps.length * p))] || 0).toFixed(1))
            resolve({
              start: Number(scrub.min),
              end: Number(scrub.max),
              last: v,
              duration_ms: Math.round(performance.now() - start),
              frames: times.length,
              displayed_minutes: new Set(values).size,
              backward,
              p50_ms: percentile(0.5),
              p95_ms: percentile(0.95),
              max_ms: percentile(1),
              nodes: document.querySelectorAll('*').length,
            })
          }
        }
        requestAnimationFrame(tick)
      },
      { once: true, capture: true },
    )
  })
}

await browserSession(
  async ({ page, wait, click, shot, errors, browser }) => {
    console.log(name)
    const report = { browser: browser.version(), speed: 240, loops: [], pins: {}, errors }
    const button = (cmd, id) => '[data-ex=' + cmd + ']' + (id == null ? '' : '[data-id="' + id + '"]')
    const go = (c, k) => click(button(c, k))
    const snap = async (title) => {
      await page.locator('#notification.show').waitFor({ state: 'hidden' })
      await shot(name + '/' + title)
    }
    const choose = async (id) => {
      await click('[data-act=scenes]')
      await click('#overlay [data-act=scene][data-id=' + id + ']')
      await wait('.switcher:has-text("' + id + '")')
      await click('[data-act=execution]')
      await wait('.ex-stage')
    }
    const run = async (ref, lens, index) => {
      await go('lens', lens)
      await go('begin')
      await page.selectOption('#ex-speed', '240')
      if ((await page.getAttribute(button('pause-event'), 'aria-pressed')) === 'true') await go('pause-event')
      const [value] = await Promise.all([page.evaluate(recordPlay), go('toggle')])
      assert.equal(value.backward, 0)
      assert.equal(value.end, value.last)
      assert.ok(value.displayed_minutes > 5)
      const verdict = (await page.locator('.ex-counts').innerText()).replace(/\s/g, '')
      assert.match(verdict, /在制0受阻0完工([0-9]+)\/\1$/)
      report.loops.push({ ref, lens, index, ...value })
      console.log(ref, lens, index, value.duration_ms, value.p95_ms, value.max_ms)
    }
    try {
      await page.setViewportSize({ width: 1440, height: 940 })
      await choose('E02')
      await go('dispatch')
      await wait('.ex-track [data-id=right_shift]')
      await go('track', 'right_shift')
      await click('.xl-block[data-id=A02T1]')
      await page.selectOption('#ex-machine', 'M02')
      await page.fill('#ex-start', '12:00')
      await wait('.xp-checked:has-text("12:00")')
      await go('keep', 'exact')
      await wait('.ex-branch-caption')
      assert.match(await page.locator('.ex-kpis').innerText(), /240/)
      await go('improve')
      await wait('.xp-evidence')
      const advice = await page.locator('.xp-turn').last().innerText()
      assert.match(advice, /从 135 降到 0/)
      assert.match(advice, /240 分钟变为 45 分钟/)
      await snap('eligible')
      await go('suggestion')
      await wait('.ex-kpis:has-text("45")')
      await go('review')
      await wait('dialog [data-ex=download]')
      assert.match(await page.locator('#overlay').innerText(), /默认方案不同/)
      const file = page.waitForEvent('download')
      await go('download')
      const audit = JSON.parse(readFileSync(await (await file).path(), 'utf8')).execution
      assert.equal(audit.plan.A02T1.start, 720)
      assert.equal(audit.plan.A02T1.machine, 'M02')
      assert.equal(audit.metrics.total_delay, 45)
      assert.equal(audit.metrics.urgent_delay, 0)
      assert.equal(audit.recipe.start_sha256, audit.audit.start_plan)
      assert.notEqual(audit.comparison.variant.default_sha256, audit.recipe.start_sha256)
      report.pins = { recipe: audit.recipe, finish: audit.finish, metrics: audit.metrics, received: true }
      await page.keyboard.press('Escape')
      await snap('winner')
      await go('wide')
      await page.setViewportSize({ width: 1280, height: 720 })
      await snap('projection')
      await go('wide')
      await page.setViewportSize({ width: 1440, height: 940 })
      await go('compact')
      await wait('.xp-turn:last-child .xp-evidence')
      const check = await page.locator('.xp-turn:last-child').innerText()
      assert.match(check, /45 分钟变为 0 分钟/)
      assert.match(check, /14:45/)
      await snap('earlier')
      await click('.xp-turn:last-child [data-ex=suggestion]')
      await wait('.ex-branch-caption:has-text("手动 3 步")')
      await go('review')
      await wait('[data-ex=download]')
      const chosen = page.waitForEvent('download')
      await go('download')
      const final = JSON.parse(readFileSync(await (await chosen).path(), 'utf8')).execution
      assert.deepEqual(final.plan.A02T1, audit.plan.A02T1)
      assert.equal(final.plan.A02T2.start, 810)
      assert.equal(final.orders.JA02.end, 885)
      assert.equal(final.metrics.total_delay, 0)
      assert.equal(final.metrics.urgent_delay, 0)
      assert.equal(final.audit.start_plan, audit.audit.start_plan)
      report.compact = {
        recipe: final.recipe,
        metrics: final.metrics,
        receipt: final.receipt,
        finish: final.finish,
      }
      await page.keyboard.press('Escape')
      await go('undo')
      await wait('.ex-branch-caption:has-text("手动 1 步")')
      await go('redo')
      await wait('.ex-branch-caption:has-text("手动 3 步")')
      await go('wide')
      await page.setViewportSize({ width: 1280, height: 720 })
      await snap('final')
      await go('wide')
      await page.setViewportSize({ width: 1440, height: 940 })
      for (const ref of ['E02', 'S2', 'S3', 'E04']) {
        if (ref !== 'E02') await choose(ref)
        for (const lens of ['machines', 'parallel', 'events']) {
          for (let round = 0; round < 2; round++) await run(ref, lens, round)
          const [first, second] = report.loops.slice(-2)
          assert.equal(first.nodes, second.nodes)
        }
      }
      await go('lens', 'machines')
      await go('begin')
      await page.selectOption('#ex-speed', '10')
      await go('toggle')
      await wait('.ex-toggle[data-playing=true]')
      await go('station', 'M04')
      await wait('.xw-ledger')
      await wait('.ex-toggle[data-playing=false]')
      const stop = await page.inputValue('#ex-scrub')
      await page.waitForTimeout(380)
      assert.equal(await page.inputValue('#ex-scrub'), stop)
      report.modalPause = true
      await page.keyboard.press('Escape')
      await go('snapshot')
      assert.deepEqual(errors, [])
    } catch (error) {
      await shot(name + '/failure', true)
      console.error((await page.locator('body').innerText()).slice(-1050))
      throw error
    } finally {
      writeFileSync(join(dir, 'playback.json'), JSON.stringify(report, null, 2) + '\n')
    }
  },
  name,
  { offline: true },
)
