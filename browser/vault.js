// This module runs only inside the dedicated worker. No provider secret is
// passed to Python, serialized into a schedule, or available to an HTTP route.
const utf8 = new TextEncoder()
const scope = new URL('../', self.location.href).href
const name = 'shixu-device-v1:' + scope
const additionalData = utf8.encode('shixu/credentials/1/' + scope)

function notice(message) {
  return Object.assign(new Error(message), { publicMessage: message })
}

async function derive(passphrase, salt) {
  const seed = await crypto.subtle.importKey('raw', utf8.encode(passphrase), 'PBKDF2', false, ['deriveKey'])
  return crypto.subtle.deriveKey(
    { name: 'PBKDF2', hash: 'SHA-256', iterations: 600000, salt },
    seed,
    { name: 'AES-GCM', length: 256 },
    false,
    ['encrypt', 'decrypt'],
  )
}

export class Vault {
  #db
  #key
  #salt
  #sealed
  mode = 'device'

  get storage() {
    return !!this.#db
  }
  get locked() {
    return this.#sealed?.mode === 'passphrase' && !this.#key
  }

  async open() {
    try {
      this.#db = await new Promise((resolve, reject) => {
        const req = indexedDB.open(name, 1)
        req.onupgradeneeded = () => req.result.createObjectStore('local')
        req.onblocked = req.onerror = () => reject(new Error('storage'))
        req.onsuccess = () => resolve(req.result)
      })
    } catch {
      this.mode = 'session'
      return null
    }
    this.#sealed = await this.#transaction('readonly', (s) => s.get('vault'))
    if (!this.#sealed) return null
    this.mode = this.#sealed.mode
    if (this.locked) return null
    if (this.mode !== 'device') throw notice('本地密钥记录格式不正确。可以清除密钥后重新连接。')
    return this.unlock('')
  }

  #transaction(mode, operation) {
    return new Promise((resolve, reject) => {
      const tx = this.#db.transaction('local', mode)
      const req = operation(tx.objectStore('local'))
      tx.oncomplete = () => resolve(req?.result)
      tx.onabort = tx.onerror = () => reject(notice('本地保存未完成，请检查浏览器存储权限和剩余空间。'))
    })
  }

  async unlock(passphrase) {
    const data = this.#sealed
    try {
      if (data.v !== 1 || !(data.iv instanceof Uint8Array) || data.iv.length !== 12) throw Error()
      const key = data.mode === 'passphrase' ? await derive(passphrase, data.salt) : data.key
      if (key.extractable || key.algorithm.name !== 'AES-GCM') throw Error()
      const plain = await crypto.subtle.decrypt(
        { name: 'AES-GCM', iv: data.iv, additionalData },
        key,
        data.cipher,
      )
      const doc = JSON.parse(new TextDecoder().decode(plain))
      this.#key = key
      this.#salt = data.salt
      return doc
    } catch {
      throw notice(
        data?.mode === 'passphrase'
          ? '口令不正确或密钥记录已损坏，请重试。'
          : '无法解开本机连接。请清除密钥后重新填写。',
      )
    }
  }

  async prepare(mode, passphrase) {
    if (!['device', 'passphrase', 'session'].includes(mode)) throw notice('请选择密钥保存方式。')
    if (mode !== 'session' && !this.storage) throw notice('当前浏览器不允许保存，请选择仅本次使用。')
    if (
      mode === 'passphrase' &&
      (typeof passphrase !== 'string' || passphrase.trim().length < 8 || passphrase.length > 256)
    ) {
      throw notice('请设置至少 8 位的本地口令，建议使用独立的长口令。')
    }
    this.mode = mode
    this.#salt = mode === 'passphrase' ? crypto.getRandomValues(new Uint8Array(16)) : null
    this.#key =
      mode === 'session'
        ? null
        : this.#salt
          ? await derive(passphrase, this.#salt)
          : await crypto.subtle.generateKey({ name: 'AES-GCM', length: 256 }, false, ['encrypt', 'decrypt'])
  }

  async commit(document) {
    if (this.mode === 'session') return
    const iv = crypto.getRandomValues(new Uint8Array(12))
    const cipher = await crypto.subtle.encrypt(
      { name: 'AES-GCM', iv, additionalData },
      this.#key,
      utf8.encode(JSON.stringify(document)),
    )
    const sealed = { v: 1, mode: this.mode, iv, cipher }
    if (this.mode === 'passphrase') sealed.salt = this.#salt
    else sealed.key = this.#key
    await this.#transaction('readwrite', (s) => s.put(sealed, 'vault'))
    this.#sealed = sealed
  }

  async forget(all) {
    if (this.#db) await this.#transaction('readwrite', (s) => (all ? s.clear() : s.delete('vault')))
    this.#key = this.#salt = this.#sealed = null
  }

  async history() {
    if (!this.#db) return null
    return this.#transaction('readonly', (s) => s.get('workspace'))
  }

  async saveHistory(files) {
    if (!this.#db) return
    await this.#transaction('readwrite', (s) => s.put(files, 'workspace'))
  }
}

export const workspaceLock = name + '/writer'
export { notice }
