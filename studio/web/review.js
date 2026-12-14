// A view over both verified receipts. The UI never re-ranks or manufactures a candidate.
import { badge, esc, icon, clock, span, strategies, metrics, modal, table } from './ui.js'

const unit = (id) => (id === 'late_orders' ? '单' : id.endsWith('changes') ? '项' : '分钟')
const sign = (d) => (d > 0 ? '+' + d : String(d))
const methods = Object.keys(strategies)
const facts = (r) => {
  const best = r.candidates[r.recommended]
  const other = r.candidates[methods.find((k) => k !== r.recommended)]
  const key = r.decision.criterion
  if (!other.valid)
    return { best, other, key, title: '仅' + strategies[best.strategy] + '可选', detail: other.reason }
  if (key === 'tie') return { best, other, key, title: '六项指标相同', detail: '优先保留原设备和队列顺序。' }
  const gap = other.metrics[key] - best.metrics[key]
  const title = {
    urgent_delay: '急单少延期 ' + gap + ' 分钟',
    late_orders: '少 ' + gap + ' 单延期',
    total_delay: '总延期减少 ' + gap + ' 分钟',
    machine_changes: '少换机 ' + gap + ' 项',
    total_shift: '开工偏移减少 ' + gap + ' 分钟',
    task_changes: '少变更 ' + gap + ' 项任务',
  }[key]
  const same = r.priority.slice(0, r.priority.indexOf(key))
  const costs = Object.entries(best.orders)
    .map(([id, o]) => [id, o.delay - other.orders[id].delay])
    .filter(([, delta]) => delta > 0)
  const cost = costs.length
    ? '代价是 ' + costs.map(([id, delta]) => id + ' 多延期 ' + delta + ' 分钟').join('、') + '。'
    : ''
  const detail =
    (same.length ? same.map((k) => metrics[k]).join('、') + '相同。' : '') +
    '按 D07 比较' +
    metrics[key] +
    '，' +
    strategies[best.strategy] +
    '为 ' +
    best.metrics[key] +
    ' ' +
    unit(key) +
    '，' +
    strategies[other.strategy] +
    '为 ' +
    other.metrics[key] +
    ' ' +
    unit(key) +
    '。' +
    cost
  return { best, other, key, title, detail, cost }
}
export function rationale(result) {
  const { title, other, cost, detail } = facts(result)
  return `<button data-act="differences" class="rationale">
    <span>${icon('balance', 17)}<span class="criterion">${esc(title)}</span>
    <span class="trade">${esc(other.valid ? cost || '与' + strategies[other.strategy] + '相比' : detail)}</span></span>
    <b>${other.valid ? '查看差异' : '查看依据'}${icon('right', 15)}</b></button>`
}
function deliveryGraph(s, candidates) {
  const items = Object.keys(s.orders)
    .map((id) => {
      const a = candidates.right_shift.orders[id],
        b = candidates.substitute.orders[id]
      return { id, a, b, changed: a.end !== b.end }
    })
    .sort(
      (a, b) =>
        Number(b.changed) - Number(a.changed) ||
        Number(b.a.urgent) - Number(a.a.urgent) ||
        a.id.localeCompare(b.id),
    )
  const hi = Math.max(...items.flatMap(({ a, b }) => [a.due, a.end, b.end]))
  const lo = Math.min(s.as_of, ...items.flatMap(({ a, b }) => [a.due, a.end, b.end]))
  const at = (n) => 3 + (94 * (n - lo)) / Math.max(1, hi - lo)
  const end = (o) =>
    `<span class="finish"><b>${clock(o.end)}</b><small class="${o.delay ? 'late-text' : 'success'}">${o.delay ? '晚 ' + o.delay + ' 分' : o.end === o.due ? '准点' : '提前 ' + (o.due - o.end) + ' 分'}</small></span>`
  const label = (a, b) =>
    a.end === b.end
      ? '完工时刻相同'
      : (a.end < b.end ? '右移' : '替代') + '早 ' + Math.abs(a.end - b.end) + ' 分'
  return `<section class="delivery-graph">
    <div class="finish-head"><span>订单 / 交期</span><span><i class="dot shift"></i>任务右移</span>
     <div><span>${clock(lo)}</span><span>虚线为交期</span><span>${clock(hi)}</span></div><span><i class="dot swap"></i>设备替代</span></div>
    ${items
      .map(
        ({ id, a, b, changed }) => `<div class="finish-row ${changed ? 'differs' : ''}">
      <span class="due-label"><b>${id} ${a.urgent ? '<i class="urgent-flag">急</i>' : ''}</b><small>${clock(a.due)}</small></span>
      ${end(a)}<div class="finish-visual" aria-label="${label(a, b)}" title="${label(a, b)}">
      <div class="finish-track"><i style="left:${at(Math.min(a.end, b.end))}%;width:${Math.abs(at(a.end) - at(b.end))}%"></i>
      <em style="left:${at(a.due)}%"></em>
      <span class="dot shift" style="left:${at(a.end)}%"></span>
      <span class="dot swap" style="left:${at(b.end)}%"></span></div>
      <small>${label(a, b)}</small></div>${end(b)}</div>`,
      )
      .join('')}
    </section>`
}
function changes(s, plans) {
  const ids = Object.keys(s.before).filter((i) => plans.some((p) => p.changes[i]))
  if (!ids.length) return '<p class="subtext">本次无需调整任务。</p>'
  const slot = (row, before) =>
    `<span class="compare-slot ${before && row.machine !== before.machine ? 'emphasis' : ''}"><b>${row.machine}</b> ${span(row)}</span>`
  return table(
    ['任务', '原计划', ...plans.map((p) => strategies[p.strategy])],
    ids.map((i) => {
      const cells = plans.map((p) => {
        const change = p.changes[i]
        return change
          ? slot(p.plan[i], s.before[i]) +
              `<small>${change.reassigned ? '换机 · ' : ''}开工 ${sign(change.shift)} 分</small>`
          : '<span class="subtext">保持原计划</span>'
      })
      return [
        `<button class="task-id" data-act="locate-task" data-id="${i}" title="回到甘特图定位 ${i}">${i} ${icon('diagonal', 12)}</button>`,
        slot(s.before[i]),
        ...cells,
      ]
    }),
    'compare-tasks',
  )
}
export function differences(vm) {
  const { result: r, s } = vm
  const { best, other, key, title, detail } = facts(r)
  const plans = methods.map((k) => r.candidates[k]).filter((c) => c.valid)
  const split = r.priority.indexOf(key)
  const audit = r.priority.map((k, i) => {
    const state = !other.valid
      ? '单方案'
      : i === split
        ? badge('决定推荐', 'green')
        : split < 0 || i < split
          ? '相同'
          : '后续指标'
    return [
      `<span class="rank">${i + 1}</span>${metrics[k]} / ${unit(k)}`,
      ...plans.map((c) =>
        i === split && c === best ? `<b class="success">${c.metrics[k]}</b>` : c.metrics[k],
      ),
      state,
    ]
  })
  modal(
    '方案比较依据',
    `<div class="review-intro">
    <div class="review-mark">${icon('balance', 24)}</div>
    <div><strong>${strategies[best.strategy]} · ${esc(title)}</strong><p>${esc(detail)}</p></div>
    </div>
    <details class="review-rule" ${other.valid ? '' : 'open'}><summary>按优先级核对 ${r.priority.length} 项指标</summary>
      ${table(['评价顺序', ...plans.map((p) => strategies[p.strategy]), '比较'], audit)}
      <p class="subtext">逐项比较，优先取更小的值。遇到第一处差异即可确定推荐。<br>已通过独立验证的候选才参与比较。</p></details>
    ${other.valid ? `<h3>订单完工时刻</h3>${deliveryGraph(s, r.candidates)}` : ''}
    <h3>任务调整明细</h3>${changes(s, plans)}
    <div class="review-foot"><small>${s.ref} · 仅预览，不改写推荐</small><div class="flex">${plans.map((p) => `<button class="${p === best ? 'primary' : 'small-button'}" data-act="review-choice" data-id="${p.strategy}">查看${strategies[p.strategy]}${icon('arrow', 14)}</button>`).join('')}</div></div>`,
    'wide review',
  )
}
