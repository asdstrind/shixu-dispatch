// Full offline browser workflow. All numbers are checked against the S2 course snapshot.
import { strict as assert } from 'node:assert'
import { randomUUID } from 'node:crypto'
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { browserSession, shots } from './browser-kit.mjs'

const folder = 'execution-' + randomUUID().slice(0, 8)
mkdirSync(join(shots, folder), { recursive: true })
const results = []
await browserSession(
  async ({ page, click, wait, shot, browser, errors }) => {
    const ex = (name, id) => `[data-ex="${name}"]` + (id === undefined ? '' : `[data-id="${id}"]`)
    const go = (name, id) => click(ex(name, id))
    const act = (name) => click('[data-act="' + name + '"]')
    const block = (i) => '.xl-block[data-id="' + i + '"]'
    const station = (m) => '.ex-station[data-id="' + m + '"]'
    const chosen = (id) => wait('.ex-track ' + ex('track', id) + '[aria-pressed=true]')
    const val = (selector) => page.locator(selector).first().inputValue()
    const text = async (selector) => (await page.locator(selector).first().innerText()).replace(/\s+/g, ' ')
    const has = async (selector, regex) =>
      assert.match(await text(selector), regex, selector + ' should match ' + regex)
    const pass = (message) => {
      results.push(message)
      console.log('PASS', message)
    }
    const clear = async () => {
      await page.locator('#notification.show').waitFor({ state: 'hidden', timeout: 6500 })
    }
    const snap = async (name) => {
      await clear()
      await shot(folder + '/' + name)
    }
    const clock = async (t) => {
      await page.locator('[data-ex-clock]').filter({ hasText: t }).waitFor()
      assert.equal(await text('[data-ex-clock-side]'), t)
    }
    const time = async (n, t) => {
      await page.locator('#ex-scrub').fill(String(n))
      await clock(t)
      assert.equal(await val('#ex-scrub'), String(n))
    }
    const close = async () => {
      await page.keyboard.press('Escape')
      await page.locator('#overlay[open]').waitFor({ state: 'hidden' })
    }
    const run = () => page.getAttribute('#main', 'data-run')
    const answer = async (q, regex) => {
      await go('panel', 'chat')
      const n = await page.locator('.xp-turn').count()
      await page.fill('#ex-question', q)
      await page.locator('#ex-question').press('Enter')
      await page.locator('.xp-turn').nth(n).locator('.xp-evidence').waitFor()
      assert.match(await page.locator('.xp-turn').nth(n).innerText(), regex)
    }
    const audit = async () => {
      await go('review')
      await wait(ex('download'))
      const recv = page.waitForEvent('download')
      await go('download')
      const file = await recv
      const obj = JSON.parse(readFileSync(await file.path(), 'utf-8'))
      assert.match(file.suggestedFilename(), /时序-推演-S2-.*\.json/)
      assert.equal(obj.verification, 'recomputed')
      assert.equal(obj.context.ref, 'S2')
      assert.equal(obj.context.run, source)
      assert.match(obj.execution.receipt, /^[a-f0-9]{64}$/)
      await close()
      return obj
    }
    const drag = async (id, distance, other, expect, cancel = false) => {
      const src = page.locator(block(id))
      await src.scrollIntoViewIfNeeded()
      const rect = await src.boundingBox(),
        dest = other ? await page.locator('.xl-line[data-lane=' + other + ']').boundingBox() : rect
      const x = rect.x + rect.width / 2,
        y = rect.y + rect.height / 2
      await page.mouse.move(x, y)
      await page.mouse.down()
      await page.mouse.move(x + distance * rect.width, dest.y + dest.height / 2, { steps: 10 })
      await has('.xl-ghost', expect)
      if (cancel) await page.keyboard.press('Escape')
      await page.mouse.up()
      assert.equal(await page.locator('.xl-ghost').count(), 0)
    }
    let source
    const posts = []
    page.on('request', (req) => {
      if (req.method() === 'POST') posts.push(new URL(req.url()).pathname)
    })
    try {
      await act('scenes')
      await click('#overlay [data-act=scene][data-id=S2]')
      await wait('.switcher:has-text("S2")')
      await snap('entry')
      await act('execution')
      await chosen('disrupted')
      await clock('10:00')
      assert.equal(await run(), '')
      await has('.xv-route', /M01.*T02.*T03.*T06.*J03/)
      await has('.ex-kpis', /90/)
      await has(station('M01'), /故障.*T02.*12:00/)
      await has(station('M02'), /T04.*66%/)
      await snap('fault')
      await go('track', 'nominal')
      await has(station('M01'), /T02.*0%/)
      await has('.xp-form', /仅供对照/)
      await go('lens', 'parallel')
      await go('begin')
      await page.selectOption('#ex-speed', '1440')
      await go('toggle')
      await clock('10:00')
      await wait('[data-ex=toggle][aria-label=播放]')
      await has('#notification', /对照方案出现异常/)
      await go('lens', 'machines')
      await go('track', 'disrupted')
      await go('begin')
      await clock('08:00')
      await page.selectOption('#ex-speed', '240')
      await go('toggle')
      await clock('10:00')
      await wait('[data-ex=toggle][aria-label=播放]')
      await go('prev')
      assert.ok(Number(await val('#ex-scrub')) < 600)
      await go('next')
      await clock('10:00')
      await go('event-path', 'T06')
      await clock('13:00')
      await has('.xp-guide', /T03/)
      await has('.xp-status', /受阻/)
      await go('cause')
      await wait('.xp-evidence')
      await has('.xp-turn', /T03.*T02|T02.*T03/)
      await snap('cause')
      await go('lens', 'events')
      await wait('.xl-event.blocked')
      await click('.xl-event.event_start')
      await clock('10:00')
      await go('station', 'M01')
      await wait('.xw-ledger')
      assert.equal(await text('.xw-ledger [data-total=restricted]'), '0 分')
      await has('#overlay', /故障.*T02.*T03/)
      await click('#overlay [data-id=T02]')
      await go('lens', 'machines')
      pass('S2 原计划、遇异常暂停、同刻事件、设备队列与 T06 阻塞追问')
      // A slow local answer that reaches the browser after cancellation must not replace the new one.
      let release
      const held = new Promise((ok) => {
        release = ok
      })
      let started
      const inFlight = new Promise((ok) => {
        started = ok
      })
      await page.route(
        '**/api/lab/ask',
        async (route) => {
          const response = await route.fetch()
          started()
          await held
          try {
            await route.fulfill({ response })
          } catch {
            /* client aborted */
          }
        },
        { times: 1 },
      )
      await go('cause')
      await inFlight
      const received = page.waitForResponse((r) => r.url().endsWith('/api/lab/cancel'))
      await go('stop-question')
      assert.equal((await received).status(), 200)
      await wait('.xp-turn:last-child .xp-message-error')
      release()
      await answer('现在车间状态如何？', /M01.*故障/)
      await has('.xp-turn:has(.xp-message-error)', /停止/)
      pass('追问已取消，晚到的响应不会覆盖后续解读')
      // Lose only the acknowledgment. The server has already accepted the unique request.
      await page.route(
        '**/api/runs',
        async (route) => {
          const result = await route.fetch()
          assert.ok(result.ok())
          await route.abort('failed')
        },
        { times: 1 },
      )
      await go('dispatch')
      await chosen('substitute')
      source = await run()
      assert.match(source, /^[a-f0-9]{32}$/)
      assert.equal(posts.filter((p) => p === '/api/runs').length, 1)
      await clock('10:00')
      await has('.ex-kpis', /5\s*\/\s*5.*90/)
      await has('.xp-status', /同机排队/)
      await has('.xp-guide', /T04/)
      await time(720, '12:00')
      await has(station('M01'), /T03.*0%/)
      await has(station('M02'), /T02.*0%/)
      await go('lens', 'parallel')
      await has('.xs-row', /T02.*T03/)
      await time(750, '12:30')
      await has('.xs-now', /12:30/)
      assert.equal(await text('[data-work=disrupted]'), '390')
      assert.equal(await text('[data-work=substitute]'), '420')
      await snap('paired')
      await go('station', 'M02')
      await wait('.xw-ledger')
      await has('[data-total=running]', /270/)
      await has('[data-change=running]', /多 30/)
      await snap('worktime')
      await go('usage')
      await wait('.xp-evidence')
      await has('.xp-turn:last-child', /270 分钟，比对照多 30 分钟/)
      pass('设备用时分解、状态互斥、两案加工时间与追问一致')
      await time(900, '15:00')
      await answer('现在车间状态如何？', /空闲/)
      await go('lens', 'delta')
      await has('.xd-row[data-id=J03]', /15:30.*13:30.*-120.*提前 30/)
      await click('.xd-row[data-id=J03]')
      await wait('.xl-chart.by-order')
      await has('.ex-chain', /T03.*T06/)
      await go('lens', 'machines')
      await go('snapshot')
      await go('track', 'right_shift')
      await has('.ex-kpis', /90/)
      await go('track', 'substitute')
      const golden = await audit()
      assert.equal(golden.execution.plan.T02.machine, 'M02')
      assert.equal(golden.execution.metrics.total_delay, 0)
      assert.equal(golden.baseline.T02.machine, 'M01')
      pass('从异常原位调度、双时钟、三个视图、跨完工时刻与复算导出')
      await click(block('T04'))
      await has('.xp-form', /已锁定/)
      await time(660, '11:00')
      await click(block('T05'))
      await has('.xp-form', /仿真中已开工/)
      await go('snapshot')
      await drag('T05', 0, 'M03', /不可改派/, true)
      assert.equal(await page.locator('.xp-option').count(), 0)
      await drag('T05', 0, 'M03', /不可改派/)
      await wait('.xp-option.bad')
      assert.equal(await page.locator('.xp-option.bad').count(), 3)
      assert.equal(await page.locator('[data-ex=keep]').count(), 0)
      assert.equal(await val('#ex-machine'), 'M03')
      await go('reset-move')
      await drag('T05', 1 / 6, null, /11:10.*冲突 T02/)
      await wait('.xp-checked')
      assert.equal(await val('#ex-start'), '11:10')
      await has('.xp-option.bad', /T02/)
      await has('.xp-option:has([data-id=gap])', /J05.*60/)
      await has('.xp-option:has([data-id=flow])', /J02.*10/)
      await wait('.xl-request')
      await snap('drag')
      await go('keep', 'flow')
      await chosen('trial')
      await has('.xp-log', /T05.*11:10/)
      await has('.ex-kpis', /J02.*10/)
      await snap('branch')
      const branch = await audit()
      assert.equal(branch.execution.orders.J02.delay, 10)
      assert.equal(branch.execution.plan.T05.start, 670)
      assert.equal(branch.execution.plan.T02.start, 730)
      assert.deepEqual(branch.baseline, golden.baseline)
      await go('undo')
      await chosen('substitute')
      await go('redo')
      await chosen('trial')
      await go('save')
      await page.fill('#ex-name', '让 T05 晚开 10 分钟')
      await click('#ex-name-form .primary')
      await wait('.ex-branch-caption:has-text("让 T05")')
      await page.reload()
      await chosen('trial')
      assert.equal((await audit()).execution.receipt, branch.execution.receipt)
      await go('undo')
      await chosen('substitute')
      await go('redo')
      await chosen('trial')
      await time(510, '08:30')
      await wait('[data-past-queue]:visible')
      await has('.xp-form', /回看中/)
      await go('snapshot')
      await go('toggle-branch')
      await has('[data-ex=toggle-branch]', /暂停/)
      await go('toggle-branch')
      await go('snapshot')
      pass('执行中锁定、真实拖动、取消拖动、资格检查、三类试排、撤销重做与刷新')
      await go('improve')
      await wait('.xp-evidence')
      await has('.xp-turn', /10 分钟变为 90 分钟/)
      await has('.xp-turn', /J03/)
      await snap('tradeoff')
      await go('suggestion')
      await chosen('trial')
      await wait('[data-ex=track][data-id=pinned]')
      const alternative = await audit()
      assert.equal(alternative.execution.plan.T05.start, 670)
      assert.equal(alternative.execution.orders.J03.delay, 90)
      assert.equal(alternative.execution.orders.J02.delay, 0)
      await go('track', 'substitute')
      await answer('如果 M01 在 12:00 恢复，禁止换机，重新算', /禁止换机/)
      await has('.xp-turn:last-child', /J03.*90 分钟/)
      await chosen('substitute')
      await answer('T05 晚开工十分钟会不会延误 J02？', /14:10/)
      await answer('那再晚一分钟呢？', /14:11/)
      await click('.xp-turn:last-child [data-ex=reply-move]')
      await wait('.xp-checked')
      assert.equal(await val('#ex-start'), '11:11')
      await go('reset-move')
      await page.fill('#ex-start', '25:00')
      await wait('.xp-invalid')
      await page.fill('#ex-start', '11:10')
      await page.fill('#ex-start', '11:11')
      await wait('.xp-checked:has-text("11:11")')
      await go('keep', 'gap')
      await chosen('trial')
      const late = await audit()
      assert.equal(late.execution.orders.J05.delay, 60)
      assert.equal(late.execution.plan.T02.start, 720)
      await go('track', 'right_shift')
      await page.selectOption('#ex-compare', 'nominal')
      await page.reload()
      await chosen('right_shift')
      await wait(ex('track', 'trial'))
      await wait(ex('track', 'pinned'))
      await go('exit')
      await act('execution-resume')
      await chosen('trial')
      assert.deepEqual((await audit()).execution, late.execution)
      pass('刷新后保留非当前草案、退出后继续、受限重算只读与回看说明')
      await go('exit')
      await wait('.validated')
      assert.equal(await run(), source)
      pass('保留人工指定重排、急单代价、跨轮相对时间、最新输入生效和空档试排')
      await click('.turn.current [data-act=project]')
      await page.selectOption('#sim-task', 'T05')
      await page.fill('#sim-number', '10')
      await click('#sim-continue[data-minutes="10"]:not(:disabled)')
      await chosen('trial')
      const project = await audit()
      assert.equal(project.execution.plan_sha256, branch.execution.plan_sha256)
      await go('exit')
      await act('recovery')
      await wait('#study-slider')
      await page.locator('#study-slider').fill('750')
      await click('#study-continue[data-end="750"]')
      await chosen('trial')
      const replanned = await audit()
      assert.equal(replanned.execution.events.find((e) => e.kind === 'fault').end, 750)
      await go('conditions')
      await page.fill('#ex-fault-0', '10:30')
      await page.uncheck('#ex-allow')
      await go('replan')
      await wait(ex('replanned', 'right_shift'))
      assert.equal(await page.locator(ex('replanned', 'substitute')).count(), 0)
      await go('replanned', 'right_shift')
      await wait('.ex-branch-caption:has-text("任务右移")')
      const temp = await audit()
      assert.equal(temp.execution.allow, false)
      assert.equal(temp.execution.events.find((e) => e.kind === 'fault').end, 630)
      assert.equal(temp.execution.metrics.total_delay, 0)
      await go('transfer')
      await go('carry')
      await wait('#query')
      assert.match(await val('#query'), /10:30/)
      assert.equal(await run(), source)
      assert.equal(posts.filter((p) => p === '/api/runs').length, 1)
      pass('开工推演摘要一致、恢复条件重算、禁换机与只填草稿')
      await click('nav [data-act=page][data-id=history]')
      await act('archive-lab')
      await click('[data-ex=load]:has-text("让 T05")')
      await wait('.ex-branch-caption:has-text("让 T05")')
      const archive = await audit()
      assert.deepEqual(archive.execution, branch.execution)
      await go('track', 'substitute')
      assert.deepEqual((await audit()).execution, golden.execution)
      assert.equal(await val('#ex-compare'), 'trial')
      assert.equal(await page.getAttribute('#ex-scrub', 'max'), '850')
      await page.selectOption('#ex-compare', 'disrupted')
      await go('wide')
      await wait('.ex-wide')
      await time(480, '08:00')
      await page.selectOption('#ex-speed', '1440')
      await go('pause-event')
      await go('toggle')
      await clock('15:30')
      await has('.ex-counts', /6\/6/)
      await go('wide')
      await go('exit')
      assert.match(await val('#query'), /10:30/)
      assert.equal(await run(), source)
      assert.deepEqual(errors, [])
      pass('从调度记录恢复分支、源记录完全相同、最高倍速到终点并保留对话草稿')
      const report = {
        browser: browser.version(),
        animations: process.env.DISPATCH_QA_ANIMATIONS === '1',
        ref: 'S2',
        offline: true,
        formalPosts: posts.filter((p) => p === '/api/runs').length,
        checks: results,
        errors,
      }
      writeFileSync(join(shots, folder, 'results.json'), JSON.stringify(report, null, 2) + '\n')
      console.log(folder)
    } catch (e) {
      await shot(folder + '/failed', true)
      console.error(
        folder,
        results.length,
        await page.locator('#notification').textContent(),
        (await page.locator('body').innerText()).slice(-1000),
      )
      throw e
    }
  },
  folder,
  { offline: true },
)
