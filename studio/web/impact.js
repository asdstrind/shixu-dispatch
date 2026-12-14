import { $, $$, badge, esc, icon, span, tinyTask } from './ui.js'

const via = { queue: '原机队列', dependency: '工序依赖' }
function node(vm, id) {
  const { s, candidate, impact } = vm
  const direct = !!impact.direct[id],
    diff = candidate?.changes[id]
  const p = candidate?.plan[id] || s.before[id]
  const status = candidate
    ? diff
      ? diff.reassigned
        ? '改派'
        : (diff.shift > 0 ? '+' : '') + diff.shift + ' 分'
      : '保留'
    : direct
      ? '受阻'
      : '待核对'
  const sources = impact.links.filter((e) => e.to === id)
  const desc = sources.map((e) => `${via[e.via]}来自 ${e.from}`).join('，')
  return `<button class="impact-node ${direct ? 'origin' : ''} ${diff ? 'adjusted' : candidate ? 'kept' : ''}"
    data-act="task" data-id="${id}" aria-label="${id} ${status} ${p.machine} ${span(p)} ${desc}">
    <span><b>${id}</b><small>${status}</small></span>
    <strong>${p.machine} · ${s.tasks[id].order}</strong><span>${span(p)}</span></button>`
}

export function impactGraph(vm) {
  const { s, candidate, impact } = vm
  const ids = [...Object.keys(impact.direct), ...impact.possible].sort(
    (a, b) => s.before[a].start - s.before[b].start || a.localeCompare(b),
  )
  if (!ids.length) return '<p class="notice">原计划中没有直接受阻的工序。</p>'
  const layers = [],
    level = {}
  // The baseline is a positive-duration topological order for both link types.
  for (const id of ids) {
    const n = Math.max(0, ...impact.links.filter((e) => e.to === id).map((e) => level[e.from] + 1))
    level[id] = n
    ;(layers[n] ??= []).push(id)
  }
  const count = Object.keys(impact.direct).length
  const info = candidate
    ? '实际调整 ' + Object.keys(candidate.changes).length + ' 项'
    : '可能传递 ' + impact.possible.length + ' 项'
  const heading = `<div class="impact-summary"><b>直接受阻 ${count} 项</b>${icon('arrow', 14)}<b>${info}</b></div>`
  const details = ids
    .map((id) => {
      const t = s.before[id],
        p = candidate?.plan[id]
      const causes = impact.links.filter((e) => e.to === id).map((e) => via[e.via] + ' · ' + e.from)
      for (const ev of impact.direct[id] || []) {
        const row = vm.events.find((x) => x.id === ev)
        causes.unshift(row ? row.target + ' · ' + span(row) + ' 受限' : '原设备不可用')
      }
      return `<div class="impact-reason">${tinyTask(id)}<div><b>${causes.map(esc).join('，')}</b>
      <p>原定 ${t.machine} ${span(t)}${p && candidate.changes[id] ? ' → ' + p.machine + ' ' + span(p) : ''}。${candidate ? esc(candidate.reasons[id].join('')) : ''}</p></div>
      <button data-act="locate-task" data-id="${id}" class="text-button" title="在甘特图追踪 ${id}" aria-label="在甘特图追踪 ${id}">${icon('aim', 17)}</button></div>`
    })
    .join('')
  return `<section class="impact-graph">
   <div class="impact-header">${heading}
   <div class="edge-key">${Object.entries(via)
     .filter(([type]) => impact.links.some((e) => e.via === type))
     .map(([type, title]) => `<span class="${type}">${title}</span>`)
     .join('')}</div></div>
   <div class="flow-grid" data-pairs="${esc(JSON.stringify(impact.links))}">
   ${layers.map((group) => `<div class="flow-stage">${group.map((id) => node(vm, id)).join('')}</div>`).join('')}
   <svg class="flow-lines" aria-hidden="true"></svg></div>
   <p class="subtext">橙色圆点标出原计划中的直接冲突。连线表示可能的影响路径。${candidate ? '节点显示当前方案的实际安排。' : '点击任务查看原时段与可用窗口。'}</p>
   <details class="impact-list"><summary>逐项查看传播依据 ${badge(ids.length + ' 项')}</summary>${details}</details>
   </section>`
}
export function drawImpact() {
  const grid = $('#board .flow-grid')
  if (!grid?.offsetWidth) return
  const svg = $('.flow-lines', grid),
    base = svg.getBoundingClientRect()
  const vertical = getComputedStyle(grid).flexDirection === 'column'
  const nodes = new Map($$('.impact-node', grid).map((n) => [n.dataset.id, n.getBoundingClientRect()]))
  const anchor = (r, from) =>
    vertical
      ? [(r.left + r.right) / 2 - base.left, (from ? r.bottom : r.top) - base.top]
      : [(from ? r.right : r.left) - base.left, (r.top + r.bottom) / 2 - base.top]
  svg.innerHTML = JSON.parse(grid.dataset.pairs)
    .map((e) => {
      const [x, y] = anchor(nodes.get(e.from), true),
        [a, b] = anchor(nodes.get(e.to), false)
      const dx = vertical ? 0 : (a - x) * 0.5,
        dy = vertical ? (b - y) * 0.5 : 0
      return `<g class="${e.via}"><path d="M ${x} ${y} C ${x + dx} ${y + dy} ${a - dx} ${b - dy} ${a} ${b}"/>
     <path class="arrow-head" d="M-7 -3.8 L0 0 L-7 3.8 Z" transform="translate(${a} ${b}) rotate(${vertical ? 90 : 0})"/></g>`
    })
    .join('')
}
