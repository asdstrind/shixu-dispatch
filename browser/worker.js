import { Vault, workspaceLock, notice } from './vault.js'
import { Providers } from './providers.js'

const vault = new Vault()
const progress = (step, label) => postMessage({ kind: 'progress', step, label })
const report = (message, recover = false) => postMessage({ kind: 'failure', message, recover })
const allowed = /^(history\.sqlite3|sandbox\/[a-f0-9]{64}\.json)$/
const data = '/shixu/runtime/dispatch/'
let fs,
  host,
  providers,
  booted = false,
  connected = false,
  closing = false
let saving = Promise.resolve()
let accessData = false
let working = 0
let durable = true

// Wait for the prior write even when two model jobs happen to finish together.
function persist() {
  if (!vault.storage || vault.mode === 'session') return Promise.resolve()
  const next = saving.then(async () => {
    const snapshot = {}
    for (const path of JSON.parse(host.workspace_files())) {
      if (!allowed.test(path)) throw notice('运行库清单校验失败。')
      snapshot[path] = fs.readFile(data + path)
    }
    await vault.saveHistory(snapshot)
    durable = true
  })
  saving = next.catch(() => {
    durable = false
    postMessage({ kind: 'warning', message: '本地空间不足或写入失败。请趁页面仍打开时下载历史备份。' })
  })
  return next
}

function syncConfig() {
  host.configure(JSON.stringify(providers.view()))
}

function state() {
  return { policy: vault.mode, storage: vault.storage }
}

async function enter() {
  const workspace = vault.mode === 'session' ? null : await vault.history()
  for (const [name, buf] of Object.entries(workspace || {})) {
    if (!allowed.test(name) || !(buf instanceof Uint8Array)) throw notice('本地运行库格式异常。')
    fs.writeFile(data + name, buf)
  }
  const recovered = host.start_workspace()
  if (recovered) await persist()
  syncConfig()
  connected = true
  postMessage({ kind: 'ready', ...state() })
}

async function calculate(key) {
  working++
  try {
    const ok = await host.run_job(key)
    if (!ok) throw Error()
    await persist()
  } catch {
    postMessage({ kind: 'warning', message: '运行记录未能保存。请检查存储空间，并在关闭前下载备份。' })
  } finally {
    working--
  }
}

async function rpc(msg) {
  if (!booted || closing) throw notice('工作台还未就绪。')
  if (msg.kind === 'forget') {
    if (working || providers.inFlight || (!durable && !msg.all)) {
      throw notice('当前有未结束的计算或尚未保存的记录，请先停止分析并备份。')
    }
    closing = true
    try {
      await saving
      await providers.forget(!!msg.all)
    } catch (e) {
      closing = false
      throw e
    }
    connected = false
    return { status: 200, value: { ok: true } }
  }
  if (msg.kind === 'unlock' && vault.locked) {
    providers.load(await vault.unlock(msg.passphrase))
    await enter()
    return { status: 200, value: { ok: true } }
  }
  if (msg.kind === 'setup' && !connected && !vault.locked) {
    await providers.change(msg.setup, true)
    await enter()
    return { status: 200, value: { ok: true } }
  }
  if (!connected || msg.kind !== 'api') throw notice('请先完成当前设备的连接设置。')
  const { path, method, body } = msg
  if (path === '/api/connections' && method === 'POST') {
    if (working) throw notice('分析中暂不能切换连接，请先等待完成或取消。')
    const value = await providers.change(JSON.parse(body))
    syncConfig()
    if (!value.profiles.length) connected = false
    return { status: 200, value }
  }
  if (providers.includesSecret(path) || providers.includesSecret(body))
    throw notice('请勿将密钥粘贴在问题、名称或其他输入框中。')
  const result = JSON.parse(await host.dispatch(JSON.stringify({ path, method, body })))
  const job = result.job
  if (job) {
    // A request id must be recorded before any potentially billable model work.
    try {
      await persist()
    } catch {
      await host.dispatch(JSON.stringify({ method: 'POST', path: '/api/runs/' + job + '/cancel', body: '{}' }))
      void calculate(job)
      throw notice('调度请求无法持久化，已停止调用模型。请在本地备份后释放空间。')
    }
    void calculate(job)
  } else if (path === '/api/lab/save' && result.status === 200) {
    await persist()
  }
  if (path.includes('/stream?') && result.value?.status !== 'running') await saving
  return result
}

self.onmessage = ({ data: msg }) => {
  if (msg.kind === 'wipe' && !connected && !booted) {
    vault
      .forget(!!msg.all)
      .then(() => postMessage({ kind: 'reset' }))
      .catch(() => report('清除失败，请检查浏览器权限。'))
    return
  }
  rpc(msg)
    .then((reply) => postMessage({ kind: 'reply', id: msg.id, ...reply }))
    .catch((error) => {
      postMessage({
        kind: 'reply',
        id: msg.id,
        status: 400,
        value: { error: error?.publicMessage || '操作未能完成，请检查本机运行环境。' },
      })
    })
}

async function verifiedArchive() {
  const response = await fetch(new URL('engine.zip', import.meta.url), {
    credentials: 'omit',
    referrerPolicy: 'no-referrer',
  })
  if (!response.ok) throw Error()
  const bytes = new Uint8Array(await response.arrayBuffer())
  const hash = Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', bytes)), (n) =>
    n.toString(16).padStart(2, '0'),
  ).join('')
  if (hash !== '__ENGINE_HASH__') throw notice('引擎版本与校验清单不符，请刷新后重试。')
  return bytes
}

async function launch() {
  progress(1, '检查本机存储')
  accessData = true
  const saved = await vault.open()
  accessData = false
  if (vault.locked) postMessage({ kind: 'unlock', ...state() })
  else if (!saved) postMessage({ kind: 'first', ...state() })
  else postMessage({ kind: 'resume', ...state() })
  progress(2, '载入本地调度引擎')
  const runtime = new URL('../runtime-314.0.8/', import.meta.url)
  const [{ loadPyodide }, bytes] = await Promise.all([
    import(new URL('pyodide.mjs', runtime).href),
    verifiedArchive(),
  ])
  const py = await loadPyodide({ indexURL: runtime.href, stdout: () => {}, stderr: () => {} })
  progress(3, '核对设备、工序与交期')
  py.registerJsModule('shixu_host', {
    provider_request: async (...args) => JSON.stringify(await providers.request(...args)),
  })
  py.unpackArchive(bytes, 'zip', { extractDir: '/shixu' })
  fs = py.FS
  fs.mkdirTree(data + 'sandbox')
  py.runPython("import sys\nsys.path.insert(0, '/shixu')\nimport web_runtime as host")
  host = py.globals.get('host')
  providers = new Providers(vault, (raw) => host.check_profile(raw))
  accessData = true
  if (saved) providers.load(saved)
  booted = true
  progress(4, '工作台已就绪')
  if (providers.ready) await enter()
  else postMessage({ kind: 'available' })
}

async function boot() {
  try {
    await launch()
  } catch (error) {
    booted = false
    report(
      error?.publicMessage ||
        (accessData
          ? '本地工作区未能读取，请刷新重试。'
          : '调度引擎加载失败，请确认网络和 WebAssembly 支持后重试。'),
      accessData,
    )
  }
}

// One writer per browser profile. A second tab can wait without creating or
// overwriting its own snapshot of the same history.
if (navigator.locks) {
  const own = async () => {
    await boot()
    await new Promise(() => {})
  }
  navigator.locks
    .request(workspaceLock, { ifAvailable: true }, async (lock) => {
      if (lock) return own()
      postMessage({ kind: 'waiting' })
      return navigator.locks.request(workspaceLock, own)
    })
    .catch(() => report('此浏览器无法锁定本地数据，请使用新版 Chrome 或 Edge。'))
} else report('此浏览器缺少 Web Locks。请使用支持 HTTPS 与 Web Locks 的新版浏览器。')
