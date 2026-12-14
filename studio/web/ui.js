import {exchange} from './platform.js'

export const $ = (s, root = document) => root.querySelector(s)
export const $$ = (s, root = document) => [...root.querySelectorAll(s)]
export const esc = (v) =>
  String(v ?? '').replace(
    /[&<>"']/g,
    (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c],
  )
export const clock = (n) =>
  n == null
    ? '—'
    : (n < 1440 ? '' : n < 2880 ? '次日 ' : '+' + Math.floor(n / 1440) + '天 ') +
      String(Math.floor(n / 60) % 24).padStart(2, '0') +
      ':' +
      String(n % 60).padStart(2, '0')
export const span = (row) => clock(row.start) + '–' + clock(row.end)
export const stamp = (t) => (t ? t.slice(5, 10).replace('-', '/') + ' ' + t.slice(11, 16) : '')
export const methods = {
  milling: '铣削',
  drilling: '钻孔',
  inspection: '检验',
  finishing: '精加工',
  turning: '车削',
}
export const machineStates = {
  running: '加工中',
  idle: '空闲',
  fault: '故障',
  maintenance: '维护',
  busy: '占用',
  material: '待料',
  unavailable: '不可用',
}
export const states = { completed: '已完成', pending: '未开始', running: '执行中' }
export const modes = { live: '真实模型', offline: '离线试算', replay: '历史回放' }
export const strategies = { right_shift: '任务右移', substitute: '设备替代' }
export const statuses = {
  done: '已完成',
  running: '分析中',
  failed: '失败',
  clarify: '待补充',
  interrupted: '已中断',
  cancelled: '已取消',
}
export const metrics = {
  urgent_delay: '急单延期',
  late_orders: '延期订单',
  total_delay: '总延期',
  machine_changes: '换机任务',
  task_changes: '变更任务',
  total_shift: '总偏移',
}
const paths = {
  balance: 'M12 4v16m-4 0h8M3 7l9-2 9 2M6 7 2 15q4 4 8 0L6 7zm12 0-4 8q4 4 8 0l-4-8z',
  aim: 'M3 12h4m10 0h4M12 3v4m0 10v4M5 12a7 7 0 1 0 14 0 7 7 0 1 0-14 0M11 12h2',
  desk: 'M3 4h7v7H3zM14 4h7v4h-7zM3 15h7v5H3zM14 12h7v8h-7z',
  schedule: 'M3 4v16h18M7 7h8M10 11h10M6 15h6',
  book: 'M12 6C9 4 6 4 2.5 4v14c3.5 0 6.5 0 9.5 2 3-2 6-2 9.5-2V4C18 4 15 4 12 6v14',
  history: 'M3 5v5h5M3 10a9 9 0 1 1 2 8M12 7v5l3 2',
  cpu: 'M6 5h12q1 0 1 1v12q0 1-1 1H6q-1 0-1-1V6q0-1 1-1M9 9h6v6H9zM9 2v3m6-3v3m7 4h-3m3 6h-3m-4 7v-3m-6 3v-3M2 9h3m-3 6h3',
  setting:
    'M3 7h3m5 0h10M3 17h10m5 0h3M6 7a2.5 2.5 0 1 0 5 0 2.5 2.5 0 1 0-5 0M13 17a2.5 2.5 0 1 0 5 0 2.5 2.5 0 1 0-5 0',
  down: 'm6 9 6 6 6-6',
  right: 'm9 6 6 6-6 6',
  left: 'm15 6-6 6 6 6',
  arrow: 'M4 12h16m-6-6 6 6-6 6',
  up: 'M12 20V4M5 11l7-7 7 7',
  diagonal: 'M5 19 19 5m-11 0h11v11',
  clock: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18M12 7v5l3 2',
  alert: 'M11 4 2 19q-.5 1 1 1h18q1.5 0 1-1L13 4q-1-1.6-2 0M12 10v4m0 3v.2',
  sparkle: 'M10 3c1 6 2 8 8 9-6 1-7 3-8 9-1-6-2-8-8-9 6-1 7-3 8-9M19 2v6m-3-3h6m-2 11v4m-2-2h4',
  arrowback: 'm9 5-7 7 7 7M2 12h19',
  plus: 'M5 12h14M12 5v14',
  minus: 'M5 12h14',
  close: 'm6 6 12 12M6 18 18 6',
  fit: 'M4 9V4h5m6 0h5v5m0 6v5h-5m-6 0H4v-5M8 12h8',
  expand: 'M3 9V3h6m6 0h6v6m0 6v6h-6m-6 0H3v-6',
  table: 'M3 5h18v14H3zM3 10h18M3 15h18M9 10v9',
  order: 'm12 2 9 5v10l-9 5-9-5V7l9-5m-9 5 9 5 9-5m-9 5v10M7.5 4.5l9 5',
  flash: 'M14 2 4 14h7l-1 8 10-12h-7z',
  check: 'm4 12 5 5L20 6',
  verify: 'M12 2 3.5 5v6q0 7 8.5 11 8.5-4 8.5-11V5L12 2m-4 10 3 3 5-6',
  export: 'M12 3v12m-5-5 5 5 5-5M4 16v4h16v-4',
  graph: 'M4 5h6v5H4zM14 14h6v5h-6zM7 10v6h7m3-2V7h-3',
  stack: 'm3 7 9-4 9 4-9 4L3 7m0 5 9 4 9-4M3 17l9 4 9-4',
  lock: 'M6 10h12v10H6zM8 10V7a4 4 0 0 1 8 0v3M12 14v2',
  send: 'M21 3 2 11l8 3 3 8 8-19m-11 11L21 3',
  stop: 'M6 6h12v12H6z',
  search: 'M10 3a7 7 0 1 0 0 14 7 7 0 0 0 0-14m5 12 6 6',
  trace: 'm4 6 5 6-5 6m8 0h8',
  file: 'M5 3h9l5 5v13H5zM14 3v6h5M9 13h6m-6 4h5',
  factory: 'M3 21V4h4v9l7-5v5l7-5v13H3m4-4h1m4 0h1m4 0h1',
  info: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18M12 11v5m0-9v.2',
  reset: 'M3 10a9 9 0 1 1 2 8M3 4v6h6',
  key: 'M14 3a6 6 0 1 1-2 11l-3 3H6v3H3v-5l6-6a6 6 0 0 1 5-6m2 5h.2',
  branch: 'M5 3v12a3 3 0 1 0 3 3m-3-3c1-6 13-1 13-8m-3-2a3 3 0 1 0 6 0 3 3 0 1 0-6 0',
  dotcheck: 'M21 11a9 9 0 1 1-5-7m-8 7 4 4 9-10',
  edit: 'M4 16 16 4l4 4L8 20H4v-4m9-9 4 4',
  play: 'M6 4v16l14-8Z',
  pause: 'M7 4v16M17 4v16',
  step: 'M4 5v14l11-7zM19 5v14',
  prev: 'M20 5v14L9 12zM5 5v14',
  undo: 'M9 5l-6 6 6 6M3 11h11c6 0 7 3 7 8',
  redo: 'M15 5l6 6-6 6M21 11H10c-6 0-7 3-7 8',
  save: 'M4 3h13l4 4v14H3V3zm4 0v6h8V3M7 21v-8h10v8',
  wheel: 'M12 2a10 10 0 1 0 10 10M12 5v7l5 3M17 3l4 4m-4 0l4-4',
  flow: 'M4 6h16M4 18h16M7 3v6m10 6v6M11 12h10M4 12h3',
  hand: 'M8 12V5a1.5 1.5 0 0 1 3 0v6-8a1.5 1.5 0 0 1 3 0v8-6a1.5 1.5 0 0 1 3 0v7-4a1.5 1.5 0 0 1 3 0v7a7 7 0 0 1-7 7H12c-3 0-5-2-6-4l-3-5a2 2 0 0 1 3-2l2 2z',
  flag: 'M5 21V4q4-2 8 0t7 0v10q-4 2-7 0t-8 0',
  device: 'M4 4h16v12H4zM12 16v4m-5 0h10',
  swap: 'M3 8h16l-4-4M21 16H5l4 4',
  database: 'M4 6a8 3.5 0 1 0 16 0A8 3.5 0 1 0 4 6v12c0 5 16 5 16 0V6M4 12c0 5 16 5 16 0',
  chat: 'M4 4h16v13H9l-5 4zM8 9h8m-8 4h5',
}
export const icon = (name, size = 18) =>
  `<svg class="icon" width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${paths[name] || paths.info}"/></svg>`
export const iconBtn = (action, name, label, extra = '') =>
  `<button class="icon-button" data-act="${action}" title="${esc(label)}" aria-label="${esc(label)}" ${extra}>${icon(name)}</button>`
export const badge = (label, tone = '') => `<span class="badge ${tone}">${esc(label)}</span>`
export const kv = (key, value) => `<div class="kv"><span>${esc(key)}</span><b>${esc(value)}</b></div>`
export const pre = (data) => `<pre>${esc(JSON.stringify(data, null, 2))}</pre>`
export const options = (entries, selected) =>
  Object.entries(entries)
    .map(
      ([value, label]) =>
        `<option value="${esc(value)}" ${selected === value ? 'selected' : ''}>${esc(label)}</option>`,
    )
    .join('')
export const table = (heads, rows, cls = '') =>
  `<div class="table-scroll"><table class="${cls}"><thead><tr>${heads.map((h) => `<th>${esc(h)}</th>`).join('')}</tr></thead><tbody>${rows.map((row) => `<tr>${row.map((x) => `<td>${x}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`
export const token = $('meta[name="dispatch-token"]').content
export async function api(path, data, signal) {
  const r = await exchange('/api/' + path, {
    method: data === undefined ? 'GET' : 'POST',
    headers: { 'X-Dispatch': token, 'Content-Type': 'application/json' },
    keepalive: path === 'lab/cancel',
    body: data === undefined ? undefined : JSON.stringify(data),
    signal,
  })
  const json = await r.json()
  if (!r.ok) throw Object.assign(new Error(json.error || '服务暂时不可用'), { status: r.status })
  return json
}
export async function follow(id, after, signal, update) {
  const res = await exchange('/api/runs/' + id + '/stream?after=' + after, {
    headers: { 'X-Dispatch': token },
    signal,
  })
  if (!res.ok) throw new Error((await res.json()).error)
  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader()
  let buffer = ''
  while (true) {
    const { value, done } = await reader.read()
    if (done) break
    buffer += value
    const rows = buffer.split('\n')
    buffer = rows.pop()
    for (const row of rows) if (row) update(JSON.parse(row))
  }
}
export function download(name, data, type = 'application/json') {
  const url = URL.createObjectURL(new Blob([data], { type }))
  const a = document.createElement('a')
  a.download = name
  a.href = url
  a.click()
  setTimeout(() => URL.revokeObjectURL(url), 5000)
}
let timer
export function dismissToast() {
  clearTimeout(timer)
  $('#notification').className = ''
}
export function toast(message, bad = false) {
  const node = $('#notification')
  clearTimeout(timer)
  node.innerHTML = icon(bad ? 'alert' : 'dotcheck') + esc(message)
  node.className = bad ? 'show problem' : 'show'
  timer = setTimeout(() => (node.className = ''), bad ? 6200 : 3100)
}
export function modal(title, body, cls = '') {
  const d = $('#overlay')
  const hint = $('#hint')
  if (hint?.parentNode === d) document.body.append(hint)
  d.className = cls
  d.innerHTML = `<div class="dialog-heading"><h2 id="overlay-title">${esc(title)}</h2>${iconBtn('close', 'close', '关闭')}</div><div class="dialog-body">${body}<p class="dialog-error danger-link" role="alert" hidden></p></div>`
  if (!d.open) d.showModal()
  d.scrollTop = 0
  $('#hint').hidden = true
}
export const close = () => $('#overlay').close()
export const empty = (description) => `<p class="empty">${esc(description)}</p>`
export const tinyTask = (id) => `<button class="task-id" data-act="task" data-id="${id}">${id}</button>`
export const eventLabel = (e) => `${e.target} · ${machineStates[e.kind]} ${span(e)}`
