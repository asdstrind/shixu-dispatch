import { createRequire } from 'node:module'
import { spawnSync } from 'node:child_process'
import { existsSync, mkdirSync } from 'node:fs'
import { join, resolve } from 'node:path'
const root = resolve(import.meta.dirname, '..')
const require = createRequire(import.meta.url)
const pw = require('playwright-core')
export const shots = join(root, 'tmp', 'dispatch-ui')
mkdirSync(shots, { recursive: true })
process.env.TMP = process.env.TEMP = shots
export const port = Number(process.env.DISPATCH_QA_PORT || 38439)
export const address = 'http://127.0.0.1:' + port
const portable = join(root, 'runtime', 'python-x64', 'python.exe')
const python = existsSync(portable) ? portable : 'python'
export function cli(action, instance = 'browser', args = []) {
  const result = spawnSync(
    python,
    [
      '-I',
      '-B',
      '-S',
      '-X',
      'utf8',
      'dispatch.py',
      action,
      ...args,
      '--instance',
      instance,
      '--port',
      String(port),
    ],
    { encoding: 'utf8', cwd: root, windowsHide: true },
  )
  if (result.status !== 0) throw Error(action + ' failed ' + result.stderr)
  return result.stdout.trim()
}
export async function browserSession(fn, instance = 'browser', { offline = false } = {}) {
  const errors = []
  const state = JSON.parse(cli('status', instance))
  if (state.ok || state.occupied) throw Error('Choose an unused DISPATCH_QA_PORT')
  cli('start', instance, offline ? ['--offline'] : [])
  let browser
  try {
    browser = await pw.chromium.launch({
      channel: process.env.DISPATCH_QA_BROWSER || 'chrome',
      headless: true,
    })
    const page = await browser.newPage({
      viewport: { width: 1440, height: 940 },
      acceptDownloads: true,
      reducedMotion: process.env.DISPATCH_QA_ANIMATIONS === '1' ? 'no-preference' : 'reduce',
      locale: 'zh-CN',
    })
    page.setDefaultTimeout(8000)
    page.on('pageerror', (e) => {
      errors.push(String(e))
      console.error(String(e))
    })
    page.on('response', (r) => {
      if (r.status() >= 500) errors.push(String(r.status()) + ' ' + r.url())
    })
    const shot = (name, fullPage = false) =>
      page.screenshot({ path: join(shots, name + '.png'), fullPage, animations: 'disabled' })
    const click = (s) => page.locator(s).first().click()
    const wait = (s) => page.locator(s).first().waitFor({ state: 'visible' })
    await page.goto(address)
    await wait('#board')
    await fn({ page, shot, click, wait, errors, instance, browser })
    if (errors.length) throw Error(errors.join('\n'))
  } finally {
    await browser?.close()
    cli('stop', instance)
  }
}
