// The form composes a draft. Preview must round-trip through the same interpreter as a conversation.
import { $, $$, api, clock, close, esc, eventLabel, icon, modal, options, toast } from './ui.js'

const kinds = { fault: '设备故障', busy: '外部占用', maintenance: '设备维护', material: '任务待料' }
const labels = { fault: '故障', busy: '外部占用', maintenance: '维护' }
const dates = Array.from({ length: 32 }, (_, day) => ['', '次日', '后天'][day] ?? '+' + day + '天')
const dateOptions = Object.fromEntries(dates.map((d, i) => [i, d || '当日']))
const toTime = (n) => clock(n % 1440)
const toMinute = (value) => (value ? Number(value.slice(0, 2)) * 60 + Number(value.slice(3)) : null)
const format = (n) => dates[Math.floor(n / 1440)] + toTime(n)

function compose(rows, strategy, pending) {
  const parts = rows.map(({ target, kind, start, end }) =>
    kind === 'material'
      ? `${target} 待料，预计 ${format(end)} 到料`
      : `${target} 从 ${format(start)} 到 ${format(end)} ${labels[kind]}`,
  )
  return (
    (pending ? '重新描述。' : '') +
    parts.join('；') +
    '。' +
    { inherit: '', deny: '禁止换机。', allow: '允许换机。' }[strategy] +
    '请分析影响并给出调整方案。'
  )
}
function targets(s, kind, selected) {
  const list =
    kind === 'material' ? Object.entries(s.tasks).filter(([, t]) => !t.protected) : Object.entries(s.machines)
  return options(
    {
      '': kind === 'material' ? '选择任务' : '选择设备',
      ...Object.fromEntries(list.map(([id, t]) => [id, id + ' · ' + (t.name || t.order)])),
    },
    selected,
  )
}

export function incidentEditor(vm) {
  const { s, run } = vm
  const events = run?.context?.events || vm.events
  const fixed = (e) => e.kind === 'busy' && s.events.some((old) => old.id === e.id)
  const canEdit = (e) => !fixed(e) && e.end <= 31 * 1440
  const draft = $('#query').value
  modal(
    '填报异常',
    `<form id="incident-form">
    <p class="incident-intro">${s.dataset} · 快照时刻 ${clock(s.as_of)}<br>${run?.result?.intent.hypothetical ? '本轮假设未采纳，以下使用已确认的异常。' : '已知异常会自动保留。'}可以更正结束时间，也可以补充新时段。</p>
    <div class="prior-events">${events.map((e, i) => `<div><span>${icon('clock', 15)} ${esc(eventLabel(e))}</span>${canEdit(e) ? `<button type="button" class="text-button" data-edit="${i}">更正时间</button>` : `<small>${fixed(e) ? '固定占用' : '对话中更正'}</small>`}</div>`).join('')}</div>
    <div class="line-title"><h3>本轮填报</h3><button type="button" class="text-button" id="incident-add">${icon('plus', 15)}增加一条</button></div>
    <div id="incident-rows"></div>
    <div class="incident-goal"><label for="incident-goal">换机要求</label>
      <select id="incident-goal">${options({ inherit: '沿用当前要求' + (run?.context.allow === false ? '（禁止换机）' : '（允许换机）'), allow: '允许换机', deny: '禁止换机' }, 'inherit')}</select></div>
    <div class="notice" id="incident-preview" role="status"></div>
    <p id="incident-problem" class="danger-link" role="alert" hidden></p>
    <div class="incident-footer"><small>${draft ? '将替换当前输入草稿，发送前仍可编辑。' : '仅在本机核对，填入后再发送。'}</small>
    <button class="primary" id="incident-confirm">${icon('check', 17)}核对并填入</button></div></form>`,
    'incident',
  )
  const form = $('#incident-form'),
    container = $('#incident-rows'),
    add = $('#incident-add'),
    problem = $('#incident-problem')
  const rows = () => $$('.incident-row', form)
  const read = (row) => {
    const day = Number($('.day', row).value),
      end = toMinute($('.end', row).value)
    return {
      kind: $('.kind', row).value,
      target: $('.target', row).value,
      start:
        row.dataset.edit === undefined
          ? toMinute($('.start', row).value)
          : events[Number(row.dataset.edit)].start,
      end: end === null ? null : end + 1440 * day,
    }
  }
  const inputs = () => rows().map(read)
  const message = (list) => compose(list, $('#incident-goal').value, run?.context.pending)
  const update = () => {
    problem.hidden = true
    const list = inputs()
    add.disabled = list.length >= 8
    for (const row of rows()) $('.remove', row).disabled = list.length === 1 && row.dataset.edit === undefined
    $('#incident-preview').textContent = list.every((e) => e.target && e.start !== null && e.end !== null)
      ? message(list)
      : '选择异常对象和起止时刻后，可在这里预览消息。'
    for (const edit of $$('[data-edit].text-button', form)) {
      edit.disabled = rows().some((row) => row.dataset.edit === edit.dataset.edit)
    }
  }
  const append = (source, index) => {
    if (rows().length >= 8) return toast('单次最多填报 8 条，可在下一轮继续追加。', true)
    const kind = source?.kind || 'fault'
    const row = document.createElement('div')
    row.className = 'incident-row'
    if (source) row.dataset.edit = index
    const locked = source ? 'disabled' : ''
    row.innerHTML = `<label>类型<select class="kind" ${locked}>${options(kinds, kind)}</select></label>
     <label>对象<select class="target" required ${locked}>${targets(s, kind, source?.target)}</select></label>
     <label>开始${source?.start >= 1440 ? ' · ' + dates[Math.floor(source.start / 1440)] : ''}<input class="start" type="time" required value="${toTime(source?.start ?? s.as_of)}" ${locked || kind === 'material' ? 'disabled' : ''}></label>
     <label>结束日期<select class="day">${options(dateOptions, String(Math.floor((source?.end || 0) / 1440)))}</select></label>
     <label>结束或到料<input class="end" type="time" required value="${source ? toTime(source.end) : ''}"></label>
     <button type="button" class="icon-button remove" title="移除此行" aria-label="移除此行">${icon('close', 16)}</button>`
    $('.kind', row).onchange = (e) => {
      const material = e.target.value === 'material'
      const target = $('.target', row),
        start = $('.start', row)
      target.innerHTML = targets(s, e.target.value, target.value)
      start.disabled = material
      if (material) start.value = toTime(s.as_of)
      update()
    }
    $('.remove', row).onclick = () => {
      row.remove()
      if (!rows().length) append()
      update()
    }
    container.appendChild(row)
    update()
    if (source || rows().length > 1) $(source ? '.end' : '.target', row).focus()
  }
  add.onclick = () => append()
  for (const btn of $$('[data-edit]', form)) {
    btn.onclick = () => {
      const index = btn.dataset.edit
      if (rows().length === 1 && !inputs()[0].target && inputs()[0].end === null) container.replaceChildren()
      append(events[index], index)
    }
  }
  form.oninput = update
  form.onsubmit = async (e) => {
    e.preventDefault()
    if (form.inert) return
    const list = inputs(),
      text = message(list),
      goal = $('#incident-goal').value
    const allow = goal === 'inherit' ? run?.context.allow !== false : goal === 'allow'
    form.inert = true
    try {
      const r = await api('preview', { ref: s.ref, text, parent: run?.id || null })
      if (!form.isConnected || !$('#overlay').open) return
      if (
        r.allow !== allow ||
        r.changes.length !== list.length ||
        list.some((row, i) => Object.keys(row).some((k) => row[k] !== r.changes[i][k]))
      )
        throw Error('解析结果与填报内容不一致，请分开描述每段异常。')
      close()
      const field = $('#query')
      field.value = text
      field.dispatchEvent(new Event('input', { bubbles: true }))
      field.focus()
      toast(`已核对 ${list.length} 条，直接影响 ${r.direct.length} 项任务。等待发送。`)
    } catch (err) {
      problem.hidden = false
      problem.textContent = err instanceof TypeError ? '无法连接到本机服务。' : err.message
      problem.scrollIntoView({ block: 'nearest' })
    } finally {
      form.inert = false
    }
  }
  append()
}
