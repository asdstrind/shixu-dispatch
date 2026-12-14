import { web, device } from './platform.js'
import { api, toast } from './ui.js'

// Keep drafts and navigation per tab. A restricted browser can still run in memory.
const prefix = web ? 'shixu-v5/' : ''
const memory = new Map()
export const tab = {
  getItem(key) {
    if (memory.has(key)) return memory.get(key)
    if (web && !device.persistent) return null
    try {
      return sessionStorage.getItem(prefix + key)
    } catch {
      return null
    }
  },
  setItem(key, value) {
    memory.set(key, value)
    if (web && !device.persistent) return
    try {
      sessionStorage.setItem(prefix + key, value)
    } catch {
      /* session storage may be disabled */
    }
  },
  removeItem(key) {
    memory.set(key, null)
    if (web && !device.persistent) return
    try {
      sessionStorage.removeItem(prefix + key)
    } catch {
      /* same in-memory tombstone */
    }
  },
}
function read(key) {
  try {
    return JSON.parse(tab.getItem(key))
  } catch {
    return null
  }
}
const viewKey = (vm) => 'plan.' + vm.ref + '.' + (vm.run?.id || 'root')
export function saveView(vm) {
  const { choice, trace, zoom, view, changedOnly, orderFocus } = vm
  tab.setItem(
    viewKey(vm),
    JSON.stringify({ choice, trace, zoom, view, changedOnly, orderFocus, digest: vm.s.digest }),
  )
}
export function restoreView(vm, clear = false) {
  if (clear) tab.removeItem(viewKey(vm))
  const value = read(viewKey(vm))
  if (!value || value.digest !== vm.s.digest) return
  if (typeof value.trace === 'string' && Object.hasOwn(vm.s.tasks, value.trace)) vm.trace = value.trace
  if (Number.isFinite(value.zoom) && value.zoom >= 1 && value.zoom <= 6) vm.zoom = value.zoom
  if (['gantt', 'orders', 'table', 'impact'].includes(value.view)) vm.view = value.view
  if (typeof value.orderFocus === 'string' && Object.hasOwn(vm.s.orders, value.orderFocus))
    vm.orderFocus = value.orderFocus
  vm.changedOnly = value.changedOnly === true
  if (['right_shift', 'substitute'].includes(value.choice) && vm.result?.candidates[value.choice]?.valid) {
    vm.choice = value.choice
    vm.candidate = vm.result.candidates[value.choice]
  }
}

// Save a receipt reference, never another copy of the message, API key or request.
// A refresh can query its status but cannot create or re-send a job.
const pending = 'dispatch-ack'
async function digest(text) {
  const bytes = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text))
  return Array.from(new Uint8Array(bytes), (n) => n.toString(16).padStart(2, '0')).join('')
}
export async function beginSubmission(input, key) {
  const draft = tab.getItem(key)
  const receipt = { id: input.request_id, location: location.hash, created: Date.now() }
  if (draft && draft.trim() === input.text && !input.replay && !input.sample) {
    receipt.key = key
    receipt.draft = await digest(draft)
  }
  tab.setItem(pending, JSON.stringify(receipt))
  return receipt
}
export async function acknowledged(receipt) {
  if (!receipt?.key?.startsWith('draft.')) return
  const current = tab.getItem(receipt.key)
  if (current && receipt.draft === (await digest(current)) && current === tab.getItem(receipt.key))
    tab.removeItem(receipt.key)
}
export function clearSubmission() {
  tab.removeItem(pending)
}
export async function recoverSubmission() {
  const receipt = read(pending)
  if (!receipt) return null
  if (
    receipt.location !== location.hash ||
    !/^[0-9a-f-]{32,36}$/.test(receipt.id) ||
    !Number.isFinite(receipt.created) ||
    Date.now() - receipt.created > 10 * 60 * 1000
  ) {
    clearSubmission()
    return null
  }
  for (const delay of [0, 180, 400, 800]) {
    if (delay) await new Promise((resolve) => setTimeout(resolve, delay))
    const reply = await api('requests/' + receipt.id)
    if (reply.id) {
      await acknowledged(receipt)
      toast('已找回上次提交，未重复发送。')
      return reply.id
    }
  }
  clearSubmission()
  toast('尚未找到上次提交，已保留草稿。可在调度记录中核对。', true)
  return null
}
