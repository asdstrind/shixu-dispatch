// An order's own margin and a task's effect on downstream orders are different quantities.
import { badge, clock, esc, icon, methods, span, strategies } from './ui.js'

export function deliveryRows(vm) {
  const { s, impact, candidate: c } = vm
  const plan = c?.plan || s.before
  return Object.entries(s.orders)
    .map(([key, o]) => {
      const ids = Object.keys(s.tasks)
        .filter((i) => s.tasks[i].order === key)
        .sort((a, b) => plan[a].start - plan[b].start || a.localeCompare(b))
      const end = Math.max(...ids.map((i) => plan[i].end))
      const margin = o.due - end
      const risk = ids.some((i) => impact.direct[i])
        ? '直接受阻'
        : ids.some((i) => impact.possible.includes(i))
          ? '待核对'
          : ''
      const tone = c
        ? margin < 0
          ? 'late'
          : !margin
            ? 'tight'
            : 'ok'
        : risk === '直接受阻'
          ? 'late'
          : risk
            ? 'tight'
            : 'ok'
      const label = c
        ? margin < 0
          ? '晚 ' + -margin + ' 分'
          : margin
            ? '余 ' + margin + ' 分'
            : '压线按期'
        : risk || '未受阻'
      return { key, o, ids, end, margin, risk, tone, label }
    })
    .sort((a, b) => {
      const rank = { late: 0, tight: 1, ok: 2 }
      return (
        rank[a.tone] - rank[b.tone] ||
        a.o.priority - b.o.priority ||
        a.margin - b.margin ||
        a.key.localeCompare(b.key)
      )
    })
}

export function limits(vm) {
  return vm.result?.headroom?.[vm.choice]?.tasks || {}
}
export function byUrgency(vm) {
  const tasks = limits(vm)
  const score = (i) => Math.min(...tasks[i].limiting.map((j) => vm.s.orders[j].priority))
  return Object.keys(tasks).sort(
    (a, b) =>
      tasks[a].minutes - tasks[b].minutes ||
      score(a) - score(b) ||
      vm.candidate.plan[a].start - vm.candidate.plan[b].start ||
      a.localeCompare(b),
  )
}
export function attention(vm) {
  const rows = deliveryRows(vm)
  const watch = rows.filter((r) => r.tone !== 'ok')
  const tasks = byUrgency(vm)
  const zero = tasks.filter((i) => !limits(vm)[i].minutes)
  const tag = vm.candidate ? (watch.length ? '交付关注' : '全部按期') : watch.length ? '原计划冲突' : '原计划'
  const first = watch[0] || rows[0]
  return `<div class="attention">
    <button class="watch" data-act="track-order" data-id="${first.key}">
    ${icon('flag', 15)}<b>${tag}</b></button>
    ${(watch.length ? watch : [first])
      .map(
        (r) => `<button class="watch-item ${r.tone}" data-act="track-order"
      data-id="${r.key}" title="在订单视图中核对 ${r.key}"><i></i>${r.key}${r.o.priority === 1 ? ' 急' : ''} · ${r.label}</button>`,
      )
      .join('')}
    ${
      tasks.length
        ? `<button class="study-link" data-act="project" data-id="${tasks[0]}">
      ${icon('clock', 15)}开工推演<small>${zero.length ? zero.length + ' 项零余量' : '最小余量 ' + limits(vm)[tasks[0]].minutes + ' 分'}</small>${icon('right', 14)}</button>`
        : `<button class="study-link" data-act="track-order" data-id="${first.key}">查看订单${icon('right', 14)}</button>`
    }
  </div>`
}

function footprint(vm, row, plan, axis) {
  // Split parallel operations into non-overlapping lanes even for branched routes.
  const tracks = []
  const left = (n) => ((100 * (n - axis.lo)) / axis.range).toFixed(5) + '%'
  const bars = row.ids
    .map((i) => {
      const p = plan[i],
        old = vm.s.before[i],
        t = vm.s.tasks[i]
      let y = tracks.findIndex((n) => n <= p.start)
      if (y < 0) y = tracks.length
      tracks[y] = p.end
      const status =
        !vm.candidate && vm.impact.direct[i] ? 'hit' : vm.candidate?.changes[i] ? 'moved' : t.state
      const desc = i + ' · ' + p.machine + ' · ' + span(p)
      return `<button class="route-bar ${status}" title="${desc}" aria-label="${desc}，追踪设备" data-act="locate-task" data-id="${i}"
     style="left:${left(p.start)};width:${(100 * (p.end - p.start)) / axis.range}%;top:${7 + y * 31}px"><span>${i}</span><small>${p.machine}</small></button>
    ${vm.candidate ? `<i class="route-stub" style="left:${left(old.start)};width:${(100 * (old.end - old.start)) / axis.range}%;top:${35 + y * 31}px"></i>` : ''}`
    })
    .join('')
  return `<div class="route-lane" style="height:${15 + tracks.length * 31}px">${bars}
    <i class="route-due" style="left:${left(row.o.due)}"></i></div>`
}
function focusDetail(vm, row) {
  const { s, candidate: c, result: r } = vm
  const plan = c?.plan || s.before
  const { key, ids, o } = row
  const bound = r?.bounds[key]
  const other = c && Object.values(r.candidates).find((p) => p.strategy !== c.strategy && p.valid)
  const diff = other && other.orders[key].end - row.end
  const line = other
    ? `${strategies[other.strategy]} ${clock(other.orders[key].end)} 完工，${!diff ? '两案相同' : '当前方案' + (diff > 0 ? '早' : '晚') + Math.abs(diff) + ' 分钟'}`
    : ''
  return `<section class="route-detail">
    <div class="route-intro"><button class="order-id" data-act="order" data-id="${key}">${key} · ${esc(o.name)} ${icon('diagonal', 13)}</button>
    <span>交期 ${clock(o.due)}</span>${badge(row.label, row.tone === 'late' ? 'red' : row.tone === 'tight' ? 'amber' : 'green')}
    ${line ? `<span>${line}</span>` : ''}</div>
    ${ids
      .map((i) => {
        const t = s.tasks[i],
          p = plan[i],
          h = limits(vm)[i]
        const why = c
          ? c.reasons[i].join('')
          : vm.impact.direct[i]
            ? '原计划与异常冲突。'
            : vm.impact.possible.includes(i)
              ? '检查前序和原机队列。'
              : t.protected
                ? '已完成或执行中，保持原时段。'
                : '原时段未直接受阻。'
        return `<div class="route-op"><button data-act="locate-task" data-id="${i}">${icon('aim', 14)}${i}</button>
       <div><b>${methods[t.method]} · ${p.machine}　${span(p)}</b><p>${esc(why)}</p></div>
       ${h ? `<button data-act="project" data-id="${i}">开工余量 ${h.minutes} 分 ${icon('right', 13)}</button>` : ''}</div>`
      })
      .join('')}
    ${bound?.delay ? `<p class="route-floor">${esc(bound.explanation)}</p>` : ''}
  </section>`
}
export function orderAxis(vm) {
  const { s, candidate: c } = vm
  const plan = c?.plan || s.before
  const rows = deliveryRows(vm)
  const active = rows.find((r) => r.key === vm.orderFocus) || rows[0]
  const first = byUrgency(vm)[0]
  const lo = s.start
  const end = Math.max(
    ...rows.map((r) => Math.max(r.o.due, r.end)),
    ...Object.values(s.before).map((p) => p.end),
    ...Object.values(vm.result?.candidates || {})
      .filter((p) => p.valid)
      .flatMap((p) => Object.values(p.orders).map((o) => o.end)),
  )
  const range = Math.ceil((end - lo + 15) / 60) * 60
  const step = [60, 120, 180, 240, 360, 720, 1440, 4320, 8640, 21600].find((n) => range / n <= 7)
  const ticks = []
  for (let n = lo; n < lo + range; n += step)
    if (n === lo || lo + range - n > step * 0.55)
      ticks.push(`<span style="left:${(100 * (n - lo)) / range}%">${clock(n)}</span>`)
  return `<div class="route-overflow" tabindex="0" aria-label="订单交付时间轴">
    <div class="routes" style="--unit:${(100 * step) / range}%;min-width:${end >= 1440 ? 860 : 628}px">
      <div class="route-row route-head"><span>订单 / 交期</span><div>${ticks.join('')}<span class="route-end">${clock(lo + range)}</span></div><span>${c ? '预计' : '原定'}完工</span></div>
      ${rows
        .map(
          (row) => `<div class="route-row ${row.tone} ${active.key === row.key ? 'chosen' : ''}">
       <button data-act="track-order" data-id="${row.key}" aria-pressed="${active.key === row.key}"><b>${row.key}${row.o.priority === 1 ? '<em class="urgent-flag">急</em>' : ''}</b><small>${clock(row.o.due)}</small></button>
       ${footprint(vm, row, plan, { lo, range })}
       <button data-act="track-order" data-id="${row.key}"><b>${clock(row.end)}</b><small>${row.label}</small></button>
      </div>`,
        )
        .join('')}
    </div></div>
    <div class="route-key"><span>竖线为各单交期${c ? ' · 灰线为原时段' : ''}</span>
    ${first ? `<button data-act="project" class="text-button" data-id="${first}">${icon('clock', 14)}开工推演 ${icon('right', 13)}</button>` : '<span>点订单核对，点工序定位设备</span>'}</div>
    ${focusDetail(vm, active)}`
}
