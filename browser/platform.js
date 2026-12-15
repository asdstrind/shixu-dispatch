// Same import surface as the desktop loopback adapter. The /api path is only
// a message label here. It must never become an HTTP request to the Pages host.
export const web = true
let worker,
  sequence = 0,
  route,
  errorText = ''
const pending = new Map()

export const device = {
  defaults: Object.freeze({
    name: '阿里云百炼 · 北京',
    protocol: 'openai',
    url: 'https://dashscope.aliyuncs.com/compatible-mode/v1',
    model: 'qwen3.7-flash',
    embedding: 'text-embedding-v4',
    stream: true,
    output: 'auto',
    timeout: 60,
    retries: 0,
  }),
  policy: 'device',
  storage: true,
  get persistent() {
    return this.policy !== 'session'
  },
  get notice() {
    const how =
      this.policy === 'passphrase'
        ? '密钥以本地口令加密保存。'
        : this.persistent
          ? '密钥由当前浏览器加密保存。'
          : '密钥只在本页使用。'
    return (
      how +
      '仅直连你选定的 HTTPS 服务。更换服务地址或协议须重新填写密钥。请使用限额密钥，向量检索也会发送规则与检索词。'
    )
  },
  clearTab() {
    try {
      for (let i = sessionStorage.length - 1; i >= 0; i--) {
        const k = sessionStorage.key(i)
        if (k?.startsWith('shixu-v5/')) sessionStorage.removeItem(k)
      }
    } catch {
      /* storage disabled */
    }
  },
  lock() {
    this.clearTab()
    worker?.terminate()
    location.replace(location.pathname)
  },
  async forget(all = false) {
    if (
      !confirm(
        all
          ? '清除此浏览器中时序的全部连接、历史和已保存分支？建议先下载备份。'
          : '清除此浏览器中时序的全部连接、地址和模型密钥？保留已保存的调度记录和分支。',
      )
    )
      return
    try {
      const result = await send({ kind: 'forget', all })
      if (result.status !== 200) throw Error(result.value.error)
      device.lock()
    } catch (err) {
      alert(err.message)
    }
  },
}

export function startWorker(callback) {
  route = callback
  worker = new Worker(new URL('./worker.js', import.meta.url), { type: 'module', name: 'shixu-device' })
  const shutdown = () => {
    const message = '本机计算进程已停止，请刷新工作台。'
    errorText = message
    for (const { reject } of pending.values()) reject(Error(message))
    pending.clear()
    route({ kind: 'failure', message })
  }
  worker.onerror = shutdown
  worker.onmessageerror = shutdown
  worker.onmessage = ({ data: m }) => {
    if (m.kind === 'reply') {
      const task = pending.get(m.id)
      pending.delete(m.id)
      if (task) task.resolve(m)
      return
    }
    if ('storage' in m) device.storage = m.storage
    if (m.policy) device.policy = m.policy
    if (m.kind === 'reset') return device.lock()
    route(m)
  }
  addEventListener('pagehide', () => worker.terminate(), { once: true })
  addEventListener('pageshow', (e) => {
    if (e.persisted) location.reload()
  })
}
export function wipe(all) {
  worker.postMessage({ kind: 'wipe', all })
}

export function send(payload, signal) {
  return new Promise((resolve, reject) => {
    if (errorText) return reject(Error(errorText))
    const id = ++sequence
    const abort = () => {
      pending.delete(id)
      reject(new DOMException('Aborted', 'AbortError'))
    }
    if (signal?.aborted) return abort()
    signal?.addEventListener('abort', abort, { once: true })
    pending.set(id, {
      resolve(m) {
        signal?.removeEventListener('abort', abort)
        resolve(m)
      },
      reject,
    })
    worker.postMessage({ id, ...payload })
  })
}

function bytes(file) {
  const decoded = atob(file)
  const out = new Uint8Array(decoded.length)
  for (let i = 0; i < decoded.length; i++) out[i] = decoded.charCodeAt(i)
  return out
}

export async function exchange(path, options = {}) {
  if (!path.startsWith('/api/')) throw Error('本地操作路径无效')
  const { status, value } = await send(
    { kind: 'api', path, method: options.method || 'GET', body: options.body },
    options.signal,
  )
  if (value?.attachment && path === '/api/backup') {
    const { file, mime, name } = value.attachment
    const url = URL.createObjectURL(new Blob([bytes(file)], { type: mime }))
    const link = document.createElement('a')
    link.href = url
    link.download = name
    link.click()
    setTimeout(() => URL.revokeObjectURL(url), 10000)
    delete value.attachment
  }
  if (value?.file && value?.mime)
    return new Response(bytes(value.file), { status, headers: { 'Content-Type': value.mime } })
  return new Response(JSON.stringify(value) + '\n', { status, headers: { 'Content-Type': 'application/json' } })
}
