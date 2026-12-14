import { notice } from './vault.js'

const id = () => crypto.randomUUID().replaceAll('-', '')
const validId = (text) => typeof text === 'string' && /^[a-f0-9]{32}$/.test(text)
const validSecret = (s) => typeof s === 'string' && /^[\x21-\x7e]{8,4096}$/.test(s)
const bytesLimit = 2000000

function checkedURL(value) {
  let url
  try {
    url = new URL(value)
  } catch {
    throw notice('请核对 HTTPS Base URL。')
  }
  if (
    url.protocol !== 'https:' ||
    url.username ||
    url.password ||
    url.hash ||
    url.search ||
    url.origin === self.location.origin ||
    !url.hostname ||
    url.port === '0' ||
    /(?:^|\/)\.{1,2}(?:$|\/)|[\\%?#@]/.test(value)
  ) {
    throw notice('模型服务须为独立 HTTPS 地址，不能包含凭证、转义字符或查询参数。')
  }
  return url.href.replace(/\/+$/, '')
}

// The canonical base URL, protocol and key always change in the same transaction.
// The engine can request just an operation on an existing revision, never an arbitrary URL.
export class Providers {
  #config = { active: '', profiles: [] }
  #vault
  #validate
  #busy = false
  #requests = new Set()

  constructor(vault, validate) {
    this.#vault = vault
    this.#validate = validate
  }

  get ready() {
    return this.#config.profiles.length > 0
  }
  get inFlight() {
    return this.#requests.size > 0
  }

  #clean(profile) {
    const checked = JSON.parse(this.#validate(JSON.stringify(profile)))
    if (checked.error) throw notice(checked.error)
    checked.url = checkedURL(checked.url)
    return checked
  }

  #check(config) {
    if (
      !config ||
      !Array.isArray(config.profiles) ||
      config.profiles.length > 32 ||
      !config.profiles.some((p) => p.id === config.active)
    )
      throw notice('本机连接记录异常，请重新建立连接。')
    const seen = new Set()
    const profiles = config.profiles.map(({ id, revision, secret, ...raw }) => {
      if (!validId(id) || !validId(revision) || !validSecret(secret) || seen.has(id)) {
        throw notice('本地连接信息不完整。请重新填写密钥。')
      }
      seen.add(id)
      const p = this.#clean(raw)
      if (config.profiles.some((x) => JSON.stringify(p).includes(x.secret)))
        throw notice('密钥只能填在密钥栏。')
      return { ...p, id, revision, secret }
    })
    return { active: config.active, profiles }
  }

  load(config) {
    this.#config = this.#check(config)
  }

  view() {
    return {
      active: this.#config.active,
      offline: false,
      profiles: this.#config.profiles.map(({ secret, ...p }) => ({ ...p, builtin: false, has_key: true })),
    }
  }

  includesSecret(text) {
    return typeof text === 'string' && this.#config.profiles.some((p) => text.includes(p.secret))
  }

  async change(data, first = false) {
    if (this.#busy || this.inFlight) throw notice('正在保存或请求模型，请稍后再修改连接。')
    this.#busy = true
    try {
      const profiles = this.#config.profiles.slice()
      const index = profiles.findIndex((p) => p.id === data.id)
      const previous = profiles[index]
      if (
        first !== !this.ready ||
        (data.id && !previous) ||
        (previous && data.revision !== previous.revision)
      ) {
        throw notice('连接已经改变，请刷新后重新确认。')
      }
      let active = this.#config.active
      if (data.action === 'delete' && previous) {
        profiles.splice(index, 1)
        if (active === previous.id) active = profiles[0]?.id || ''
      } else if (data.action === 'select' && previous) {
        active = previous.id
      } else if (data.action === 'save') {
        const p = this.#clean(data.profile)
        if (this.includesSecret(JSON.stringify(p)))
          throw notice('请勿在连接名称、模型或地址中填写已保存的密钥。')
        if (previous && !data.secret && (previous.url !== p.url || previous.protocol !== p.protocol)) {
          throw notice('服务地址或协议已更改，请重新填写适用于此地址的 API 密钥。')
        }
        const secret = data.secret || previous?.secret
        if (!validSecret(secret)) throw notice('请输入有效的 API 密钥，至少 8 位，不含空白。')
        if (data.clear_key) throw notice('如需清除密钥，请删除对应连接。')
        active = previous?.id || id()
        const item = { ...p, id: active, revision: id(), secret }
        if (previous) profiles[index] = item
        else profiles.push(item)
      } else {
        throw notice('未识别的连接操作。')
      }
      const next = { profiles, active }
      if (profiles.length > 0) {
        const verified = this.#check(next)
        if (first) {
          if (data.policy === 'passphrase' && data.passphrase === data.secret)
            throw notice('本地口令须与密钥不同。')
          await this.#vault.prepare(data.policy, data.passphrase)
        }
        await this.#vault.commit(verified)
        this.#config = verified
      } else {
        await this.forget(false)
      }
      return this.view()
    } finally {
      this.#busy = false
    }
  }

  async forget(all) {
    for (const request of this.#requests) request.abort()
    await this.#vault.forget(all)
    this.#config = { active: '', profiles: [] }
  }

  async request(key, version, operation, payload, timeout, stopped) {
    const p = this.#config.profiles.find((row) => row.id === key && row.revision === version)
    if (
      !p ||
      this.#busy ||
      !(p.protocol === 'anthropic'
        ? operation === '/messages'
        : ['/chat/completions', '/embeddings'].includes(operation))
    )
      return { error: 'changed' }
    if (this.includesSecret(payload)) return { error: 'secret' }
    if (stopped()) return { error: 'cancel' }
    const controller = new AbortController()
    this.#requests.add(controller)
    let reason = 'cancel'
    const timer = setTimeout(
      () => {
        reason = 'timeout'
        controller.abort()
      },
      Math.min(180, timeout) * 1000,
    )
    const check = setInterval(() => {
      if (stopped()) controller.abort()
    }, 75)
    try {
      const headers = { 'Content-Type': 'application/json', Accept: 'application/json, text/event-stream' }
      if (p.protocol === 'anthropic') {
        headers['anthropic-version'] = '2023-06-01'
        headers['anthropic-dangerous-direct-browser-access'] = 'true'
        headers['x-api-key'] = p.secret
      } else headers.Authorization = 'Bearer ' + p.secret
      const response = await fetch(checkedURL(p.url) + operation, {
        method: 'POST',
        mode: 'cors',
        redirect: 'error',
        credentials: 'omit',
        referrerPolicy: 'no-referrer',
        cache: 'no-store',
        headers,
        body: payload,
        signal: controller.signal,
      })
      if (!response.ok) {
        await response.body?.cancel()
        return { status: response.status }
      }
      const reader = response.body.getReader()
      const decoder = new TextDecoder('utf-8', { fatal: true })
      let size = 0,
        text = ''
      while (true) {
        const { done, value } = await reader.read()
        if (done) break
        size += value.length
        if (size > bytesLimit) {
          await reader.cancel()
          return { error: 'oversize' }
        }
        text += decoder.decode(value, { stream: true })
      }
      text += decoder.decode()
      if (this.includesSecret(text)) return { error: 'secret' }
      if (stopped()) return { error: 'cancel' }
      return { status: response.status, type: response.headers.get('Content-Type') || '', text }
    } catch {
      return { error: controller.signal.aborted ? reason : 'network' }
    } finally {
      this.#requests.delete(controller)
      clearInterval(check)
      clearTimeout(timer)
    }
  }
}
