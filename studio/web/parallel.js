import { $, $$, clock, esc, icon, machineStates, span } from './ui.js'
import { frameAt, percent, stateLabels } from './instruments.js'

// Compare productive minutes over resources, not elapsed time or inferred utilization.
function worked(s, track, at) {
  return Object.keys(s.tasks).reduce(
    (sum, i) => sum + Math.max(0, Math.min(at, track.plan[i].end) - track.plan[i].start),
    0,
  )
}
function header(x, id, track, frame) {
  const main = id === x.current
  return `<div class="xs-title ${main ? 'active' : ''}">
   <small>${main ? '当前' : '对照'}</small><strong title="${esc(x.label(id))}">${esc(x.label(id))}</strong>
   <div class="xs-totals"><span><b>${frame.counts.completed}</b> 项完工</span><span><b>${frame.counts.delivered}</b> 单交付</span>
    <span>累计加工 <b data-work="${id}">${worked(x.s, track, x.at)}</b> 分</span></div></div>`
}
function data(x, id, frame, m) {
  const t = x.tracks[id],
    st = frame.machines[m]
  const i = st.task || st.queue[0]
  const p = t.plan[i]
  const active = st.active.map((eid) => t.events.find((e) => e.id === eid)).filter(Boolean)
  const remaining = st.queue.filter((k) => t.plan[k].start >= x.at)
  const primary = st.task
    ? i + ' · ' + span(p)
    : active.length
      ? active.map((e) => machineStates[e.kind] + '至 ' + clock(e.end)).join(' / ')
      : i
        ? '下一项 ' + i + ' · ' + clock(p.start)
        : '无后续任务'
  const below = st.task
    ? '剩余 ' + (p.end - x.at) + ' 分'
    : active.length || !i
      ? remaining.length
        ? '待加工 ' + remaining.join(' → ')
        : ''
      : frame.tasks[i].reason || '等待计划时刻'
  return `<div class="xs-slot ${st.state}">
  <span class="xs-state">${stateLabels[st.state]}</span>
  <div><b>${esc(primary)}</b>${below ? `<small ${st.task ? `data-remaining="${p.end}"` : ''}>${esc(below)}</small>` : ''}</div>
  ${st.task ? `<i class="xs-meter"><i data-span="${p.start}/${p.end}" style="width:${percent(x.at - p.start, p.end - p.start)}%"></i></i>` : ''}
  </div>`
}
export function parallel(x) {
  const a = x.frame,
    b = frameAt(x.other, x.at)
  const same = (m) => {
    const left = a.machines[m],
      right = b.machines[m]
    if (left.state !== right.state || left.task !== right.task || left.queue.join() != right.queue.join())
      return false
    if (left.active.length || right.active.length) {
      const segments = (t, ids) =>
        ids
          .map((id) => t.events.find((e) => e.id === id))
          .map((e) => [e.kind, e.start, e.end].join(':'))
          .join('|')
      if (segments(x.track, left.active) !== segments(x.other, right.active)) return false
    }
    const i = left.task || left.queue[0]
    return !i || x.track.plan[i].start === x.other.plan[i].start
  }
  return `<div class="xs-title-row"><div class="xs-now"><span>同步时钟</span><b>${clock(x.at)}</b></div>
  ${header(x, x.reference, x.other, b)}${header(x, x.current, x.track, a)}</div>
  ${Object.keys(x.s.machines)
    .map(
      (m) => `<div class="xs-row ${same(m) ? '' : 'diff'}">
    <button type="button" class="xs-label" data-ex="station" data-id="${m}"><b>${m}</b><small>${esc(x.s.machines[m].name)}</small></button>
    ${data(x, x.reference, b, m)}${data(x, x.current, a, m)}
   </div>`,
    )
    .join('')}
  <div class="xs-note">${icon('info', 14)}<span>两列使用同一时钟。浅色行表示工位状态、当前加工或等待安排不同。累计加工为各工位已加工分钟数之和。</span></div>`
}
export function updateParallel(x) {
  const shell = $('.xs-comparison')
  if (!shell) return
  const hash = x.frame.at + '-' + frameAt(x.other, x.at).at
  if (shell.dataset.frame !== hash) {
    shell.innerHTML = parallel(x)
    shell.dataset.frame = hash
  } else {
    $('.xs-now b', shell).textContent = clock(x.at)
    for (const n of $$('[data-remaining]', shell))
      n.textContent = '剩余 ' + (Number(n.dataset.remaining) - x.at) + ' 分'
    for (const n of $$('[data-span]', shell)) {
      const [a, b] = n.dataset.span.split('/').map(Number)
      n.style.width = percent(x.at - a, b - a) + '%'
    }
    for (const n of $$('[data-work]', shell)) n.textContent = worked(x.s, x.tracks[n.dataset.work], x.at)
  }
}
