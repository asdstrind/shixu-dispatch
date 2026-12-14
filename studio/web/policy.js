import { $, $$, api, badge, clock, close, esc, eventLabel, icon, modal, modes, toast } from './ui.js'

const topic = {
  machines: '设备与占用',
  orders: '订单进度',
  tasks: '任务与工序',
  impact: '异常影响',
  rules: '调度知识',
  why: '调整原因',
  plan: '生产计划',
}
const blockedPairs = (p) =>
  Object.entries(p.blocked || {})
    .flatMap(([i, machines]) => machines.map((m) => [i, m]))
    .sort(([i, a], [j, b]) => i.localeCompare(j) || a.localeCompare(b))

export function policySummary(p) {
  if (p.allow === false) return '仅用原设备'
  const pairs = blockedPairs(p)
  return pairs.length
    ? '限制换机 · ' + pairs.map(([i, m]) => i + ' 不转至 ' + m).join('、')
    : '允许使用合格备选设备'
}
export function policyText(p, previous = {}) {
  const pairs = blockedPairs(p)
  const release = blockedPairs(previous).some(([i, m]) => !p.blocked?.[i]?.includes(m))
  const global = p.allow ? (pairs.length && previous.allow !== false ? '' : '允许换机。') : '禁止换机。'
  return (
    global +
    (release ? '解除全部任务换机限制。' : '') +
    pairs.map(([i, m]) => `禁止将 ${i} 改派至 ${m}。`).join('')
  )
}

export const samePolicy = (a, b) =>
  a.allow === b.allow && JSON.stringify(blockedPairs(a)) === JSON.stringify(blockedPairs(b))
const checkDraft = (vm, text) => api('inspect', { ref: vm.ref, parent: vm.run?.id || null, text })
const backToText = () => {
  close()
  $('#query')?.focus()
}
const ready = (el) => el.isConnected && $('#overlay').open

// Construct a fresh, explicit instruction from a hypothetical calendar. Check the
// whole resulting calendar, since validating just one edited row can lose a second fault.
const eventKey = (e) => [e.target, e.kind, e.start, e.end].join('/')
const keys = (events) => events.map(eventKey).sort().join(';')
const time = (n) => (n >= 2880 && n < 4320 ? '后天 ' + clock(n % 1440) : clock(n))
const describeEvent = (e) =>
  e.kind === 'material'
    ? `${e.target} 待料，预计 ${time(e.end)} 到料`
    : `${e.target} 从 ${time(e.start)} 到 ${time(e.end)} ${{ busy: '外部占用', fault: '故障', maintenance: '维护' }[e.kind]}`

export async function confirmedText(run, policy, change = null) {
  const parent = run.context
  const intent = run.result.intent
  const known = parent.events
  const events = intent.events.map((e) => (change?.id === e.id ? change : e))
  const absent = known.filter((e) => !events.some((row) => row.id === e.id))
  const edits = events.filter(
    (e) => !known.some((row) => eventKey(e) === eventKey(row)) || change?.id === e.id,
  )
  if (!edits.length && !absent.length && !intent.hypothetical && change) edits.push(change)
  if (absent.length && edits.length) throw Error('请先撤销相应异常，再填入新的恢复时刻。')
  const statements = absent.length ? absent.map((e) => '撤销 ' + describeEvent(e)) : edits.map(describeEvent)
  const text =
    (parent.pending ? '重新描述。' : '') +
    (statements.length ? statements.join('；') + '。' : '') +
    policyText(policy, parent) +
    '请重新比较调整方案。'
  const checked = await api('inspect', { ref: run.ref, parent: run.id, text })
  if (
    checked.action !== 'schedule' ||
    checked.hypothetical ||
    !samePolicy(checked, policy) ||
    keys(checked.events) !== keys(events)
  ) {
    throw Error('生成的文本与假设不完全一致，请逐项核对时间和换机范围。')
  }
  return text
}

export async function adoptDraft(vm) {
  const run = vm.run
  if (!run?.result?.intent.hypothetical) return
  const text = await confirmedText(run, run.result.intent)
  const q = $('#query')
  if (!q || vm.run !== run || $('#overlay').open) return
  modal(
    '填入假设条件',
    `<p>将以下条件转为正式调度输入。发送后才会更新当前对话。</p>
    <div class="draft-preview">${esc(text)}</div>
    ${q.value.trim() ? '<p class="notice amber">填入会替换当前输入框中的草稿。</p>' : ''}
    <div class="check-actions"><button class="small-button" data-act="close">返回</button><button class="primary" id="adopt-input">填入对话 ${icon('arrow', 15)}</button></div>`,
    'policy',
  )
  $('#adopt-input').onclick = () => {
    close()
    if (matchMedia('(max-width:940px)').matches) $('[data-act=mobile-chat]').click()
    q.value = text
    q.dispatchEvent(new Event('input', { bubbles: true }))
    requestAnimationFrame(() => q.focus())
    toast('已填入，请确认后发送。')
  }
}

export function policyEditor(vm) {
  const { s, run } = vm
  const context = run?.context || { allow: true }
  const source = $('#query').value.trim()
  const taskPairs = Object.entries(s.tasks).flatMap(([id, t]) =>
    t.protected ? [] : t.eligible.filter((m) => m !== s.before[id].machine).map((m) => [id, m]),
  )
  modal(
    '换机范围',
    `<div class="policy-switch">
    <button data-allow="yes">${icon('swap')}允许设备替代</button>
    <button data-allow="no">${icon('lock', 16)}仅用原设备</button></div>
    <h3>可替代的工序</h3>
    <div class="policy-choices">${
      taskPairs
        .map(
          ([id, m]) => `<label>
    <input type="checkbox" data-task="${id}" value="${m}" ${context.blocked?.[id]?.includes(m) ? '' : 'checked'}>
    <b>${id}<small>${s.tasks[id].order}</small></b>
    <span>${s.before[id].machine} ${icon('arrow', 15)} ${m}</span>
    <em></em></label>`,
        )
        .join('') || '<p>此快照没有可换机任务。</p>'
    }</div>
    <p class="subtext" id="policy-help"></p>
    <p class="subtext">仅列出未开始且有备选设备的工序。勾选后仍需通过可用时间、工序依赖和占用校验。</p>
    ${source ? '<label class="include-query"><input type="checkbox" id="policy-keep" checked>保留输入框中的内容</label>' : ''}
    <h3>即将填入</h3><div id="policy-preview" class="draft-preview"></div>
    <div class="check-actions"><small>发送后在当前对话生效</small><button class="primary" id="policy-fill">填入对话 ${icon('arrow', 16)}</button></div>`,
    'policy',
  )
  const switches = $$('.policy-switch button'),
    checkboxes = $$('.policy-choices input')
  const submit = $('#policy-fill'),
    preview = $('#policy-preview')
  const keep = $('#policy-keep')
  // Replace only a trailing directive generated by this editor, preserving manual text.
  const suffix =
    /(?:^|\n)(?:允许换机。|禁止换机。)?(?:解除全部任务换机限制。)?(?:禁止将 [A-Z0-9]+ 改派至 M\d+。)*请重新比较调整方案。$/
  const prior = source.match(suffix)?.[0]
  const manual = source.replace(suffix, '').trim()
  let allow = context.allow !== false
  if (prior) {
    allow = !prior.includes('禁止换机。')
    for (const b of checkboxes)
      b.checked = !prior.includes('禁止将 ' + b.dataset.task + ' 改派至 ' + b.value + '。')
  }
  const selection = () => {
    const blocked = {}
    for (const b of checkboxes) if (!b.checked) (blocked[b.dataset.task] ??= []).push(b.value)
    return { allow, blocked }
  }
  function draw() {
    const p = selection()
    for (const b of switches) b.setAttribute('aria-pressed', (b.dataset.allow === 'yes') === allow)
    for (const b of checkboxes) {
      b.disabled = !allow
      $('em', b.closest('label')).textContent = allow && b.checked ? '可选' : '禁用'
      b.closest('label').classList.toggle('excluded', !allow || !b.checked)
    }
    $('#policy-help').textContent = allow
      ? '取消勾选即可排除对应设备。'
      : '全部任务留在原机。重新开放换机时沿用逐项设置。'
    preview.textContent =
      (keep?.checked && manual ? manual + '\n' : '') + policyText(p, context) + '请重新比较调整方案。'
    $('.dialog-error').hidden = true
  }
  for (const b of switches)
    b.onclick = () => {
      allow = b.dataset.allow === 'yes'
      draw()
    }
  for (const b of checkboxes) b.onchange = draw
  if (keep) {
    if (!manual) keep.closest('label').hidden = true
    keep.onchange = draw
  }
  draw()
  submit.onclick = async () => {
    const text = preview.textContent,
      requested = selection()
    const body = preview.closest('.dialog-body')
    body.inert = true
    try {
      if (text.length > 600) throw Error('合并后超过 600 字，请缩短输入或取消保留当前内容。')
      const review = await checkDraft(vm, text)
      if (!ready(preview)) return
      if (!samePolicy(review, requested) || review.action !== 'schedule')
        throw Error('请检查原输入中的换机要求，或单独填入本次设置。')
      close()
      const q = $('#query')
      q.value = text
      q.dispatchEvent(new Event('input', { bubbles: true }))
      q.focus()
      toast('换机范围已填入，核对后发送。')
    } catch (err) {
      const warning = $('.dialog-error', body)
      warning.textContent = err.message
      warning.hidden = false
      warning.scrollIntoView({ block: 'nearest' })
    } finally {
      body.inert = false
    }
  }
}

export async function inspectDraft(vm, submit) {
  const input = $('#query')
  const text = input.value.trim()
  if (!text) {
    input.focus()
    toast('输入异常或问题后即可核对。')
    return
  }
  modal(
    '发送前核对',
    `<div class="inspection"><p class="flex"><span class="spinner"></span>正在本地核对…</p></div>`,
    'policy',
  )
  const slot = $('.inspection')
  try {
    const r = await checkDraft(vm, text)
    if (!ready(slot)) return
    const schedule = r.action === 'schedule'
    const title = r.hypothetical
      ? '独立假设试算'
      : schedule
        ? '比较调度方案'
        : r.study
          ? '恢复时间推演'
          : r.headroom
            ? '开工余量与交付影响'
            : '查询' + topic[r.topic]
    const item = (label, arr) => `<div><small>${label}</small><b>${arr.map(esc).join('、') || '无'}</b></div>`
    const events = r.events.filter(
      (e) => e.end > vm.s.as_of || r.changes.some((c) => e.target === c.target && e.start === c.start),
    )
    slot.innerHTML = `<div class="inspection-lead">${icon('verify', 22)} <strong>${title}</strong>${badge(schedule && !r.hypothetical ? '将重新计算' : '保留原方案', 'green')}</div>
      <div class="draft-preview">${esc(text)}</div>
      ${r.remove ? `<p class="notice amber">撤销 ${r.changes.map((e) => esc(eventLabel(e))).join('、')}</p>` : ''}
      <h3>本轮有效异常 <small>含沿用的时段</small></h3>
      <div class="inspect-events">${events.map((e) => `<div><span>${esc(eventLabel(e))}</span>${r.study === e.id ? badge('推演', 'green') : r.changes.some((c) => e.target === c.target && e.start === c.start && e.kind === c.kind) ? badge('本次填报', 'green') : badge('沿用')}</div>`).join('') || '<p>当前无生效或待发生的异常。</p>'}</div>
      <h3>原计划影响</h3>
      <div class="inspect-facts">${item('直接受阻', r.direct)}${item('可能传递', r.possible)}${item('在制或已完成', r.protected)}</div>
      <div class="inspect-policy">${icon('swap', 16)}<span>${esc(policySummary(r))}${r.study ? ' · 仅本次推演' : ''}</span></div>
      <p class="subtext">本地预览，尚未调用模型或写入历史。实际调整以独立校验结果为准。</p>
      <div class="check-actions"><button class="small-button" id="inspect-back">返回修改</button>
      <button class="primary" id="inspect-send">${modes[vm.mode]} · 发送 ${icon('up', 15)}</button></div>`
    $('#inspect-send').onclick = () => {
      if (!input.isConnected || input.value.trim() !== text) {
        close()
        toast('输入已改变，请重新核对。', true)
        return
      }
      close()
      submit(text)
    }
  } catch (err) {
    if (!ready(slot)) return
    slot.innerHTML = `<div class="notice amber" role="alert">${icon('alert', 17)} ${esc(err.message)}</div>
    <p class="subtext">未发送，当前计划和对话均未改变。</p><button id="inspect-back" class="small-button">返回修改</button>`
  }
  $('#inspect-back').onclick = backToText
}
