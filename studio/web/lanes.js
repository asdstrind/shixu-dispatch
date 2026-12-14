import { updateParallel } from './parallel.js'
import { $, $$, clock, esc, icon, machineStates, methods, metrics, options, span } from './ui.js'
import {
  queueWait,
  chip,
  color,
  locked,
  orderStatus,
  percent,
  priorityNote,
  signed,
  status,
} from './instruments.js'

export const lenses = {
  machines: '设备甘特',
  orders: '订单轴',
  parallel: '同刻对照',
  delta: '交付比较',
  events: '事件记录',
}
const pos = (v, axis) => ((100 * (v - axis.left)) / axis.width).toFixed(5) + '%'
const rectangle = (p, axis) =>
  'left:' + pos(p.start, axis) + ';width:' + (((p.end - p.start) * 100) / axis.width).toFixed(5) + '%'
const time = (v) => (v < 1440 ? clock(v) : '+' + Math.floor(v / 1440) + '天 ' + clock(v % 1440))

function scale(x, actual) {
  // A common horizon avoids rescaling the bars each time the comparison changes.
  const tracks = [
    x.track,
    x.other,
    ...Object.values(x.tracks).filter(
      (t) => t.origin === 'record' || t.origin === 'hypothesis' || t.origin === 'simulation',
    ),
  ]
  const left = x.s.start
  const horizon = Math.max(
    ...tracks.map((t) => Math.max(t.finish, t.end)),
    ...Object.values(x.s.orders).map((o) => o.due),
  )
  const width = Math.max(60, Math.ceil((horizon - left + 20) / 30) * 30)
  const shortest = Math.min(...Object.values(x.s.tasks).map((t) => t.duration))
  const minWidth = Math.min(
    20000,
    Math.max(486, 110 + Math.ceil((width * (width < 900 && shortest >= 30 ? 19 : 21)) / shortest)),
  )
  const space = actual || Math.max(minWidth, ($('#board')?.clientWidth || 760) - 120) * x.zoom
  const step =
    [15, 30, 60, 90, 120, 180, 240, 360, 720, 1440, 2880, 4320, 7200, 14400].find(
      (v) => (space * v) / width >= (width > 900 ? 88 : 58),
    ) || Math.ceil(width / 300 / 1440) * 1440
  return { left, width, step, minWidth, space }
}
function grid(x, axis) {
  const ticks = []
  for (
    let at = axis.left;
    at < axis.left + axis.width - (axis.width * (axis.width > 900 ? 44 : 23)) / axis.space;
    at += axis.step
  ) {
    ticks.push(
      `<span class="xl-tick ${at === axis.left ? 'first' : ''}" style="left:${pos(at, axis)}"><i>${time(at)}</i></span>`,
    )
  }
  return ticks.join('')
}
const forLane = (x, id, plan) =>
  Object.keys(plan)
    .filter((i) => (x.view === 'orders' ? x.s.tasks[i].order === id : plan[i].machine === id))
    .sort((a, b) => plan[a].start - plan[b].start)

function block(x, i, axis, old) {
  const plan = old ? x.other.plan : x.track.plan
  const p = plan[i]
  const t = x.s.tasks[i]
  const urgent = x.s.orders[t.order].priority === 1
  const order = x.view === 'orders'
  const label = i + ' · ' + p.machine + ' ' + span(p) + ' · ' + t.order + ' ' + methods[t.method]
  const w = ((p.end - p.start) * axis.space) / axis.width
  if (old)
    return `<i class="xl-shadow" style="${rectangle(p, axis)}" title="对照 · ${label}">${w >= i.length * 7 + 6 ? i : ''}</i>`
  const current = x.frame.tasks[i].state
  const changed = Object.keys(p).some((k) => x.other.plan[i][k] !== p[k])
  const frozen = locked(x, i)
  return `<button data-ex="select" data-id="${i}" class="xl-block ${current} ${changed ? 'moved' : ''} ${x.focus === i ? 'focused' : ''}"
     data-locked="${esc(frozen)}" style="${rectangle(p, axis)}" aria-label="${label} · ${status[current]}" aria-pressed="${x.focus === i}"
     title="${label} · ${status[current]}${frozen ? ' · ' + frozen : order ? ' · 选择工序' : ' · 拖动试排'}">
    <i class="xl-fill"></i><span>${i.length > 3 ? i.slice(0, -2) + '<wbr>' + i.slice(-2) : i}</span>${urgent ? '<em>急</em>' : ''}<small>${order ? p.machine : span(p)}</small>
  </button>`
}

function lane(x, k, axis) {
  const s = x.s,
    order = x.view === 'orders',
    info = order ? x.track.orders[k] : s.machines[k]
  const selected = order ? s.tasks[x.focus].order === k : x.track.plan[x.focus].machine === k
  const own = forLane(x, k, x.track.plan),
    other = forLane(x, k, x.other.plan)
  const holds = order ? [] : x.track.events.filter((e) => e.target === k && e.end > axis.left)
  const conflictBands = holds
    .map((e) => {
      const p = { ...e, start: Math.max(e.start, axis.left) }
      return `<button class="xl-hold ${e.kind}" data-ex="goto" data-at="${p.start}" title="${esc(k + ' ' + machineStates[e.kind] + ' ' + span(e))}" style="${rectangle(p, axis)}"><span>${machineStates[e.kind]} ${span(e)}</span></button>`
    })
    .join('')
  return `<div class="xl-line ${selected ? 'selected' : ''}" data-lane="${k}">
    <button class="xl-label" data-ex="${order ? 'order' : 'station'}" data-id="${k}">
    <b>${k}${order && info.urgent ? ' <em>急</em>' : ''}</b>
    <small ${order ? `class="${color(info)}"` : ''}>${order ? orderStatus(info) : esc(info.name)}</small>
    </button>
    <div class="xl-lane">${conflictBands}
      ${other.map((i) => block(x, i, axis, true)).join('')}
      ${own.map((i) => block(x, i, axis, false)).join('')}
      ${order ? `<i class="xl-due" style="left:${pos(info.due, axis)}"><span>交期 ${clock(info.due)}</span></i>` : ''}
    </div>
  </div>`
}
function gantt(x) {
  const axis = scale(x)
  x.axis = axis
  const order = x.view === 'orders'
  const rows = Object.keys(order ? x.s.orders : x.s.machines)
  const dates = [...new Set(Object.values(x.s.orders).map((r) => r.due))]
  const target = x.s.tasks[x.focus].order
  const due = x.s.orders[target].due
  return `<div class="xl-scroll"><div class="xl-chart ${order ? 'by-order' : ''}" style="--zoom:${x.zoom};--minw:${axis.minWidth * x.zoom}px">
    <div class="xl-grid">${grid(x, axis)}</div>
    <div class="xl-cap"><div class="xl-label">${order ? '订单 / 交付' : '设备 / 工位'}</div><button data-ex="seek" class="xl-axis" title="点选时刻" aria-label="切换到选定时刻"></button></div>
    ${rows.map((k) => lane(x, k, axis)).join('')}
    <div class="xl-overlay">
     ${!order ? `<i class="xl-deadline" style="left:${pos(due, axis)}"><span>${dates.length === 1 ? '交期' : target} ${clock(due)}</span></i>` : ''}
     <svg class="xl-arrows" aria-hidden="true"></svg>
     <i class="xl-needle" style="left:${pos(x.at, axis)}"><b>${clock(x.at)}</b></i>
    </div>
  </div></div>
  <div class="xl-foot"><div class="xl-legend">
   <span class="completed"><i></i>已完工</span><span class="running"><i></i>加工中</span><span class="blocked"><i></i>受阻</span><span class="queued"><i></i>排队</span><span class="pending"><i></i>待开工</span>
   <span class="shadow"><i></i>对照时段</span></div>
   <span class="xl-help">${order ? '竖线为本单交期' : x.track.recipe.seed === 'nominal' ? '异常前计划只读' : '拖动试排 · 实线前序 / 虚线同机'}</span>
   ${chip('hint', 'info', '图例与操作说明')}</div>`
}
function comparison(x) {
  const a = x.track,
    b = x.other
  return `<div class="xd-comparison">
   <div class="xd-metrics">${Object.keys(metrics)
     .sort(
       (a, b) =>
         [
           'urgent_delay',
           'late_orders',
           'total_delay',
           'machine_changes',
           'total_shift',
           'task_changes',
         ].indexOf(a) -
         [
           'urgent_delay',
           'late_orders',
           'total_delay',
           'machine_changes',
           'total_shift',
           'task_changes',
         ].indexOf(b),
     )
     .map((k) => {
       const d = a.metrics[k] - b.metrics[k],
         unit = k === 'late_orders' ? '单' : k.endsWith('changes') ? '项' : '分'
       return `<div><small>${metrics[k]}</small><b>${a.metrics[k]}<small>${unit}</small></b>
     <em class="${d < 0 ? 'safe' : d > 0 ? 'late' : ''}">${d ? signed(d) : '持平'}</em></div>`
     })
     .join('')}</div>
   <div class="xd-table"><div class="xd-row labels"><span>订单</span><span>对照完工</span><span>当前完工</span><span>交期</span><span>变化</span><span>当前结果</span></div>
    ${Object.entries(a.orders)
      .map(([id, o]) => {
        const d = o.end - b.orders[id].end
        return `<button class="xd-row" data-ex="order" data-id="${id}"><strong>${id}${o.urgent ? ' <em>急</em>' : ''}</strong><span>${clock(b.orders[id].end)}</span><b>${clock(o.end)}</b><span>${clock(o.due)}</span><span class="${d < 0 ? 'safe' : d > 0 ? 'late' : ''}">${d ? signed(d) + ' 分' : '—'}</span><span class="${color(o)}">${orderStatus(o)}</span></button>`
      })
      .join('')}</div>
    <p class="xd-description">正数表示比对照更晚或更多。偏移、变更和换机均以课程原计划为基准。${a.calendar !== b.calendar ? '两条轨迹的事件日历不同。' : ''}</p>
  </div>`
}

function eventLog(x) {
  return `<div class="xl-log">
    ${x.track.frames
      .map(
        (f) => `<div data-frame="${f.at}" class="xl-frame ${f.at === x.frame.at ? 'active' : ''}">
      <button class="xl-timestamp" data-ex="goto" data-at="${f.at}">${icon('play', 12)}${clock(f.at)}</button>
      <div>${f.changes.map((v) => `<button class="xl-event ${v.kind}" data-ex="goto" data-at="${f.at}" data-id="${v.task || ''}"><i></i>${esc(v.text)}</button>`).join('')}</div></div>`,
      )
      .join('')}
  </div>`
}
export function charts(x) {
  const showingChart = ['orders', 'machines'].includes(x.view)
  const alternatives = Object.fromEntries(x.choices.filter(([id]) => id !== x.current))
  return `<section class="xl-panel panel">
   <div class="xl-toolbar">
     <div class="segment">${Object.entries(lenses)
       .map(
         ([k, label]) =>
           `<button data-ex="lens" data-id="${k}" aria-pressed="${x.view === k}">${label}</button>`,
       )
       .join('')}</div>
     ${x.view !== 'events' ? `<label class="xl-compare">${icon('balance', 15)} 对照<select id="ex-compare" aria-label="对照方案">${options(alternatives, x.reference)}</select></label>` : ''}
     ${showingChart ? `<div class="xl-zoom">${chip('out', 'minus', '缩小', x.zoom <= 1) + chip('fit', 'fit', '适应窗口') + chip('in', 'plus', '放大', x.zoom >= 5)}</div>` : ''}
   </div>
   ${showingChart ? gantt(x) : x.view === 'events' ? eventLog(x) : x.view === 'parallel' ? '<div class="xs-comparison"></div>' : comparison(x)}
  </section>`
}
// Trace the last observed blocking interval for the order's final operation.
// Only follow resource and dependency edges actually present in the event log.
function blockerPath(x, job) {
  const t = x.track,
    s = x.s,
    nodes = [],
    seen = new Set()
  function visit(i) {
    if (seen.has(i)) return
    seen.add(i)
    const all = t.waits[i] || []
    const wait = all.filter((w) => w.state === 'blocked').at(-1)
    const p = t.plan[i],
      raw = s.before[i]
    if (wait) {
      const prev = wait.by.filter((k) => s.tasks[k]).sort((a, b) => t.plan[b].end - t.plan[a].end)[0]
      const ev = t.events.filter((e) => wait.by.includes(e.id)).sort((a, b) => b.end - a.end)[0]
      let cause = ''
      if (ev && (!prev || ev.end >= t.plan[prev].end)) {
        nodes.push({
          label: ev.target + ' ' + machineStates[ev.kind],
          at: ev.start,
          cls: 'congested',
          i,
          detail: span(ev),
        })
        cause = '等待'
      } else if (prev) {
        visit(prev)
        cause = s.tasks[i].after.includes(prev) ? '等前序' : '同机排队'
      }
      nodes.push({ label: i + ' ' + cause, at: wait.start, detail: wait.reason, i })
    } else if (raw.start !== p.start || p.machine !== raw.machine) {
      nodes.push({
        label: i + ' ' + (raw.machine === p.machine ? '调整开工' : '改派 ' + p.machine),
        at: p.start,
        detail: span(p),
        i,
      })
    }
  }
  visit(t.orders[job].last[0])
  return nodes
}

function impactRoute(x) {
  const t = x.track,
    b = x.other,
    s = x.s
  if (t.recipe.seed === 'nominal')
    return '<div class="xv-route"><span>对照基准</span>异常发生前的课程原计划，不应用本轮故障与推演条件。</div>'
  const changed = Object.keys(t.orders).filter((k) => t.orders[k].delay !== b.orders[k].delay)
  const ranked = Object.keys(t.orders).sort((i, j) => {
    const a = t.orders[i],
      c = t.orders[j]
    return Number(c.urgent && !!c.delay) - Number(a.urgent && !!a.delay) || c.delay - a.delay
  })
  const job =
    ranked.find((k) => t.orders[k].urgent && changed.includes(k)) ||
    ranked.find((k) => t.orders[k].delay && changed.includes(k)) ||
    changed.sort(
      (i, j) =>
        Math.abs(t.orders[j].delay - b.orders[j].delay) - Math.abs(t.orders[i].delay - b.orders[i].delay),
    )[0] ||
    ranked.find((k) => t.orders[k].delay) ||
    s.tasks[x.focus].order
  const final = t.orders[job],
    reference = b.orders[job]
  const shift = final.delay - reference.delay
  let nodes = blockerPath(x, job)
  if (shift < 0) {
    // Improvements are asserted as contrasts, not invented causal links.
    const related = new Set(blockerPath({ track: b, s }, job).map((n) => n.i))
    const moves = Object.keys(t.plan).filter(
      (i) => t.plan[i].machine !== b.plan[i].machine && (related.has(i) || s.tasks[i].order === job),
    )
    const relays = Object.keys(t.plan).filter(
      (i) => s.tasks[i].order === job && t.plan[i].start < b.plan[i].start && !moves.includes(i),
    )
    nodes = moves.map((i) => ({
      label: i + ' 改派 ' + t.plan[i].machine,
      at: t.plan[i].start,
      i,
      detail: span(t.plan[i]),
    }))
    if (relays.length) {
      const i = relays.sort((a, b) => t.plan[a].start - t.plan[b].start)[0]
      nodes.push({
        label:
          i +
          (s.before[i].start === t.plan[i].start && s.before[i].machine === t.plan[i].machine
            ? ' 恢复原时段'
            : ' 较对照早 ' + (b.plan[i].start - t.plan[i].start) + ' 分'),
        at: t.plan[i].start,
        i,
        detail: span(t.plan[i]),
      })
    }
  }
  const blocked = Object.values(t.waits).some((list) => list.some((w) => w.state === 'blocked'))
  if (!nodes.length) {
    const target =
      Object.keys(t.plan).find((i) => s.tasks[i].order === job && t.plan[i].machine !== b.plan[i].machine) ||
      (s.tasks[x.focus].order === job ? x.focus : final.last[0])
    const p = t.plan[target]
    const kind = p.machine !== b.plan[target].machine ? '改派至 ' : '在 '
    nodes.push({ label: target + ' ' + kind + p.machine, at: p.start, i: target, detail: span(p) })
    const live = t.orders[s.tasks[target].order]
    nodes.push({
      label: s.tasks[target].order + ' ' + orderStatus(live),
      at: live.end,
      i: live.last[0],
      detail: clock(live.end) + ' 完工',
      cls: color(live),
    })
  } else
    nodes.push({
      label: job + ' ' + (shift < 0 && !final.delay ? '恢复按期' : orderStatus(final)),
      at: final.end,
      i: final.last[0],
      detail: clock(final.end) + ' 完工',
      cls: final.delay ? 'congested' : 'recovered',
    })
  const tag = shift < 0 ? '交付改善' : final.delay && blocked ? '等待路径' : '执行节点'
  return `<div class="xv-route"><span>${tag}</span>${nodes.map((n) => `<button class="${n.cls || ''}" data-ex="event-path" data-at="${n.at}" data-id="${n.i}" title="${esc(clock(n.at) + ' · ' + n.detail)}">${esc(n.label)}</button>`).join(icon('right', 12))}</div>`
}
export function forecast(x) {
  const t = x.track,
    b = x.other
  const delta = t.metrics.total_delay - b.metrics.total_delay
  return `<div class="xv-forecast">
  <div class="ex-kpis"><button data-ex="lens" data-id="delta" class="ex-go-delta">
    <b class="xv-current">预计交付</b><span><strong>${Object.keys(t.orders).length - t.metrics.late_orders}</strong> / ${Object.keys(t.orders).length} 按期</span>
    <span>总延期 <strong>${t.metrics.total_delay}</strong> 分</span>
    <em title="对照 · ${esc(x.label(x.reference))}" class="${delta < 0 ? 'safe' : delta > 0 ? 'late' : ''}">${delta ? '较' + esc(x.label(x.reference)) + (delta > 0 ? '多 ' : '少 ') + Math.abs(delta) + ' 分' : '与' + esc(x.label(x.reference)) + '持平'}</em>${icon('right', 13)}</button>${priorityNote(x)}</div>
    <div class="xv-impact">${impactRoute(x)}<button class="xv-impact-button" data-ex="lens" data-id="events">${icon('history', 13)}事件记录${icon('right', 12)}</button></div>
  </div>`
}
export function showRequest(x) {
  $('.xl-request')?.remove()
  const caption = $('.xv-current')
  if (caption) caption.textContent = x.preview ? '当前方案交付' : '预计交付'
  if (!x.draft || !x.preview || x.view !== 'machines' || !$('.xl-chart')) return
  const { machine, task, start } = x.draft
  const lane = $('.xl-line[data-lane="' + machine + '"] .xl-lane')
  const finish = start + x.s.tasks[task].duration
  if (!lane || finish <= x.axis.left || start >= x.axis.left + x.axis.width) return
  const ghost = document.createElement('span')
  ghost.className =
    'xl-request' +
    (x.preview.choices.exact.valid ? '' : ' bad') +
    (start > x.axis.left + x.axis.width * 0.79 ? ' end' : '')
  ghost.style.cssText = rectangle(
    { start: Math.max(start, x.axis.left), end: Math.min(finish, x.axis.left + x.axis.width) },
    x.axis,
  )
  ghost.innerHTML = `<i>请求 ${task} · ${clock(start)}</i>`
  lane.append(ghost)
}

export function summaryFooter(x) {
  const { track: t, s } = x
  const o = t.orders[s.tasks[x.focus].order]
  const names = s.tasks[x.focus].order
  const ids = Object.keys(s.tasks)
    .filter((i) => s.tasks[i].order === names)
    .sort((i, j) => t.plan[i].start - t.plan[j].start)
  return `<section class="ex-delivery panel">
  <div class="ex-route">
   <button class="ex-order-focus" data-ex="order" data-id="${names}"><b>${names}</b><small>${esc(s.orders[names].name)}</small></button>
   <div class="ex-chain">${ids.map((i) => `<button data-ex="select" data-id="${i}" aria-pressed="${x.focus === i}"><b>${i}</b> ${methods[s.tasks[i].method]}<small>${t.plan[i].machine} · ${span(t.plan[i])}</small></button>`).join(icon('right', 13))}</div>
   <span class="ex-order-margin ${color(o)}"><b>${orderStatus(o)}</b><small>交期 ${clock(o.due)}</small></span>
  </div></section>`
}
export function redrawLinks(x) {
  const svg = $('.xl-arrows')
  if (!svg || !svg.clientWidth) return
  const parent = svg.getBoundingClientRect()
  const path = []
  const edges = []
  const { track, s, focus } = x
  for (const [i, t] of Object.entries(s.tasks)) {
    for (const j of t.after)
      if (t.order === s.tasks[focus].order || i === focus || j === focus) edges.push([j, i, false])
  }
  const waiting = x.frame.tasks[focus].by || []
  for (const j of waiting)
    if (Object.hasOwn(s.tasks, j) && !s.tasks[focus].after.includes(j)) edges.push([j, focus, true])
  for (const [from, to, indirect] of edges) {
    const el = (i) => $('.xl-block[data-id="' + i + '"]').getBoundingClientRect()
    const a = el(from),
      b = el(to)
    if (!a.width || !b.width) continue
    const x1 = a.right - parent.left - 6,
      y1 = a.top - parent.top
    const x2 = b.left - parent.left + 6,
      y2 = b.top - parent.top
    const dir = y2 > y1 ? 1 : -1
    const v1 = dir > 0 ? y1 + a.height : y1
    const v2 = y2 + (dir > 0 ? 0 : b.height)
    const both = Math.abs(y1 - y2) < 1
    const mid = both ? v1 - 5 : (v1 + v2) / 2
    const shade = indirect ? '#be6b26' : '#007e74'
    const d = `M${x1} ${v1} V${mid} H${x2} V${v2}`
    path.push(`<path d="${d}" stroke="white" stroke-width="3.8" fill="none"/>
     <path d="${d}" stroke="${shade}" stroke-width="1.6" fill="none" ${indirect ? 'stroke-dasharray="4 3"' : ''}/>
     <circle cx="${x1}" cy="${v1}" r="2.3" fill="${shade}"/>
     <path d="M${x2 - 3} ${v2 - dir * 5}l3 ${dir * 5} 3 ${-dir * 5}" fill="${shade}"/>`)
  }
  svg.innerHTML = path.join('')
  adjustTags(x, $('.xl-needle'))
}
function adjustTags(x, needle) {
  const w = needle.parentElement.clientWidth
  const a = needle.offsetLeft
  const due = $('.xl-deadline')
  needle.classList.toggle('end', w - a < 42)
  if (due) {
    due.classList.toggle('coincide', Math.abs(a - due.offsetLeft) < 84)
    due.classList.toggle('near', w - due.offsetLeft < 39)
  }
  for (const tick of $$('.xl-tick')) {
    tick.classList.toggle(
      'occluded',
      Math.abs(tick.offsetLeft - a) < (x.at < 1440 ? 43 : 77) ||
        (!!due && Math.abs(tick.offsetLeft - due.offsetLeft) < 53),
    )
  }
}
export function syncLanes(x, newFrame = false) {
  const needle = $('.xl-needle')
  if (!needle) {
    if (x.view === 'parallel') updateParallel(x)
    if (newFrame && x.view === 'events') {
      $$('.xl-frame').forEach((el) => el.classList.toggle('active', Number(el.dataset.frame) === x.frame.at))
      const active = $('.xl-frame.active'),
        list = $('.xl-log')
      if (active && list && (x.playing || x.revealEvent)) list.scrollTop = active.offsetTop - 12
    }
    return
  }
  needle.style.left = pos(x.at, x.axis)
  $('b', needle).textContent = clock(x.at)
  needle.classList.toggle('near', needle.offsetLeft < 38)
  adjustTags(x, needle)
  for (const btn of $$('.xl-block')) {
    const i = btn.dataset.id,
      p = x.track.plan[i],
      t = x.s.tasks[i]
    const current = x.frame.tasks[i].state
    btn.classList.toggle('queued', !!queueWait(x, i))
    $('.xl-fill', btn).style.width = percent(x.at - p.start, t.duration) + '%'
    if (newFrame || btn.dataset.locked !== locked(x, i)) {
      Object.keys(status).forEach((k) => btn.classList.toggle(k, k === current))
      btn.dataset.locked = locked(x, i)
      const base =
        i +
        ' · ' +
        p.machine +
        ' ' +
        span(p) +
        ' · ' +
        t.order +
        ' ' +
        methods[t.method] +
        ' · ' +
        (queueWait(x, i) ? '同机排队' : status[current])
      btn.setAttribute('aria-label', base)
      btn.title = base + ' · ' + (btn.dataset.locked || (x.view === 'machines' ? '拖动试排' : '选择工序'))
    }
  }
  const area = $('.xl-scroll')
  if (x.playing && area && area.scrollWidth > area.clientWidth) locateLane(x)
  if (newFrame) redrawLinks(x)
}
// Reflow the grid on resize while respecting an operator's own horizontal pan.
export function fitViewport(x) {
  const viewport = $('.xl-scroll')
  const axis = $('.xl-axis')
  if (!axis?.clientWidth || !x.axis || !viewport?.clientWidth) return
  const changedWidth = viewport.clientWidth !== x.viewportWidth
  if (x.axis.space !== axis.clientWidth) {
    const gridNode = $('.xl-grid')
    const thresholds = scale(x, axis.clientWidth)
    if (gridNode && thresholds.step !== x.axis.step) gridNode.innerHTML = grid(x, thresholds)
    Object.assign(x.axis, thresholds)
  }
  if (changedWidth && x.chartAim !== false) locateLane(x, x.chartAim)
  x.viewportWidth = viewport.clientWidth
}
export function locateLane(x, id) {
  const area = $('.xl-scroll')
  if (!area || !area.clientWidth) return
  const target = id ? $('.xl-block[data-id="' + id + '"]') : $('.xl-needle b')
  if (!target) return
  x.chartAim = id || null
  const b = target.getBoundingClientRect(),
    a = area.getBoundingClientRect()
  const label = $('.xl-cap .xl-label')?.offsetWidth || 90
  const left = label + 5
  const right = a.width - 6
  if (b.left < a.left + left || b.right > a.left + right)
    area.scrollLeft += b.left - a.left - Math.max(left, left + (right - left) * 0.44 - b.width / 2)
  x.autoPan = area.scrollLeft
}

// Pointer and precise edits submit identical commands. A ghost never changes the verified track.
export function bindDrag(x) {
  const root = $('.xl-chart')
  if (!root || x.view !== 'machines') return
  root.onpointerdown = (e) => {
    const node = e.target.closest('.xl-block')
    if (!node || e.button !== 0 || !e.isPrimary || node.dataset.locked) return
    const task = node.dataset.id,
      slot = x.track.plan[task]
    const start = { x: e.clientX, y: e.clientY }
    const width = $('.xl-lane').getBoundingClientRect().width
    const scroll = $('.xl-scroll'),
      initialLeft = scroll.scrollLeft
    let ghost,
      proposal,
      initialAt,
      last,
      flying = false
    const lines = $$('.xl-line', root)
    const options = x.s.tasks[task].eligible.filter(
      (m) => (x.track.allow && !x.track.blocked[task]?.includes(m)) || m === x.s.before[task].machine,
    )
    node.setPointerCapture(e.pointerId)
    const move = (p) => {
      if (!flying && Math.hypot(p.clientX - start.x, p.clientY - start.y) < 5) return
      if (!flying) {
        x.pause()
        if (locked(x, task)) return
        initialAt = x.at
        flying = true
        root.classList.add('dragging')
        ghost = document.createElement('div')
        ghost.className = 'xl-ghost'
        ghost.innerHTML = '<span></span>'
        for (const n of lines) n.classList.toggle('available', options.includes(n.dataset.lane))
        node.classList.add('drag-source')
      }
      const windowRect = scroll.getBoundingClientRect()
      if (p.clientX > windowRect.right - 18) scroll.scrollLeft += 14
      if (p.clientX < windowRect.left + 105) scroll.scrollLeft -= 14
      const line = lines.find((n) => {
        const m = n.getBoundingClientRect()
        return p.clientY >= m.top && p.clientY < m.bottom
      })
      if (!line || p.clientX < windowRect.left || p.clientX > windowRect.right) {
        ghost.remove()
        proposal = null
        return
      }
      const machine = line.dataset.lane
      const snap = p.shiftKey ? 1 : 5
      const minutes =
        Math.round(
          (((p.clientX - start.x + scroll.scrollLeft - initialLeft) / width) * x.axis.width) / snap,
        ) * snap
      const aim = Math.max(x.axis.left, slot.start + minutes)
      if (aim === last && proposal?.machine === machine) return
      proposal = { task, machine, start: aim, at: Math.max(x.s.as_of, initialAt) }
      last = aim
      const target = $('.xl-lane', line)
      target.append(ghost)
      const stop = aim + x.s.tasks[task].duration
      const forbidden = !options.includes(machine)
      const collides = (p) => p.start < stop && p.end > aim
      const overlap = Object.entries(x.track.plan).find(
        ([i, p]) => i !== task && p.machine === machine && collides(p),
      )
      const event = x.track.events.find(
        (ev) => (ev.target === machine && collides(ev)) || (ev.target === task && ev.end > aim),
      )
      const previous = x.s.tasks[task].after.find((i) => x.track.plan[i].end > aim)
      const successor = Object.keys(x.s.tasks).find(
        (i) => x.s.tasks[i].after.includes(task) && x.track.plan[i].start < stop,
      )
      const reason = forbidden
        ? '不可改派'
        : aim < proposal.at
          ? '早于决策时刻'
          : event
            ? machineStates[event.kind]
            : overlap
              ? '冲突 ' + overlap[0]
              : previous
                ? '等待 ' + previous
                : successor
                  ? '影响 ' + successor
                  : '松开核对'
      ghost.classList.toggle('bad', reason !== '松开核对')
      ghost.style.cssText = rectangle({ start: aim, end: stop }, x.axis)
      $('span', ghost).textContent = machine + '  ' + clock(aim) + ' · ' + reason
      const hint = $('span', ghost)
      hint.style.left =
        Math.min(0, windowRect.right - ghost.getBoundingClientRect().left - hint.offsetWidth - 4) + 'px'
    }
    const finish = (p, accept) => {
      if (!p || p.pointerId === e.pointerId) {
        node.onpointermove = node.onpointerup = node.onpointercancel = node.onlostpointercapture = null
        window.removeEventListener('keydown', cancel)
        if (node.hasPointerCapture(e.pointerId)) node.releasePointerCapture(e.pointerId)
        if (!flying) return
        root.classList.remove('dragging')
        ghost?.remove()
        for (const n of lines) n.classList.remove('available')
        node.classList.remove('drag-source')
        x.suppressClick = performance.now() + 140
        if (accept && proposal && initialAt === x.at && root.isConnected) x.act(() => x.edit(proposal))
      }
    }
    const cancel = (p) => {
      if (p.key === 'Escape') finish(null, false)
    }
    window.addEventListener('keydown', cancel)
    node.onpointermove = move
    node.onpointerup = (p) => finish(p, true)
    node.onpointercancel = node.onlostpointercapture = (p) => finish(p, false)
  }
}
