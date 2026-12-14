import { $, $$, esc, span, clock, states, methods, icon, iconBtn, machineStates } from './ui.js'
import { drawImpact } from './impact.js'

const loc = (n, b) => (((n - b.left) * 100) / b.range).toFixed(6) + '%'
const coords = (p, b) => `left:${loc(p.start, b)};width:${(((p.end - p.start) * 100) / b.range).toFixed(6)}%`
function scale(vm, plan) {
  const { s, events, zoom } = vm
  const due = [...new Set(Object.values(s.orders).map((o) => o.due))].sort((a, b) => a - b)
  const left = Math.floor(Math.min(s.start, ...events.map((e) => e.start)) / 60) * 60
  const last = Math.max(
    ...Object.values(plan).map((p) => p.end),
    // Keep clock positions stable when previewing competing plans.
    ...Object.values(vm.result?.candidates || {})
      .filter((c) => c.valid)
      .flatMap((c) => Object.values(c.plan).map((p) => p.end)),
    ...Object.values(s.before).map((p) => p.end),
    ...events.map((e) => e.end),
    ...due,
  )
  const range = Math.ceil((last + 38 - left) / 60) * 60
  // Scale the time lane, not the fixed machine column. Long disruptions and small
  // screens need a scrollable baseline even before the first zoom step.
  const shortest = Math.min(...Object.values(s.tasks).map((t) => t.duration))
  const lane =
    Math.min(15000, Math.max(532, Math.ceil(range / 1.6), Math.ceil((range * 25) / shortest))) * zoom
  const labelWidth = last >= 1440 ? 92 : 74
  const step =
    [15, 30, 60, 120, 180, 240, 360, 720, 1440, 2880, 5760, 11520].find(
      (n) => (lane * n) / range >= labelWidth,
    ) || 1440
  return { due, left, range, step, lane }
}
function taskBlock(vm, id, row, b, old = false) {
  const { s, candidate } = vm
  const t = s.tasks[id],
    urgent = s.orders[t.order].priority === 1
  const change = candidate?.changes[id]
  const blocked = !candidate && vm.impact.direct[id] ? ' · 时段受阻' : ''
  const next = Object.keys(s.tasks).filter((k) => s.tasks[k].after.includes(id))
  const dependency =
    [t.after.length && '前序 ' + t.after.join('、'), next.length && '后序 ' + next.join('、')]
      .filter(Boolean)
      .join(' · ') || '无工序依赖'
  const tip = `${id} · ${t.order}  ${methods[t.method]}\n${row.machine}  ${span(row)} · ${t.duration} 分钟\n${old ? '原计划' : states[t.state]}${blocked}${urgent ? ' · 急件' : ''}${!old && change ? ' · 已调整' : ''}\n${dependency}`
  const headroom = !old && vm.result?.headroom?.[vm.choice]?.tasks[id]
  const detail = headroom
    ? `\n开工余量 ${headroom.minutes} 分 · 越界影响 ${headroom.limiting.join('、')}`
    : ''
  const label = `${id}  ${row.machine} ${span(row)} ${old ? '原计划' : states[t.state]}${blocked}`
  return `<button type="button" data-act="task" data-id="${id}" aria-label="${esc(label)} · ${esc(dependency)}"
    data-tip="${esc(tip + detail)}" class="g-block ${blocked ? 'obstructed' : ''} ${old ? 'was' : t.state} ${!old && change ? 'changed' : ''} ${urgent ? 'urgent' : ''}"
    style="${coords(row, b)}"><span>${id.length > 3 ? id.slice(0, -2) + '<wbr>' + id.slice(-2) : id}</span>${!old && urgent ? '<i>急</i>' : ''}${!old ? `<small>${span(row)}</small>` : ''}</button>`
}
function rowTemplate(vm, id, plan, b) {
  const { s, events, candidate } = vm
  const tasks = (p) =>
    Object.keys(p)
      .filter((i) => p[i].machine === id)
      .sort((a, z) => p[a].start - p[z].start)
  const eventsHere = events.filter(
    (e) => e.target === id || (e.kind === 'material' && s.before[e.target]?.machine === id),
  )
  const overlays = eventsHere
    .map((e, k) => {
      const label = `${e.target} ${machineStates[e.kind]} · ${span(e)}`
      return `<button class="g-event ${e.kind}" data-act="calendar" data-id="${e.id}" data-tip="${esc(label)}" aria-label="${esc(label)}" style="${coords(e, b)};--event-row:${k}"><span>${machineStates[e.kind]} ${span(e)}</span></button>`
    })
    .join('')
  return `<div class="g-row" style="--extras:${Math.max(0, eventsHere.length - 1) * 18}px">
    <button class="g-side" data-act="machine" data-id="${id}"><b>${id}</b><small>${esc(s.machines[id].name)}</small></button>
    <div class="g-lane">${overlays}
     ${
       candidate
         ? tasks(s.before)
             .map((i) => taskBlock(vm, i, s.before[i], b, true))
             .join('')
         : ''
     }
     ${tasks(plan)
       .map((i) => taskBlock(vm, i, plan[i], b))
       .join('')}</div></div>`
}
// Keep a dependency component visible for keyboard, touch and side-by-side review.
function tracking(vm) {
  const { s, trace: id, candidate } = vm
  if (!id || !s.tasks[id]) return ''
  const row = (candidate?.plan || s.before)[id]
  const chain = new Set([id])
  const relations = Object.entries(s.tasks).flatMap(([to, t]) => t.after.map((from) => [from, to]))
  for (const k of chain) {
    for (const [a, b] of relations) {
      if (a === k) chain.add(b)
      if (b === k) chain.add(a)
    }
  }
  const edges = relations.filter(([a, b]) => chain.has(a) && chain.has(b))
  const ids = Array.from(chain).sort((a, b) => s.before[a].start - s.before[b].start || a.localeCompare(b))
  return `<div class="tracking" data-current="${id}" data-edges="${esc(JSON.stringify(edges))}">
     <span>${icon('aim', 16)}<b>${s.tasks[id].order}</b></span>
     <span class="trace-chain">${ids.map((k, i) => `${i ? icon('arrow', 13) : ''}<button data-act="locate-task" data-id="${k}" aria-pressed="${id === k}">${k}</button>`).join('')}</span>
     <button class="trace-summary" data-act="task" data-id="${id}">${row.machine} · ${span(row)} ${icon('diagonal', 13)}</button>
     ${iconBtn('clear-trace', 'close', '结束追踪')}</div>`
}
function trackPicker(vm) {
  const { s, candidate } = vm
  const ids = Object.keys(s.tasks).sort(
    (a, b) => Number(!!candidate?.changes[b]) - Number(!!candidate?.changes[a]) || a.localeCompare(b),
  )
  return `<label class="jump-task">${icon('aim', 15)}<select aria-label="定位任务并追踪工序" data-track>
    <option value="">${vm.trace ? '结束追踪' : '定位任务'}</option>
    ${ids.map((id) => `<option value="${id}" ${vm.trace === id ? 'selected' : ''}>${id} · ${s.tasks[id].order}${candidate?.changes[id] ? ' · 已调整' : ''}</option>`).join('')}</select>
    <span>${vm.trace || '定位任务'}</span>${icon('down', 13)}</label>`
}

export function gantt(vm, large = false) {
  const { s, candidate } = vm,
    plan = candidate?.plan || s.before
  const b = scale(vm, plan)
  let ticks = ''
  for (let n = b.left; n < b.left + b.range; n += b.step) {
    const near =
      (Math.abs(n - s.as_of) * b.lane) / b.range < 60 ||
      (b.due.length === 1 && (Math.abs(n - b.due[0]) * b.lane) / b.range < 60)
    ticks += `<div class="g-tick ${near ? 'quiet' : ''}" style="left:${loc(n, b)}"><span>${clock(n)}</span></div>`
  }
  const marks =
    b.due.length === 1
      ? `<div class="marker due" style="left:${loc(b.due[0], b)}"><span>${clock(b.due[0])} 交期</span></div>`
      : ''
  const size = `width:calc(${vm.zoom * 100}% - var(--side)*${vm.zoom - 1});min-width:calc(var(--side) + ${b.lane}px)`
  const grid = `<div class="g-scroll" tabindex="0" aria-label="设备甘特图，可横向滚动">
    <div class="gantt ${candidate ? 'dual' : ''}" style="${size}">
      <div class="g-top"><span>生产设备</span></div>
      <div class="g-axis">${ticks}${marks}<div class="marker present" style="left:${loc(s.as_of, b)}"><span>${clock(s.as_of)} 快照</span></div></div>
      ${Object.keys(s.machines)
        .map((id) => rowTemplate(vm, id, plan, b))
        .join('')}
      ${vm.trace ? '<svg class="pins" aria-hidden="true"></svg>' : ''}
      <svg class="links" aria-hidden="true"></svg>
    </div></div>`
  return `<div class="chart ${large ? 'large' : ''}">
    ${tracking(vm)}${grid}
    <div class="pan-tools" hidden><span>横向滑动查看时段</span>
     <button class="text-button" data-act="locate-now">${icon('clock', 14)}快照</button>
           ${!candidate && Object.keys(vm.impact.direct).length ? `<button class="text-button" data-act="locate-changes">定位受阻 ${icon('arrow', 14)}</button>` : ''}
      ${candidate && Object.keys(candidate.changes).length ? `<button class="text-button" data-act="locate-changes">定位变更 ${icon('arrow', 14)}</button>` : ''}
    </div>
    <div class="legend">${Object.entries(states)
      .map(([k, v]) => `<span><i class="${k}"></i>${v}</span>`)
      .join('')}
    <span><i class="fault"></i>故障</span>${vm.events.some((e) => e.kind !== 'fault') ? '<span><i class="busy"></i>占用 / 受限</span>' : ''}
    ${!candidate && Object.keys(vm.impact.direct).length ? '<span><i class="conflict-key"></i>受阻</span>' : ''}
    ${candidate ? '<span><i class="changed"></i>已调整</span><span><i class="was"></i>上行原计划</span>' : '<span class="chart-help">悬停查看依赖</span>'} ${trackPicker(vm)}
    </div></div>`
}
export function zoomTools(vm, large = false) {
  return `<div class="zoom-actions">${iconBtn('zoom-out', 'minus', '缩小', vm.zoom <= 1 ? 'disabled' : '')}${iconBtn('zoom-fit', 'fit', '还原缩放')}${iconBtn('zoom-in', 'plus', '放大', vm.zoom >= 6 ? 'disabled' : '')}
    ${large ? '' : `<i></i>${iconBtn('expand', 'expand', '展开甘特图')}`}</div>`
}
function resizeChart(vm, act, scope, large) {
  const old = $('.g-scroll', scope)
  if (!old) return
  const marker = $('.present', old).getBoundingClientRect().left
  const side = $('.g-side', old).offsetWidth
  const laneCenter = (old.clientWidth - side) / 2
  const portion = (old.scrollLeft + laneCenter) / $('.g-axis', old).getBoundingClientRect().width
  const focus = marker > old.getBoundingClientRect().left + side && marker < old.getBoundingClientRect().right
  $('.chart', scope).outerHTML = gantt(vm, large)
  $('[data-act="zoom-out"]', scope).disabled = vm.zoom <= 1
  $('[data-act="zoom-in"]', scope).disabled = vm.zoom >= 6
  const updated = $('.g-scroll', scope)
  if (act !== 'zoom-fit') {
    updated.closest('.chart').dataset.focused = 'yes'
    updated.scrollLeft = focus
      ? $('.present', updated).getBoundingClientRect().left - marker
      : portion * $('.g-axis', updated).getBoundingClientRect().width - laneCenter
  }
}
export function zoomAction(vm, act) {
  const large = !!$('#overlay[open] .chart.large')
  const scope = large ? $('#overlay') : $('#board')
  if (!$('.g-scroll', scope)) return
  vm.zoom = act === 'zoom-fit' ? 1 : Math.min(6, Math.max(1, vm.zoom + (act === 'zoom-in' ? 0.5 : -0.5)))
  // Keep the two views and the restored scale in agreement. Leave the expand
  // button in place so closing the dialog can restore keyboard focus.
  resizeChart(vm, act, $('#board'), false)
  if (large) resizeChart(vm, act, scope, true)
  syncPanTools()
  const key = `[data-act="${act}"]:not(:disabled)`
  ;($(key, scope) || $('[data-act="zoom-fit"]', scope))?.focus({ preventScroll: true })
}
const reduceMotion = () => matchMedia('(prefers-reduced-motion: reduce)').matches
export function syncPanTools() {
  drawImpact()
  for (const chart of $$('.chart')) {
    const viewport = $('.g-scroll', chart)
    const width = viewport.clientWidth
    if ($('.tracking', chart) && width && chart.dataset.width !== String(width)) revealTrace(chart)
    else drawTrace(chart)
    chart.dataset.width = String(width)
    $('.pan-tools', chart).hidden = viewport.scrollWidth <= viewport.clientWidth + 1
    if (width && width < 540 && !chart.dataset.focused && !$('.tracking', chart) && $('.obstructed', chart)) {
      locate(chart, true, false)
      chart.dataset.focused = 'yes'
    }
  }
}
export function locate(chart, changes, smooth = true) {
  const viewport = $('.g-scroll', chart)
  if (!viewport.clientWidth || viewport.scrollWidth <= viewport.clientWidth + 1) return
  const axis = $('.g-axis', chart)
  const left = axis.getBoundingClientRect().left
  const width = viewport.clientWidth - $('.g-side', chart).offsetWidth
  const targets = $$(changes ? '.g-block.changed, .g-block.obstructed' : '.present', chart).sort(
    (a, b) => a.getBoundingClientRect().left - b.getBoundingClientRect().left,
  )
  if (!targets.length) return
  const boxes = targets.map((el) => el.getBoundingClientRect())
  let start = boxes[0].left - left,
    end = Math.max(...boxes.map((b) => b.right)) - left
  if (end - start > width - 22) {
    const index = Number(chart.dataset.step || 0) % targets.length
    start = boxes[index].left - left
    end = boxes[index].right - left
    chart.dataset.step = String(index + 1)
    if (smooth) targets[index].focus({ preventScroll: true })
  }
  const spare = width - (end - start)
  viewport.scrollTo({
    left: start - Math.max(spare > 38 ? 33 : 10, spare / 2),
    behavior: smooth && !reduceMotion() ? 'smooth' : 'instant',
  })
}
// Match tasks by identity even when a candidate moves them between machines.
export function captureTasks() {
  if (reduceMotion()) return {}
  return Object.fromEntries(
    $$('#board .g-block:not(.was)').map((t) => [t.dataset.id, t.getBoundingClientRect()]),
  )
}
export function transitionTasks(before) {
  const motions = []
  for (const task of $$('#board .g-block:not(.was)')) {
    const a = before[task.dataset.id],
      b = task.getBoundingClientRect()
    if (!a || !a.width || !b.width) continue
    const dx = a.x - b.x,
      dy = a.y - b.y
    if (Math.abs(dx) + Math.abs(dy) < 2) continue
    motions.push(
      task.animate(
        [
          { transform: `translate(${dx}px,${dy}px)`, opacity: 0.48 },
          { transform: 'translate(0,0)', opacity: 1 },
        ],
        { id: 'plan-change', duration: 340, easing: 'cubic-bezier(.2,.7,.2,1)' },
      ),
    )
  }
  const chart = $('#board .chart')
  if (chart && $('.tracking', chart) && motions.length) {
    const animate = () => {
      if (!chart.isConnected) return
      drawTrace(chart)
      if (motions.some((a) => a.playState === 'running')) requestAnimationFrame(animate)
    }
    animate()
  }
}
function connectors(grid, svg, pairs, before, mark) {
  const root = svg.getBoundingClientRect()
  const find = (k) => $(`.g-block${before ? '.was' : ':not(.was)'}[data-id="${k}"]`, grid)
  let paths = ''
  for (const [from, dest] of pairs) {
    const a = find(from),
      b = find(dest)
    if (!a || !b) continue
    if (mark) {
      a.classList.add(mark)
      b.classList.add(mark)
    }
    const r = a.getBoundingClientRect(),
      q = b.getBoundingClientRect()
    const x = r.right - root.left - 5,
      y = r.top + r.height / 2 - root.top,
      X = q.left - root.left + 5,
      Y = q.top + q.height / 2 - root.top
    const mid = (y + Y) / 2
    paths += `<path d="M${x} ${y} C${x + 14} ${y} ${x + 13} ${mid} ${(x + X) / 2} ${mid} S${X - 13} ${Y} ${X} ${Y}"/><circle cx="${x}" cy="${y}" r="3"/><circle cx="${X}" cy="${Y}" r="3"/>`
  }
  svg.innerHTML = paths
}
function edges(node, s) {
  const grid = node.closest('.gantt'),
    id = node.dataset.id
  const pairs = Object.entries(s.tasks).flatMap(([to, t]) =>
    t.after.filter((from) => to === id || from === id).map((from) => [from, to]),
  )
  connectors(grid, $('.links', grid), pairs, node.classList.contains('was'), 'linked')
}
function drawTrace(chart) {
  const bar = $('.tracking', chart)
  if (!bar || !chart.offsetWidth) return
  const grid = $('.gantt', chart)
  const node = $(`.g-block:not(.was)[data-id="${bar.dataset.current}"]`, grid)
  node.classList.add('located')
  connectors(grid, $('.pins', grid), JSON.parse(bar.dataset.edges), false, 'traced')
}
export function revealTrace(chart, vertical = false) {
  if (!chart) return
  drawTrace(chart)
  const block = $('.located', chart)
  if (!block) return
  const viewport = $('.g-scroll', chart)
  const box = block.getBoundingClientRect()
  const x0 = viewport.getBoundingClientRect().left
  const side = $('.g-side', chart).offsetWidth
  viewport.scrollLeft += box.left + box.width / 2 - x0 - (viewport.clientWidth + side) / 2
  if (vertical) {
    const r = chart.getBoundingClientRect()
    const h = chart.closest('dialog')?.clientHeight || innerHeight
    if (r.height < h - 84) chart.scrollIntoView({ block: 'center', behavior: 'instant' })
    else block.scrollIntoView({ block: 'center', inline: 'nearest', behavior: 'instant' })
  }
}
export function bindTips(getVM) {
  const hint = $('#hint')
  const overlay = $('#overlay')
  let active = null,
    frame = 0
  function hide() {
    if (!active) return
    const grid = active.closest('.gantt')
    active = null
    cancelAnimationFrame(frame)
    hint.hidden = true
    if (hint.parentElement !== document.body) document.body.append(hint)
    if (grid) {
      $$('.linked', grid).forEach((x) => x.classList.remove('linked'))
      $('.links', grid).replaceChildren()
    }
  }
  function position() {
    if (!active) return
    if (!active.isConnected || hint.hidden || !active.getClientRects().length) return hide()
    const box = active.getBoundingClientRect(),
      w = hint.offsetWidth,
      h = hint.offsetHeight
    const center = Math.min(innerWidth - w - 12, Math.max(12, box.left + box.width / 2 - w / 2))
    const above = box.top - h - 10,
      below = box.bottom + 10
    const paths = $$('.links path', active.closest('.gantt')).map((p) => p.getBoundingClientRect())
    // Prefer a free side of the task so the hint doesn't cover the dependency line.
    const choices = [
      [center, above],
      [center, below],
      [box.right + 16, box.top + (box.height - h) / 2],
      [box.left - w - 16, box.top + (box.height - h) / 2],
    ]
    const [left, top] = choices.find(
      ([x, y]) =>
        x >= 10 &&
        x + w <= innerWidth - 10 &&
        y >= 10 &&
        y + h <= innerHeight - 10 &&
        !paths.some((r) => r.bottom > y && r.top < y + h && r.right > x && r.left < x + w),
    ) || [center, above >= 10 ? above : Math.max(10, Math.min(below, innerHeight - h - 10))]
    hint.style.left = left + 'px'
    hint.style.top = top + 'px'
  }
  function draw() {
    if (!active) return
    if (active.isConnected && active.classList.contains('g-block')) edges(active, getVM().s)
    position()
  }
  function resize() {
    syncPanTools()
    draw()
  }
  const observer = new ResizeObserver(resize)
  observer.observe($('#main'))
  observer.observe(overlay)
  window.addEventListener('resize', resize)
  function show(e) {
    const node = e.target.closest('[data-tip]')
    if (!node || node === active || e.pointerType === 'touch') return
    hide()
    active = node
    if (overlay.open) overlay.append(hint)
    hint.textContent = node.dataset.tip
    hint.hidden = false
    // Track moving endpoints only during an in-flight change of plan.
    const moves = node
      .closest('.gantt')
      .getAnimations({ subtree: true })
      .filter((a) => a.id === 'plan-change')
    function track() {
      draw()
      if (active === node && moves.some((a) => a.playState === 'running'))
        frame = requestAnimationFrame(track)
    }
    track()
  }
  function leave(e) {
    // pointerout bubbles when crossing the task number, urgent badge or time label.
    if (!active || e.target.closest('[data-tip]') !== active) return
    if (e.relatedTarget instanceof Node && active.contains(e.relatedTarget)) return
    hide()
  }
  for (const ev of ['pointerover', 'focusin']) document.addEventListener(ev, show)
  for (const ev of ['pointerout', 'focusout']) document.addEventListener(ev, leave)
  document.addEventListener(
    'scroll',
    (e) => {
      if (active && e.target.contains(active)) position()
    },
    true,
  )
  document.addEventListener('click', hide)
  // The dialog's close event can follow restored focus and pointerover on the board.
  overlay.addEventListener(
    'close',
    () => {
      if (overlay.contains(active)) hide()
    },
    true,
  )
  overlay.addEventListener('cancel', hide)
  document.addEventListener('pointerdown', hide, true)
}
