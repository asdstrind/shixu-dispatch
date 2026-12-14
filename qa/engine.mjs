// Check the exact generated Python payload in the same WebAssembly runtime shipped to Pages.
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { join, resolve, sep } from 'node:path'
import { loadPyodide } from '../browser/node_modules/pyodide/pyodide.mjs'

const root = resolve(import.meta.dirname, '..')
const pathFromSite = (...parts) => join(root, 'site', ...parts)
const html = readFileSync(pathFromSite('index.html'), 'utf8')
const folder = html.match(/src="\.\/(app-[a-f0-9]{16})\/start\.js"/)?.[1]
assert(folder)
const py = await loadPyodide({ indexURL: pathFromSite('runtime-314.0.8') + sep })
let calls = 0
py.registerJsModule('shixu_host', {
  provider_request: async () => {
    calls++
    throw Error('unexpected network call')
  },
})
py.unpackArchive(new Uint8Array(readFileSync(pathFromSite(folder, 'engine.zip'))), 'zip', {
  extractDir: '/shixu',
})
py.runPython("import sys;sys.path.insert(0, '/shixu');import web_runtime as app;app.start_workspace()")
const engine = py.globals.get('app')
async function api(path, data) {
  const result = JSON.parse(
    await engine.dispatch(
      JSON.stringify({
        path: '/api/' + path,
        method: data ? 'POST' : 'GET',
        body: JSON.stringify(data),
      }),
    ),
  )
  assert.equal(result.status, 200, path + ' ' + (result.value.error || ''))
  if (result.job) assert(await engine.run_job(result.job))
  return result.value
}
const boot = await api('bootstrap')
assert.equal(boot.catalog.length, 12)
assert.equal(boot.documents, 38)
assert.deepEqual(boot.connections.profiles, [])
const guide = await api('lab/guide')
assert.equal(guide.recommended, 'substitute')
assert.deepEqual(
  guide.steps.map((s) => s.answer.action),
  ['cause', 'move', 'improve'],
)
const expected = JSON.parse(readFileSync(join(root, 'qa', 'expected.json'), 'utf8'))
assert.equal(Object.keys(expected).length, 8)
for (const [ref, [strategy, hashes]] of Object.entries(expected)) {
  const s = boot.catalog.find((x) => x.ref === ref)
  const { id } = await api('runs', {
    text: s.description + s.instruction,
    mode: 'offline',
    ref,
    request_id: randomUUID(),
  })
  const r = await api('runs/' + id)
  assert.equal(r.status, 'done')
  assert.equal(r.result.recommended, strategy)
  assert.match(id, /^[0-9a-f]{32}$/)
  py.globals.set('run_id', id)
  const computed = JSON.parse(
    py.runPython(
      "app.dump({k:app.jobs.sha([v['plan'],v['metrics'],v['orders']]) for k,v in app.service.jobs.get(run_id)['result']['candidates'].items()})",
    ),
  )
  assert.deepEqual(computed, hashes)
  assert.equal((await api('runs/' + id + '/verify', {})).valid, true)
  console.log('Verified', ref, strategy)
}
const backup = await api('backup', {})
assert.equal(backup.runs, 8)
assert.equal(backup.attachment.mime, 'application/zip')
assert.equal(calls, 0)
console.log('Passed 8 scenarios, 12 snapshots, 38 notes, S2 guide, export and zero model calls.')
