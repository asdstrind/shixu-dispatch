import { $, $$, badge, clock, esc, icon, methods, options, span, strategies, machineStates } from './ui.js'
import { equipment } from './equipment.js'
import { lesson, inReplay } from './guide.js'

export const names = { nominal: '原计划', disrupted: '受阻等待', ...strategies, example: 'T05 顺延' }
export const status = { completed: '已完工', running: '加工中', pending: '待开工', blocked: '受阻' }
export const stateLabels = { ...machineStates, waiting: '等待开工' }
export const methodsUI = { exact: '只移此项', gap: '找连续空档', flow: '联动顺延' }
export const orderStatus = (row) =>
  row.delay
    ? '晚 ' + row.delay + ' 分'
    : row.due === row.end
      ? '压线按期'
      : '提前 ' + (row.due - row.end) + ' 分'
export const signed = (n) => (n > 0 ? '+' + n : String(n))
export const percent = (n, total) => Math.max(0, Math.min(100, total > 0 ? (n / total) * 100 : 0))
export const chip = (action, ico, title, disabled = false, data = '') =>
  `<button type="button" class="ex-tool" data-ex="${action}" aria-label="${esc(title)}" title="${esc(title)}" ${disabled ? 'disabled' : ''} ${data}>${icon(ico, 16)}</button>`
export const exbutton = (action, ico, title, css = 'small-button', attrs = '') =>
  `<button type="button" class="${css}" data-ex="${action}" ${attrs}>${ico ? icon(ico, 15) : ''}${esc(title)}</button>`
export function frameAt(track, at) {
  let lo = 0,
    hi = track.frames.length
  while (lo + 1 < hi) {
    const mid = (lo + hi) >> 1
    if (track.frames[mid].at <= at) lo = mid
    else hi = mid
  }
  return track.frames[lo]
}
export function locked(x, i) {
  if (x.track.recipe.seed === 'nominal') return '原计划仅供对照'
  if (x.s.tasks[i].protected) return '课程快照已锁定'
  if (x.at < x.track.floor && x.track.log.length) return '回看中，不能修改过去的决定'
  if (x.at > x.s.as_of && x.track.plan[i].start <= x.at) return '仿真中已开工'
  return ''
}
export function color(row) {
  return row.delay ? 'late' : row.end === row.due ? 'tight' : 'safe'
}
export function priorityNote(x) {
  const { orders } = x.track
  const rows = Object.entries(orders).sort(
    (a, b) =>
      Number(!!b[1].delay) - Number(!!a[1].delay) ||
      Number(b[1].urgent) - Number(a[1].urgent) ||
      a[1].due - a[1].end - b[1].due + b[1].end,
  )
  const [key, row] = rows[0]
  return `<button data-ex="order" data-id="${key}" class="ex-watch ${color(row)}">${icon('flag', 14)}${key}${row.urgent ? ' 急' : ''} · ${orderStatus(row)}${icon('right', 13)}</button>`
}
function station(x, m) {
  const { s, track, frame } = x
  const st = frame.machines[m]
  const task = st.task || st.queue[0]
  const info = task && track.plan[task]
  const progress = st.task ? percent(x.at - info.start, s.tasks[task].duration) : 0
  const holds = track.events.filter((e) => st.active.includes(e.id))
  const block = holds.length ? holds.sort((a, b) => b.end - a.end)[0] : null
  const all = Object.keys(track.plan).filter((i) => track.plan[i].machine === m)
  const done = all.filter((i) => frame.tasks[i].state === 'completed')
  const unavailable = ['fault', 'busy', 'maintenance', 'unavailable'].includes(st.state)
  const waiting = st.state === 'waiting' && task && frame.tasks[task]
  const detail = block
    ? (block.kind === 'fault' ? '预计恢复 ' : '预计释放 ') + clock(block.end)
    : st.task
      ? clock(info.end) + ' 完工'
      : waiting
        ? waiting.by[0] && s.tasks[waiting.by[0]]
          ? '等待 ' + waiting.by[0]
          : '待窗口可用'
        : task
          ? clock(info.start) + ' 开工'
          : done.length
            ? '本机任务已完成'
            : '无加工安排'
  const mark = st.task
    ? task
    : block
      ? task
        ? '<i class="ex-role">待加工 </i>' + task
        : '暂无任务'
      : task
        ? '<i class="ex-role">下一项 </i>' + task
        : '空闲'
  const pct = st.task
    ? progress
    : block
      ? percent(x.at - block.start, block.end - block.start)
      : percent(done.length, all.length)
  const help = [
    m,
    s.machines[m].name,
    stateLabels[st.state],
    ...[...holds].map((e) => machineStates[e.kind] + ' ' + span(e)),
    st.task || '',
    st.queue.length ? '排队 ' + st.queue.join(' → ') : '',
  ].filter(Boolean)
  return `<button data-ex="station" data-id="${m}" class="ex-station ${st.state} ${track.plan[x.focus].machine === m ? 'chosen' : ''}" title="${esc(help.join(' · '))}">
    <span class="ex-station-label"><b>${m}</b><small>${esc(s.machines[m].name)}</small><em><i></i>${st.state === 'waiting' ? '待开工' : stateLabels[st.state]}</em></span>
    <span class="ex-workcell">
      <span class="ex-art"><svg viewBox="0 0 202 92" class="ex-pad" aria-hidden="true"><path d="M3 55 64 20l136 28-61 35z" fill="currentColor" fill-opacity=".08" stroke="currentColor" stroke-opacity=".42"/>
       <path d="m3 55 18-10m-18 10 24 5m112 23-24-5m24 5 18-10m43-25-18 10m18-10-24-5" fill="none" stroke-width="2" stroke="currentColor" opacity=".8"/></svg>
       ${equipment(s.machines[m].skills, unavailable ? 'blocked' : st.state, m)}</span>
      <span class="ex-station-readout"><span>${mark}</span><strong class="${!st.task && (block?.end || info?.start) >= 1440 ? 'long' : ''}" data-station-value="${m}">${st.task ? Math.floor(progress) + '%' : block ? clock(block.end) : task ? clock(info.start) : '—'}</strong>
       <small>${st.task ? detail : block ? (block.kind === 'fault' ? '预计恢复' : '预计释放') : task ? (waiting ? detail : '预计开工') : detail}</small></span>
    </span>
    <span class="ex-bay-progress"><i style="width:${pct}%" data-station-bar="${m}"></i></span>
  </button>`
}
export function queueWait(x, i) {
  const row = x.frame.tasks[i]
  return (
    row.state === 'blocked' &&
    row.by?.length &&
    row.by.every((j) => x.s.tasks[j] && !x.s.tasks[i].after.includes(j))
  )
}
export function cells(x) {
  return Object.keys(x.s.machines)
    .map((m) => station(x, m))
    .join('')
}
// An unrelated event or deadline need not reconstruct every SVG machine.
export function updateCells(x, before) {
  const current = x.frame
  const cells = $$('.ex-station')
  for (const el of cells) {
    const m = el.dataset.id
    const a = before.machines[m],
      b = current.machines[m]
    if (
      a.state === b.state &&
      a.task === b.task &&
      a.active.join() === b.active.join() &&
      a.queue.join() === b.queue.join()
    ) {
      if (b.state !== 'waiting' || current.tasks[b.queue[0]]?.reason === before.tasks[a.queue[0]]?.reason)
        continue
    }
    const hasFocus = el === document.activeElement
    el.outerHTML = station(x, m)
    if (hasFocus) $('.ex-station[data-id="' + m + '"]')?.focus({ preventScroll: true })
  }
}

function changedConditions(x) {
  if (x.track.origin !== 'scenario') return false
  if (x.context.allow !== x.track.allow) return true
  const limits = (rules) =>
    Object.keys(rules)
      .sort()
      .map((k) => k + '=' + [...rules[k]].sort().join('/'))
      .join('|')
  if (limits(x.context.blocked) !== limits(x.track.blocked)) return true
  return x.context.events.some(
    (e) => e.kind === 'fault' && e.end !== x.track.events.find((v) => v.id === e.id)?.end,
  )
}
export function transport(x) {
  const { s, track } = x
  const ticks = x.timeline
    .map((f) => {
      const event = f.changes.find((c) => c.kind === 'event_start' || c.kind === 'event_end')
      return `<i class="${event ? 'event' : ''} ${f.at === s.as_of ? 'snapshot' : ''}" style="left:${percent(f.at - track.start, x.end - track.start)}%"></i>`
    })
    .join('')
  return `<div class="ex-transport">
   <div class="ex-time"><span>仿真时刻</span><b data-ex-clock>${clock(x.at)}</b></div>
   <div class="ex-moves">
   ${chip('begin', 'reset', '回到开班') + chip('prev', 'prev', '上一事件时刻')}
   <button data-ex="toggle" class="ex-toggle" title="播放或暂停 · 空格" aria-label="播放">${icon('play', 18)}</button>
   ${chip('next', 'step', '下一事件时刻')}
   <select id="ex-speed" aria-label="播放速度" title="每秒推进的仿真分钟数">${options(Object.fromEntries([1, 5, 10, 30, 60, 240, 1440].map((v) => [v, v >= 60 ? v / 60 + ' 时/秒' : v + ' 分/秒'])), String(x.speed))}</select>
   </div>
   <div class="ex-clock-scale"><div class="ex-clock-ticks">${ticks}</div>
    <input type="range" id="ex-scrub" min="${track.start}" max="${x.end}" step="1" value="${x.at}" aria-label="移动仿真时刻" aria-valuetext="${clock(x.at)}">
    <span><span>${clock(track.start)}</span><button data-ex="snapshot" title="回到课程决策快照">${icon('aim', 12)} 回到 ${clock(s.as_of)} 快照</button><span>${clock(x.end)}</span></span>
   </div>
   <button class="ex-events-pause" data-ex="pause-event" title="播放时遇到故障、占用和待料开始时自动暂停" aria-pressed="${x.pauseEvent}"><i></i>遇异常暂停</button>
  </div>`
}
const important = [
  'event_start',
  'blocked',
  'event_end',
  'deliver',
  'due',
  'start',
  'complete',
  'waiting',
  'snapshot',
]
export function summary(x) {
  const { frame } = x
  const highlight = [...frame.changes].sort(
    (a, b) => important.indexOf(a.kind) - important.indexOf(b.kind),
  )[0]
  const urgent = ['blocked', 'event_start'].includes(highlight?.kind)
  const count = frame.counts
  const queueCount = Object.entries(frame.tasks).filter(([i]) => queueWait(x, i)).length
  return `<button data-ex="moment" class="ex-latest ${urgent ? 'alert' : ''}">${icon(urgent ? 'alert' : 'clock', 15)}<b>${x.end >= 1440 && frame.at < 1440 ? '首日 ' : ''}${clock(frame.at)}</b><span>${esc(highlight?.text || '等待下一事件')}</span>${frame.changes.length > 1 ? `<small>+${frame.changes.length - 1}</small>` : ''}${icon('right', 14)}</button>
    <div class="ex-counts"><span><i class="run"></i>在制 <b>${count.running}</b></span><span><i class="held"></i>受阻 <b>${count.blocked - queueCount}</b></span>${queueCount ? `<span>排队 <b>${queueCount}</b></span>` : ''}<span><i></i>完工 <b>${count.completed}/${Object.keys(x.s.tasks).length}</b></span></div>`
}

export function trackRail(x) {
  return `<div class="ex-track-rail">
    <div class="ex-track" role="group" aria-label="执行方案">${x.choices
      .map(([id, label]) => {
        const rec = x.context.recommended === id || x.guide?.recommended === id
        return `<button data-ex="track" data-id="${id}" title="${esc(label)}" aria-pressed="${x.current === id}">
        ${icon({ nominal: 'schedule', disrupted: 'flash', right_shift: 'arrow', substitute: 'swap' }[id] || 'branch', 15)}<span>${esc(label)}</span>${rec ? `<small>${x.guide ? '实测' : x.context.hypothetical ? '假设' : '推荐'}</small>` : ''}</button>`
      })
      .join('')}</div>
    <div class="ex-rail-extra">${inReplay(x) ? '' : changedConditions(x) ? exbutton('transfer', 'chat', '带回调度对话', 'ex-agent-call') : x.track.manual && x.track.origin === 'scenario' ? exbutton('compact', 'clock', '检查同机空档', 'ex-agent-call') : x.track.manual ? exbutton('improve', 'sparkle', '保留指定重排', 'ex-agent-call') : x.context.run ? '' : exbutton('dispatch', 'sparkle', '按快照调度', 'ex-agent-call')}${exbutton('conditions', 'flow', '推演条件', 'text-button')}</div>
  </div>`
}
export function stage(x) {
  return `<section class="ex-stage" aria-label="模拟车间">${transport(x)}
     <div class="ex-cells" style="--bay-count:${Object.keys(x.s.machines).length}">${cells(x)}</div>
     <div class="ex-summary">${summary(x)}</div></section>`
}
export function head(x) {
  const hasBranch = !inReplay(x) && (x.track.manual || x.track.origin === 'scenario')
  const s = x.s
  return `<div class="ex-head">
   <div class="ex-ident">
     <button data-ex="exit" class="ex-back" title="返回调度工作台">${icon('left', 16)}${x.guide ? '退出回放' : x.context.run ? '方案比较' : '生产现场'}</button>
     ${x.wide ? '<span class="ex-sign"><img src="./mark.svg" width="26" alt="">时序</span>' : ''}<h1>${hasBranch ? '调度沙盘' : x.guide ? '实测推演' : '执行推演'}</h1>
     <button data-act="scenes" class="ex-scene" title="${esc(s.title)}">${s.ref === 'BASE' ? '基础车间' : esc(s.ref)} ${icon('down', 13)}</button>
   </div>
   <div class="ex-head-buttons">
    ${chip('undo', 'undo', '撤销上一步', !x.undo.length && !x.track.log.length) + chip('redo', 'redo', '重做', !x.redo.length)}
    ${exbutton('save', 'save', '保存分支', 'small-button', hasBranch ? '' : 'disabled title="调整任务或条件后可保存"')}
    ${exbutton('archive', 'branch', '分支' + (x.branches.items.length ? ' ' + x.branches.items.length : ''))}
    ${chip('review', 'verify', '复核与导出推演记录') + exbutton('wide', x.wide ? 'fit' : 'expand', x.wide ? '退出演示' : '演示', 'small-button ex-present')}
   </div>
  </div>
  ${x.context.hypothetical ? '<div class="ex-warning">来源为假设试算，未改变已确认条件。</div>' : ''}
  ${lesson(x)}
  ${trackRail(x)}
  ${x.track.manual ? `<div class="ex-warning" data-past-queue hidden>按当前分支回看。此刻尚未做完所有人工调整，待工队列按最终计划展示。已开工时段保持锁定。</div>` : ''}
  ${hasBranch ? `<div class="ex-branch-caption"><span>${icon('branch', 14)}${esc(x.label())} · ${names[x.track.recipe.seed]}${changedConditions(x) ? ' · 条件重算' : x.track.origin === 'scenario' ? ' · 算法重排' : ''} · 手动 ${x.track.log.length} 步</span><div><button data-ex="toggle-branch">${icon('play', 12)} 推演此分支</button><button data-ex="review">查看变更与校验 ${icon('right', 13)}</button></div></div>` : ''}`
}
export function timings(x) {
  const { at, track } = x
  const scrub = $('#ex-scrub')
  if (!scrub) return
  const note = $('[data-past-queue]')
  if (note) note.hidden = at >= track.floor
  scrub.value = at
  scrub.setAttribute('aria-valuetext', clock(at))
  scrub.style.setProperty('--progress', percent(at - track.start, x.end - track.start) + '%')
  $('[data-ex-clock]').textContent = clock(at)
  $('[data-ex-clock]').classList.toggle('long', at >= 1440)
  $('[data-ex="prev"]').disabled = at <= track.start
  $('[data-ex="next"]').disabled = at >= x.end
  const toggle = $('[data-ex=toggle]')
  if (toggle.dataset.playing !== String(x.playing)) {
    toggle.dataset.playing = String(x.playing)
    toggle.setAttribute('aria-label', x.playing ? '暂停' : '播放')
    toggle.innerHTML = icon(x.playing ? 'pause' : 'play', 18)
    const branch = $('[data-ex=toggle-branch]')
    if (branch)
      branch.innerHTML = icon(x.playing ? 'pause' : 'play', 12) + (x.playing ? ' 暂停推演' : ' 推演此分支')
  }
  for (const [id, st] of Object.entries(x.frame.machines)) {
    const block = track.events.filter((e) => st.active.includes(e.id)).sort((a, b) => b.end - a.end)[0]
    const slot = st.task ? track.plan[st.task] : block
    if (!slot) continue
    const n = percent(at - slot.start, slot.end - slot.start)
    if (st.task) $('[data-station-value="' + id + '"]').textContent = Math.floor(n) + '%'
    $('[data-station-bar="' + id + '"]').style.width = n + '%'
  }
}
export const microTime = (n) => `<span class="ex-tabular">${clock(n)}</span>`
export function editTime(id, value, maxDays = 31) {
  const d = Math.floor(value / 1440)
  const days = new Set([...Array.from({ length: maxDays + 1 }, (_, n) => n), d])
  const list = Object.fromEntries(
    [...days].map((n) => [n, n === 0 ? '当日' : n === 1 ? '次日' : '+' + n + '天']),
  )
  return `<div class="ex-time-field"><select id="${id}-day" aria-label="相对生产日">${options(list, String(d))}</select>
  <input id="${id}" type="text" inputmode="text" aria-label="${id === 'ex-start' ? '目标开工时刻' : '假设恢复时刻'}" pattern="[0-2]?[0-9]:[0-5][0-9]" maxlength="5" required value="${clock(value % 1440)}"></div>`
}
export function readTime(id) {
  const val = $('#' + id)
    .value.trim()
    .replace('：', ':')
  if (!/^(?:[01]?\d|2[0-3]):[0-5]\d$/.test(val)) return null
  const [hour, minute] = val.split(':').map(Number)
  return Number($('#' + id + '-day').value) * 1440 + hour * 60 + minute
}
