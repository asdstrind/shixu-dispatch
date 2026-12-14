import {
  $,
  $$,
  api,
  badge,
  clock,
  close,
  esc,
  eventLabel,
  icon,
  modal,
  options,
  strategies,
  table,
  toast,
} from './ui.js'

import { policySummary, confirmedText } from './policy.js'
const latest = (spans) => spans.at(-1)?.last
const stateName = { safe: '全部按期', late: '普通订单延期', urgent: '急单延期' }
const palette = { safe: '#0f8a75', late: '#d68626', urgent: '#cd5339' }
function condition(row) {
  const metrics = row.metrics[row.strategy]
  return metrics.urgent_delay ? 'urgent' : metrics.late_orders ? 'late' : 'safe'
}
function axis(study) {
  const { points, first, last, risk } = study
  const get = (p, key) => p.metrics[p.strategy][key]
  const high = Math.max(...points.map((p) => get(p, 'total_delay')), 1)
  const line = (key) =>
    points
      .map(
        (p, i) =>
          (i ? 'L' : 'M') +
          (((p.minute - first) * 600) / Math.max(1, last - first)).toFixed(1) +
          ',' +
          (95 - (get(p, key) * 84) / high).toFixed(1),
      )
      .join('')
  const gradient = risk
    .map(
      (v) =>
        `${palette[v.value]} ${((v.first - first) / points.length) * 100}% ${((v.last + 1 - first) / points.length) * 100}%`,
    )
    .join(',')
  return `<div class="study-axis">
    <div class="study-legend"><span>总延期</span><span>急单延期</span><small>最高 ${Math.max(...points.map((p) => get(p, 'total_delay')))} 分钟</small></div>
    <div class="study-graph">
      <svg viewBox="0 0 600 103" preserveAspectRatio="none" aria-hidden="true">
        <path d="M0 11H600M0 53H600M0 95H600" stroke="#cddcde" stroke-dasharray="3 4"/>
        <path d="${line('total_delay')} L600 95 H0 Z" fill="#daedfc" fill-opacity=".7"/>
        <path d="${line('total_delay')}" stroke="#3577c8" stroke-width="2.4" vector-effect="non-scaling-stroke" fill="none"/>
        <path d="${line('urgent_delay')}" stroke="#bd5b21" stroke-width="2" stroke-dasharray="6 4" vector-effect="non-scaling-stroke" fill="none"/></svg>
      <i class="study-marker"></i>
      <input id="study-slider" type="range" aria-label="假设恢复时刻" min="${first}" max="${last}" step="1" style="--risk:linear-gradient(90deg,${gradient})">
    </div><div class="line-title"><small>${clock(first)}</small><small>${clock(last)}</small></div>
    <div class="study-intervals">${risk.map((row) => `<button data-minute="${row.last}" title="定位到区间末分钟"><i style="background:${palette[row.value]}"></i>${stateName[row.value]} · ${clock(row.first)}–${clock(row.last)}</button>`).join('')}</div></div>`
}
function compare(row) {
  const rows = Object.entries(strategies).map(([k, title]) => {
    const m = row.metrics[k]
    const label = `<b>${title}</b> ${k === row.strategy ? badge('优先', 'green') : ''}`
    if (!m) return [label, '—', '—', '—', '—']
    return [
      label,
      m.urgent_delay + ' 分',
      m.late_orders + ' 单',
      m.total_delay + ' 分',
      m.machine_changes + ' 项',
    ]
  })
  return table(['策略', '急单延期', '延期订单', '总延期', '换机'], rows)
}
function show(study, slot, run, selected, alternate) {
  const { event, first, last } = study,
    limit = latest(study.all_on_time)
  const prompt =
    limit == null
      ? '区间内没有全部按期的局部方案'
      : study.all_on_time.length > 1 || study.all_on_time[0].first !== first
        ? '全部按期的恢复区间为 ' +
          study.all_on_time.map((x) => clock(x.first) + '–' + clock(x.last)).join('、')
        : limit === last
          ? '测算至 ' + clock(last) + ' 仍可全部按期'
          : '全部按期需在 ' + clock(limit) + ' 或更早恢复'
  const canJump = event.end <= last && event.end >= first
  const other = alternate && latest(alternate.all_on_time)
  const difference = other != null && limit != null ? limit - other : null
  const change =
    difference == null
      ? ''
      : difference === 0
        ? '，边界相同'
        : `，当前选择${difference > 0 ? '多出' : '减少'} ${Math.abs(difference)} 分钟`
  const detail = alternate
    ? `<p class="study-contrast">${alternate.allow ? '允许设备替代' : '仅用原设备'}${other != null ? '的最晚按期恢复时刻为 ' + clock(other) : '时没有全部按期方案'}${change}。</p>`
    : ''
  slot.innerHTML = `<div class="study-title"><strong>${prompt}</strong><small>${esc(policySummary(study))}</small>${detail}</div>
    <div class="study-selection"><span>假设恢复</span><button class="icon-button" data-delta="-1" aria-label="提前一分钟">${icon('minus', 16)}</button>
    <output id="study-time" for="study-slider"></output><button class="icon-button" data-delta="1" aria-label="延后一分钟">${icon('plus', 16)}</button>
    <div id="study-risk" role="status"></div></div>
    ${axis(study)}
    <div class="study-shortcuts">
      ${canJump ? `<button class="small-button" data-minute="${event.end}">当前预测 ${clock(event.end)}</button>` : ''}
      ${limit != null && limit < last ? `<button class="small-button" data-minute="${limit}">按期边界 ${clock(limit)}</button>` : ''}
    </div><div id="study-table"></div>
    <p class="subtext">仅改变故障结束时刻，从故障后第 1 分钟测算至最晚交期或下次同类故障。区间含两端。已检查 ${study.checked} 个候选，剔除 ${study.rejected} 个。未改变当前计划。</p>
    <div class="study-footer"><button class="small-button" data-act="execution-recovery" id="study-continue">${icon('branch',15)}在沙盘重算</button><button id="study-fill" class="primary">填入对话 ${icon('arrow', 15)}</button></div>
    <p id="study-error" class="danger-link" role="alert" hidden></p>`
  const slider = $('#study-slider', slot)
  function draw(n) {
    const value = Math.min(last, Math.max(first, n))
    slider.value = String(value)
    slider.setAttribute('aria-valuetext', clock(value))
    const p = study.points[value - first]
    Object.assign($('#study-continue', slot).dataset, {
      event: event.id, end: String(value), allow: String(study.allow),
      blocked: JSON.stringify(study.blocked || {}), strategy: p.strategy, expected: JSON.stringify(p.metrics),
    })
    $('#study-time', slot).value = clock(value)
    const kind = condition(p)
    $('#study-risk', slot).innerHTML = badge(
      stateName[kind],
      kind === 'safe' ? 'green' : kind === 'late' ? 'amber' : 'red',
    )
    $('.study-marker', slot).style.left = ((value - first) / Math.max(1, last - first)) * 100 + '%'
    $('#study-table', slot).innerHTML = compare(p)
    for (const b of $$('[data-delta]', slot))
      b.disabled = value + Number(b.dataset.delta) > last || value + Number(b.dataset.delta) < first
    for (const b of $$('[data-minute]', slot))
      b.setAttribute('aria-pressed', Number(b.dataset.minute) === value)
    $('#study-error', slot).hidden = true
  }
  for (const b of $$('[data-delta]', slot))
    b.onclick = () => draw(Number(slider.value) + Number(b.dataset.delta))
  for (const b of $$('[data-minute]', slot)) b.onclick = () => draw(Number(b.dataset.minute))
  slider.oninput = () => draw(Number(slider.value))
  draw(selected ?? event.end)
  $('#study-fill', slot).onclick = async () => {
    slot.inert = true
    try {
      const text = await confirmedText(run, study, { ...event, end: Number(slider.value) })
      if (!slot.isConnected || !slider.isConnected || !$('#overlay').open) return
      close()
      const q = $('#query')
      q.value = text
      q.dispatchEvent(new Event('input', { bubbles: true }))
      q.focus()
      toast('已填入假设时刻，请核对后发送。')
    } catch (error) {
      const errorNode = $('#study-error', slot)
      if (errorNode) {
        errorNode.textContent = error.message
        errorNode.hidden = false
      }
    } finally {
      slot.inert = false
    }
  }
}
export function recovery(vm) {
  const run = vm.run
  const choices = Object.fromEntries(
    run.result.intent.events.filter((e) => e.kind === 'fault').map((e) => [e.id, eventLabel(e)]),
  )
  modal(
    '恢复时间推演',
    `<label class="study-device">故障时段<select id="study-event">${options(choices, run.result.recovery?.event.id)}</select></label><div class="policy-switch study-mode" aria-label="假设换机范围"><button data-study="allow">${icon('swap', 16)}允许设备替代</button><button data-study="keep">${icon('lock', 15)}仅用原设备</button></div><div id="study-content" aria-live="polite"></div>`,
    'recovery',
  )
  const picker = $('#study-event'),
    slot = $('#study-content')
  const buttons = $$('[data-study]')
  const measurements = new Map()
  let allow = (run.result.recovery || run.result.intent).allow
  const refresh = async (keepTime = false) => {
    const event = picker.value
    const selected = keepTime && $('#study-slider', slot) ? Number($('#study-slider', slot).value) : null
    const key = event + ':' + allow
    picker.disabled = true
    for (const b of buttons) {
      b.disabled = true
      b.setAttribute('aria-pressed', (b.dataset.study === 'allow') === allow)
    }
    slot.setAttribute('aria-busy', 'true')
    slot.innerHTML = `<p class="flex"><span class="spinner"></span>正在逐分钟试算并验证…</p>`
    try {
      const study = measurements.get(key) || (await api('runs/' + run.id + '/recovery', { event, allow }))
      if (!slot.isConnected || !$('#overlay').open) return
      measurements.set(key, study)
      show(study, slot, run, selected, measurements.get(event + ':' + !allow))
    } catch (error) {
      slot.innerHTML = `<p class="danger-link" role="alert">${esc(error.message)}</p>`
    } finally {
      picker.disabled = false
      for (const b of buttons) b.disabled = false
      slot.removeAttribute('aria-busy')
    }
  }
  for (const b of buttons)
    b.onclick = () => {
      allow = b.dataset.study === 'allow'
      refresh(true)
    }
  picker.onchange = () => refresh()
  return refresh()
}
