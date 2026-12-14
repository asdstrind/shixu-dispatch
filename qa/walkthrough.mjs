// Demonstrate recorded evidence without issuing a model call or changing a production record.
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { mkdirSync, writeFileSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { browserSession, shots, address, cli } from './browser-kit.mjs'

const name = 'guided-' + randomUUID().slice(0, 8)
const dir = join(shots, name)
mkdirSync(dir, { recursive: true })
await browserSession(
  async ({ page, click, wait, errors, shot, browser }) => {
    const pass = [],
      calls = []
    const select = (cmd, id) => '[data-ex="' + cmd + '"]' + (id == null ? '' : '[data-id="' + id + '"]')
    const go = (cmd, id) => click(select(cmd, id))
    const body = async (selector) => (await page.locator(selector).first().innerText()).replace(/\s+/g, ' ')
    const screenshot = async (id) => {
      await page.locator('#notification.show').waitFor({ state: 'hidden' })
      await shot(name + '/' + id)
    }
    const choose = async (i) => {
      await go('tour', i)
      await wait(select('tour', i) + '[aria-pressed=true]')
    }
    const desk = async () => {
      await click('nav [data-id=history]')
      await wait('.xg-card')
    }
    page.on('request', (req) => {
      const url = new URL(req.url())
      if (req.method() === 'POST' || url.pathname === '/api/lab/guide' || url.origin !== address)
        calls.push(url.origin === address ? url.pathname : 'external')
    })
    try {
      console.log(name)
      await screenshot('home')
      await click('.welcome [data-act=walkthrough]')
      await wait('.xg-route')
      await wait('.xp-evidence')
      assert.match(await body('.ex-scene'), /S2/)
      assert.equal(await body('[data-ex-clock]'), '13:00')
      assert.equal(await page.inputValue('#ex-model'), 'offline')
      assert.match(await body('.xp-model'), /实测回放.*qwen/)
      assert.match(await body('.xp-turn'), /T06 受阻.*等待前序 T03.*须先完成同机任务 T02.*M01 故障/)
      assert.match(await body('.ex-kpis'), /90/)
      await screenshot('blocked')
      await click('.xp-evidence summary')
      assert.match(await body('.xp-evidence'), /实测一致.*本次回放未发出模型请求/)
      const reportDownload = page.waitForEvent('download')
      await go('answer-export')
      const saved = JSON.parse(readFileSync(await (await reportDownload).path(), 'utf8'))
      assert.equal(saved.question.focus, 'T06')
      assert.equal(saved.answer.model.mode, 'replay')
      assert.equal(saved.execution.receipt, saved.answer.receipt)
      assert.equal(saved.comparison.receipt, saved.answer.reference)
      assert.equal(saved.comparison.metrics.total_delay, 0)
      assert.equal(saved.execution.metrics.total_delay, 90)
      assert.equal(saved.answer.model.requests, 0)
      assert.ok(saved.replay.questions_digest)
      await click('.xp-evidence summary')
      await choose(1)
      assert.equal(await body('[data-ex-clock]'), '10:00')
      assert.match(await body('.xp-turn'), /T05.*J05.*60 分钟.*J02.*10 分钟/)
      await page.reload()
      await wait(select('tour', 1) + '[aria-pressed=true]')
      await go('reply-move')
      await wait('.xp-checked')
      assert.equal(await page.inputValue('#ex-start'), '11:10')
      await go('keep', 'flow')
      await wait('.ex-branch-caption')
      await choose(2)
      assert.match(await body('.xp-turn'), /J02.*J03.*总延期从 10 分钟变为 90 分钟/)
      await screenshot('tradeoff')
      await go('suggestion')
      await wait(select('track', 'trial') + '[aria-pressed=true]')
      assert.match(await body('.ex-kpis'), /90.*J03/)
      await go('lens', 'parallel')
      await page.locator('#ex-scrub').fill('750')
      await screenshot('pair')
      await go('save')
      await page.fill('#ex-name', 'S2 手动指定 · 优先保急单')
      await click('#ex-name-form .primary')
      await wait('.ex-branch-caption:has-text("优先保急单")')
      await go('exit')
      await wait('.run-prompt')
      assert.equal(await page.locator('[data-act=execution-resume]').count(), 0)
      assert.equal(await page.getAttribute('#main', 'data-run'), '')
      pass.push('入口与三处记录复算、追问到甘特图、刷新、独立分支实操，无调度记录写入')
      await desk()
      await wait('.xg-card')
      await screenshot('history')
      await click('.xg-card')
      await wait('.xg-route')
      await page.setViewportSize({ width: 390, height: 844 })
      await screenshot('narrow')
      await choose(2)
      await click('[data-act=mobile-chat]')
      await wait('.xp-turn')
      await screenshot('narrow-explanation')
      await page.setViewportSize({ width: 1440, height: 940 })
      await go('exit')
      await wait('.validated, .run-prompt')
      assert.equal(calls.filter((c) => c === '/api/runs' || c === 'external').length, 0)
      pass.push('历史跳转、窄屏调整与追问、实测和正式对话隔离')
      await click('[data-act=system]')
      await click('[data-act=backup]')
      await wait('#backup-result:has-text("已备份")')
      const note = await body('#backup-result')
      assert.match(note, /1 个沙盘分支/)
      const backup = note.match(/dispatch-[\w-]+\.zip/)[0]
      cli('stop', name)
      const report = JSON.parse(cli('restore', name, [backup]))
      assert.equal(report.branches, 1)
      assert.equal(report.runs, 0)
      assert.equal(report.branch_errors, 0)
      cli('start', name, ['--offline'])
      await page.goto(address)
      await wait('#board')
      await desk()
      await click('[data-act=archive-lab]')
      await click('.xr-entry:has-text("优先保急单")')
      await wait('.ex-branch-caption:has-text("优先保急单")')
      assert.match(await body('.ex-kpis'), /90.*J03/)
      assert.equal(await page.locator('.xg-route').count(), 0)
      pass.push('从历史界面备份，停止后恢复并重启，单独加载演示创建的分支')
      assert.deepEqual(errors, [])
      writeFileSync(
        join(dir, 'result.json'),
        JSON.stringify({ browser: browser.version(), pass, requests: calls, errors }, null, 2) + '\n',
      )
      console.log(pass)
    } catch (e) {
      await shot(name + '/failure', true)
      console.error((await body('body')).slice(-730))
      throw e
    }
  },
  name,
  { offline: true },
)
