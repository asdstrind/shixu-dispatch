import { $, $$, api, badge, clock, esc, icon, modal, options, span, strategies } from './ui.js'
import { byUrgency } from './delivery.js'

const optionTitle = (vm, i) => {
  const row = vm.candidate.plan[i]
  const limit = vm.result.headroom?.[vm.choice]?.tasks[i]
  return i + ' · ' + row.machine + ' · ' + clock(row.start) + (limit ? '　余量 ' + limit.minutes + ' 分' : '')
}
function outcomes(vm, study) {
  const { candidate, s, events } = vm
  const moves = Object.entries(study.moves).sort(([, a], [, b]) => a.start - b.start)
  const orders = Object.entries(study.orders).sort(([, a], [, b]) => b.extra - a.extra)
  const lo = Math.min(...moves.map(([i]) => candidate.plan[i].start))
  const hi = Math.max(...moves.map(([, v]) => v.end))
  const slot = (r) =>
    `left:${(100 * (r.start - lo)) / (hi - lo)}%;width:${(100 * (r.end - r.start)) / (hi - lo)}%`
  const strip = (i, move) => {
    const old = candidate.plan[i]
    const blocks = events.filter((e) => move.waits.includes(e.id))
    return `<span class="move-strip" aria-hidden="true">
      <i style="${slot(old)}"></i>${blocks.map((b) => `<em style="${slot(b)}"></em>`).join('')}
      <b style="${slot(move)}"></b></span>`
  }
  const reason = (i, move) => {
    const text =
      i === study.task
        ? ['指定推迟']
        : Object.entries(move.parents).map(([j, via]) => (via === 'queue' ? '同机等待 ' : '工序依赖 ') + j)
    for (const id of move.waits) {
      const e = events.find((v) => v.id === id)
      text.push('避开 ' + (e ? e.target + ' ' + span(e) : id))
    }
    return esc(text.join(' · '))
  }
  return `<div class="sim-total">${icon('branch', 17)}
      <strong>${study.extra ? '总延期增加 ' + study.extra + ' 分钟' : '各单延期均不增加'}</strong>
      <span>${moves.length} 项任务顺延 · ${orders.length} 单完工变化</span></div>
      ${moves.length ? `<div class="move-axis"><small>${clock(lo)}</small><span>上行原时段 · 下行推演</span><small>${clock(hi)}</small></div>` : ''}
      <div class="move-list">
      ${moves
        .map(
          ([i, move]) => `<div><b>${i}<small>${s.tasks[i].order}</small></b>
        <span>${span(candidate.plan[i])} ${icon('arrow', 14)} <b>${span(move)}</b><small>${reason(i, move)}</small></span>
        ${strip(i, move)}<strong>+${move.shift} 分</strong></div>`,
        )
        .join('')}
      </div>
      ${
        orders.length
          ? `<div class="shifted-orders">${orders
              .map(
                ([j, o]) => `<div>
        <b>${j}</b><span>完工 ${clock(o.end)} · 交期 ${clock(s.orders[j].due)}</span>
        ${o.extra ? badge('多延 ' + o.extra + ' 分', 'red') : badge('延期不变', 'green')}</div>`,
              )
              .join('')}</div>`
          : ''
      }
      <details class="sim-meta"><summary>${icon('verify', 14)}队列、工时与日历复核通过</summary>
      <p>按当前方案的设备顺序和工序依赖顺延，各项不提前。避开故障和占用，整批放入最早连续窗口。每次只推迟所选任务，其他变化由约束传递。</p>
      <p>原方案摘要</p><code>${study.plan_sha256}</code>
      <p>推演摘要</p><code>${study.projection_sha256}</code></details>`
}

export function projection(vm, id, initial) {
  const { sourceRun: run, choice, candidate, result } = vm
  const ids = byUrgency(vm)
  if (!ids.length) ids.push(...Object.keys(vm.s.tasks).filter((i) => !vm.s.tasks[i].protected))
  const list = Object.fromEntries(ids.map((i) => [i, optionTitle(vm, i)]))
  modal(
    '开工推演',
    `<div class="sim-context">
    ${badge(strategies[choice], 'blue')}<span>${choice === result.recommended ? '推荐方案' : '备选方案'} · 固定设备与队列 · 不改计划</span></div>
    <label class="sim-pick">推演任务<select id="sim-task">${options(list, id)}</select></label>
    <div id="sim-cap"></div>
    <div class="sim-number"><label for="sim-number">至少推迟</label><input id="sim-number" type="number" min="0" max="43200" step="1" required value="${initial ?? 1}"> 分钟
      <div id="sim-steps"></div></div>
    <input type="range" min="0" max="120" step="1" aria-label="推迟开工分钟数" id="sim-range">
    <div id="sim-result" aria-live="polite"></div>
    <div class="sim-foot"><button class="text-button" data-act="locate-task" id="sim-track">${icon('aim', 15)}定位任务</button>
    <button class="small-button" id="sim-continue" data-act="execution-project" disabled>${icon('branch', 14)}在沙盘继续</button>
    ${!result.intent.hypothetical && !vm.run.context?.pending ? `<button id="sim-ask" class="small-button" data-act="ask-projection" disabled>填入追问 ${icon('diagonal', 14)}</button>` : ''}</div>`,
    'sim-window',
  )
  const picker = $('#sim-task'),
    number = $('#sim-number'),
    slider = $('#sim-range')
  const cap = $('#sim-cap'),
    steps = $('#sim-steps'),
    slot = $('#sim-result'),
    ask = $('#sim-ask')
  let pending,
    timer,
    seq = 0
  function describe(task, limit) {
    const row = candidate.plan[task]
    cap.innerHTML = `<div class="sim-boundary"><div><small>计划开工</small><b>${clock(row.start)}</b></div>
      <div><small>最迟开工</small><b>${clock(limit.latest)}</b></div>
      <div><small>开工余量</small><b>${limit.minutes} 分</b></div></div>
      <p class="sim-rule">以不增加任何订单的延期为限。超过最迟开工时间 1 分钟，${limit.limiting.join('、')} 的延期会增加。</p>`
    steps.innerHTML = `<button data-n="${limit.minutes}">到边界</button><button data-n="${limit.minutes + 1}">越界 1 分</button>`
    for (const btn of $$('[data-n]', steps))
      btn.onclick = () => {
        number.value = btn.dataset.n
        request()
      }
  }
  function request(changed = false, delay = 0) {
    const task = picker.value,
      minutes = number.valueAsNumber,
      key = ++seq
    const known = result.headroom?.[choice]?.tasks[task]
    clearTimeout(timer)
    pending?.abort()
    const carry = $('#sim-continue')
    carry.disabled = true
    if (ask) ask.disabled = true
    if (changed) {
      $('#sim-track').dataset.id = task
      cap.innerHTML = steps.innerHTML = ''
      if (known) describe(task, known)
    }
    if (!number.checkValidity() || !Number.isInteger(minutes)) {
      slot.removeAttribute('aria-busy')
      slot.innerHTML = '<p class="danger-link" role="alert">请输入 0 至 43200 的整数分钟数。</p>'
      return
    }
    if (changed || minutes > Number(slider.max))
      slider.max = Math.max(120, (known?.minutes || 0) + 30, minutes)
    slider.value = minutes
    slider.setAttribute('aria-valuetext', minutes + ' 分钟')
    slot.setAttribute('aria-busy', 'true')
    if (!slot.firstElementChild || changed)
      slot.innerHTML = '<p class="sim-wait">正在核对整批窗口和订单交期…</p>'
    timer = setTimeout(async () => {
      if (!slot.isConnected || !$('#overlay').open || key !== seq) return
      pending = new AbortController()
      try {
        const data = await api(
          'runs/' + run.id + '/projection',
          { task, minutes, strategy: choice },
          pending.signal,
        )
        if (!slot.isConnected || key !== seq || !$('#overlay').open) return
        if (data.plan_sha256 !== candidate.plan_sha256) throw Error('原方案已变化，请重新打开。')
        if (!known) describe(task, data.limit)
        slot.innerHTML = outcomes(vm, data)
        Object.assign(carry.dataset, {id: task, minutes, expected: data.projection_sha256})
        carry.disabled = false
        if (ask && minutes > 0) {
          ask.dataset.prompt =
            strategies[choice] + '方案中，' + task + ' 晚开工 ' + minutes + ' 分钟会影响哪些订单？'
          ask.disabled = false
        }
      } catch (error) {
        if (key === seq && slot.isConnected)
          slot.innerHTML = `<p class="danger-link" role="alert">${esc(error.message)}</p>`
      } finally {
        if (key === seq) slot.removeAttribute('aria-busy')
      }
    }, delay)
  }
  slider.oninput = () => {
    number.value = slider.value
    request(false, 90)
  }
  number.oninput = () => request(false, 150)
  picker.onchange = () => {
    number.value = 1
    request(true)
  }
  request(true)
}
