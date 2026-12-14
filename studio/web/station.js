import { $, clock, esc, icon, modal, span, machineStates } from './ui.js'
import { queueWait, stateLabels, status } from './instruments.js'
import { equipment } from './equipment.js'
const keys = { running: '加工', restricted: '日历受限', waiting: '等工', idle: '空闲' }
const category = (s) => (Object.hasOwn(keys, s) ? s : 'restricted')
const minutes = (row, k) => (k === 'restricted' ? row.restricted : row.totals[k])
const share = (row) => (row.percent === null ? '—' : row.percent + '%')
function strip(row, label, ref) {
  const range = row.horizon - row.start
  const position = (t) => ((t - row.start) / range) * 100
  const elapsed = position(row.at)
  const tag = elapsed < 10 ? 'left' : elapsed > 90 ? 'right' : ''
  return `<div class="xw-strip">
   <div class="xw-caption"><div><small>${ref ? '对照' : '当前'}</small> <b>${esc(label)}</b></div><strong>${row.totals.running} 分钟 <i>加工占比 ${share(row)}</i></strong></div>
   <div class="xw-pieces">
    ${row.segments
      .map((seg) => {
        const info =
          span(seg) +
          ' · ' +
          stateLabels[seg.state] +
          ' ' +
          (seg.task || seg.waiting || '') +
          (seg.reason || '') +
          ' · ' +
          (seg.end - seg.start) +
          ' 分钟'
        return `<i class="${category(seg.state)}" title="${esc(info)}" style="left:${position(seg.start)}%;width:${((seg.end - seg.start) / range) * 100}%"></i>`
      })
      .join('')}
    <i class="xw-future" style="left:${elapsed}%"></i><i class="xw-cursor ${tag}" style="left:${elapsed}%"><span>${clock(row.at)}</span></i>
   </div></div>`
}
function ledger(row, compare) {
  const table = Object.entries(keys)
    .map(([k, label]) => {
      const a = minutes(row, k),
        b = minutes(compare, k),
        diff = a - b
      return `<div class="xw-column"><small><i class="${k}"></i>${label}</small><strong data-total="${k}">${a} <em>分</em></strong><span data-change="${k}">${diff ? (diff > 0 ? '多 ' : '少 ') + Math.abs(diff) + ' 分' : '持平'}</span></div>`
    })
    .join('')
  const detail = Object.entries(row.totals)
    .filter(([k, n]) => n && category(k) === 'restricted')
    .map(([k, n]) => stateLabels[k] + ' ' + n + ' 分')
    .join('、')
  return `<div class="xw-ledger">${table}</div>
   <div class="xw-note">${clock(row.start)} 开班至 ${clock(row.at)} 共 ${row.elapsed} 分钟。各项与对照相比，浅色为后续计划。${detail ? '日历受限含 ' + detail + '。' : ''}</div>
   <details class="xw-method"><summary>查看统计口径</summary>
    <p>加工占比按已加工时间除以开班后经过的时间计算，包含故障与等待时段。未提供班休、理论节拍和良品数，不计算 OEE。</p><p>同一分钟只计一次。日历同时生效时按故障、维护、占用、不可用顺序归类。等工表示此机当前可用，但队首任务在等前序、物料或连续窗口。其余无加工任务的时间计为空闲。</p></details>`
}
export async function inspectStation(x, m) {
  const t = x.track,
    other = x.other,
    at = x.at,
    epoch = x.epoch
  const turn = (x.stationToken = Symbol())
  const data = await x.request('station', {
    ...x.scope(),
    machine: m,
    at,
    compare: other.recipe,
    reference: other.receipt,
  })
  if (
    !x.visible ||
    x.epoch !== epoch ||
    turn !== x.stationToken ||
    x.track !== t ||
    x.other !== other ||
    x.at !== at ||
    $('#overlay').open
  )
    return
  if (data.receipt !== t.receipt || data.reference !== other.receipt) throw Error('设备核对来源已变更。')
  const st = x.frame.machines[m],
    machine = x.s.machines[m]
  const tasks = Object.keys(t.plan)
    .filter((i) => t.plan[i].machine === m)
    .sort((a, b) => t.plan[a].start - t.plan[b].start)
  const events = t.events.filter((e) => e.target === m)
  const waits = data.current.segments.filter((seg) => seg.state === 'waiting')
  const env = category(st.state) === 'restricted' ? 'blocked' : st.state
  const label = st.task ? '正在加工 ' + st.task : st.state === 'waiting' ? '等待开工' : stateLabels[st.state]
  modal(
    m + ' · ' + machine.name,
    `<div class="xw-intro">
      ${equipment(machine.skills, env, m)}
      <div><strong>${clock(at)} · ${esc(label)}</strong>
      <small>排队 ${st.queue.length} 项${st.queue.length ? ' · ' + st.queue.join(' → ') : ''}</small></div>
      <button data-ex="usage" data-id="${m}" class="small-button">${icon('sparkle', 15)}本地解读</button>
    </div>
    ${strip(data.current, x.label(), false) + strip(data.other, x.label(x.reference), true)}
    ${ledger(data.current, data.other)}
    ${events.length || waits.length ? '<h3>受限与等工</h3>' : ''}
    ${events.map((e) => `<button class="xr-entry" data-ex="goto" data-at="${e.start}">${icon('alert', 15)} ${machineStates[e.kind]} · ${span(e)} ${icon('right', 15)}</button>`).join('')}
    ${waits.map((seg) => `<button class="xr-entry" data-ex="goto" data-at="${seg.start}" data-id="${seg.waiting}"><div><b>${seg.waiting} · ${span(seg)} 等工</b><small>${esc(seg.reason)}</small></div>${icon('right', 15)}</button>`).join('')}
    <h3>加工顺序</h3>
    ${tasks.map((i) => `<button class="xr-entry" data-ex="select" data-id="${i}"><div><b>${i} · ${x.s.tasks[i].order}</b><small>${span(t.plan[i])} · ${x.s.tasks[i].duration} 分钟</small></div><span>${queueWait(x, i) ? '同机排队' : status[x.frame.tasks[i].state]}</span>${icon('right', 15)}</button>`).join('')}
    ${tasks.length ? '' : '<p>此分支没有本机加工任务。</p>'}`,
    'lab-dialog xw-station',
  )
}
