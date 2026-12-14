import {
  $,
  esc,
  badge,
  clock,
  icon,
  methods,
  machineStates,
  options,
  span,
  stamp,
  strategies,
  metrics,
} from './ui.js'
import { active, available } from './connections.js'
import { verification } from './guide.js'
import {
  color,
  queueWait,
  editTime,
  exbutton,
  locked,
  methodsUI,
  names,
  orderStatus,
  signed,
  status,
  chip,
} from './instruments.js'
const changed = (before, after) => before.machine !== after.machine || before.start !== after.start
export const methodLabel = (t) =>
  t.manual ? '人工分支' : t.origin === 'scenario' ? '条件重算' : names[t.recipe.seed]
const guidance = (x, task) => {
  const { s, frame, track, at } = x
  const t = s.tasks[task],
    p = track.plan[task],
    r = frame.tasks[task]
  if (r.reason) return r.reason + (r.state === 'blocked' ? ' 预计 ' + clock(p.start) + ' 开工。' : '')
  if (r.state === 'running')
    return `整批需 ${t.duration} 分钟，已加工 ${at - p.start} 分钟，预计 ${clock(p.end)} 完工。`
  if (r.state === 'completed') return `已在 ${p.machine} 完成${methods[t.method]}，实际仿真时段 ${span(p)}。`
  if (t.after.length) return `须等 ${t.after.join('、')} 完工。计划于 ${clock(p.start)} 开工。`
  return `${methods[t.method]}工时 ${t.duration} 分钟，计划于 ${clock(p.start)} 开工。`
}
export function taskInfo(x) {
  const { focus: i, s, track, frame } = x
  const p = track.plan[i],
    t = s.tasks[i],
    order = track.orders[t.order],
    row = frame.tasks[i]
  const base = x.other.plan[i]
  const changedPlan = changed(base, p)
  const src = row.by?.filter((j) => s.tasks[j]) || []
  const previous = t.after
  const next = Object.keys(s.tasks).filter((j) => s.tasks[j].after.includes(i))
  return `<div class="xp-focus">
  <div class="xp-select">
    <select id="ex-focus" aria-label="选择工序">${options(Object.fromEntries(Object.entries(s.tasks).map(([k, v]) => [k, k + ' · ' + methods[v.method] + ' / ' + v.order])), i)}</select>
    <span class="xp-status ${queueWait(x, i) ? 'queued' : row.state}">${queueWait(x, i) ? '同机排队' : status[row.state]}</span>
  </div>
  <div class="xp-reservation"><span><b>${p.machine}</b> ${span(p)}</span><small>整批 ${t.duration} 分</small></div>
  ${changedPlan ? `<div class="xp-old">对照 ${base.machine} · ${span(base)} ${p.start === base.start ? '换机' : signed(p.start - base.start) + ' 分'}</div>` : ''}
  <div class="xp-guide ${queueWait(x, i) ? 'queued' : row.state}"><p>${esc(guidance(x, i))}</p>
   ${src.length ? `<div class="xp-relations">等待任务 ${src.map((k) => exbutton('select', '', k, 'xp-mini', `data-id="${k}"`)).join('')}</div>` : ''}
  </div>
  <div class="xp-when">
   <button data-ex="goto" data-at="${p.start}" data-id="${i}">${icon('aim', 14)} 看开工</button>
   <button data-ex="goto" data-at="${p.end}" data-id="${i}">看完工</button>
   <button data-ex="order" data-id="${t.order}" class="${color(order)}">${t.order} · ${orderStatus(order)}${icon('right', 12)}</button>
  </div>
  ${previous.length || next.length ? `<div class="xp-chain">${previous.length ? '前序 ' + previous.map((k) => exbutton('select', '', k, 'xp-mini', `data-id="${k}"`)).join('') : ''}${next.length ? '后序 ' + next.map((k) => exbutton('select', '', k, 'xp-mini', `data-id="${k}"`)).join('') : ''}</div>` : ''}
 </div>`
}

export function editControls(x) {
  const { s, track, focus: i } = x
  const p = track.plan[i],
    t = s.tasks[i],
    freeze = locked(x, i)
  const time = Math.max(x.at, s.as_of)
  if (freeze) {
    const back =
      track.recipe.seed === 'nominal'
        ? exbutton('track', 'flash', '观察异常影响', 'text-button', 'data-id="disrupted"')
        : !t.protected
          ? exbutton(
              'goto',
              'reset',
              '回到 ' + clock(track.floor),
              'text-button',
              'data-at="' + track.floor + '"',
            )
          : ''
    return `<div class="xp-form"><h3>${icon('lock', 15)} ${freeze}</h3><p>${track.recipe.seed === 'nominal' ? '原计划没有施加当次异常。请从受阻轨迹或调度结果开始推演。' : t.protected ? '这项任务在课程快照中已完成或在制，不能修改设备、时段或工时。' : '本次决定不能改变过去的生产执行。可选择尚未开始的任务。'}</p>${back}</div>`
  }
  const form = x.draft?.task === i ? x.draft : { machine: p.machine, start: p.start }
  const machines = Object.fromEntries(
    Object.keys(s.machines).map((m) => {
      const flag = !t.eligible.includes(m)
        ? '无资格'
        : m !== s.before[i].machine && (!track.allow || track.blocked[i]?.includes(m))
          ? '已限制'
          : m === s.before[i].machine
            ? '原设备'
            : '可替代'
      return [m, m + ' · ' + flag]
    }),
  )
  return `<div class="xp-form">
    <div class="xp-form-head"><h3>${icon('edit', 15)}试排工序</h3><small>${time === s.as_of ? clock(time) + ' 快照 · 开工前' : clock(time) + ' · 锁定已开工'}</small></div>
    <div class="xp-fields">
      <div><label for="ex-machine">目标设备</label><select id="ex-machine">${options(machines, form.machine)}</select></div>
      <div><label for="ex-start">开工时刻</label>${editTime('ex-start', form.start)}</div>
    </div>
    <div class="xp-adjust">
      ${[-10, -1, 1, 10, 30].map((n) => `<button data-ex="nudge" data-id="${n}">${signed(n)} 分</button>`).join('')}
      ${chip('reset-move', 'reset', '恢复当前时段')}
    </div>
    <div id="ex-validation" aria-live="polite">${x.preview ? previewResult(x) : `<p class="xp-instruct">拖动甘特图上的任务，或输入设备与开工时刻。核对后可保留为独立分支。</p>`}</div>
  </div>`
}
export function previewResult(x) {
  const { choices } = x.preview
  const choicesList = Object.entries(methodsUI)
  const rows = choicesList.map(([key, label]) => {
    const trial = choices[key]
    const usable = trial.valid && Object.keys(trial.delta).length > 0
    const changedIds = usable ? Object.keys(trial.delta) : []
    const description = !trial.valid
      ? [...new Set(trial.violations.map((e) => e.message))].join(' ')
      : !usable
        ? '与当前安排相同。'
        : `${trial.slot.machine} ${span(trial.slot)} · ${changedIds.length} 项变化`
    const result =
      trial.valid && usable
        ? Object.entries(trial.orders)
            .filter(([j, row]) => row.delay !== x.track.orders[j].delay)
            .map(([j, row]) => (row.urgent ? '急单 ' : '') + j + ' ' + orderStatus(row))
            .join(' · ')
        : ''
    return `<div class="xp-option ${!trial.valid ? 'bad' : usable ? 'ok' : 'same'}">
       <div><strong>${icon(!trial.valid ? 'alert' : usable ? 'check' : 'minus', 14)}${label}</strong>
       ${!trial.valid ? '<b>冲突</b>' : !usable ? '' : `<small>${trial.metrics.late_orders ? '延期 ' + trial.metrics.late_orders + ' 单 · ' + trial.metrics.total_delay + ' 分' : '全部按期'}</small>`}
       ${usable ? exbutton('keep', '', '试用', 'xp-keep', `data-id="${key}" aria-label="试用${label}"`) : ''}</div>
       ${
         usable
           ? `<div class="xp-resultline"><p>${trial.slot.machine} ${span(trial.slot)}</p><p class="xp-consequence">${esc(result) || changedIds.length + ' 项变化'}</p></div>
       <details><summary>查看时段依据 · ${changedIds.length} 项</summary>${changedIds.map((i) => `<p><b>${i}　${trial.delta[i].after.machine} ${span(trial.delta[i].after)}</b></p>${(trial.steps[i] || []).map((step) => `<p>${esc(step)}</p>`).join('')}`).join('')}</details>`
           : `<p>${esc(description)}</p>`
       }
     </div>`
  })
  return `<div class="xp-checked"><span>未应用 · ${x.draft.machine} · ${clock(x.draft.start)}–${clock(x.draft.start + x.s.tasks[x.draft.task].duration)}</span><button data-ex="reset-move">取消预览</button></div>${rows.join('')}`
}
function recent(x) {
  if (!x.track.log.length) return ''
  const last = x.track.log.at(-1)
  const adjust = last.move
  const affected = Object.keys(last.delta)
  return `<div class="xp-log"><div>${icon('branch', 15)}上一步 · ${methodsUI[adjust.method]}<button data-ex="undo">${icon('undo', 13)} 撤销</button></div>
 <p>${adjust.task} 指定 ${adjust.machine} ${clock(adjust.start)}，${affected.length ? '改动 ' + affected.join('、') : '已满足指定时段'}。</p>
 <div class="xp-next">${exbutton('improve', 'sparkle', '保留指定重排', 'text-button')}${exbutton('compact', 'clock', '检查同机空档', 'text-button')}</div></div>`
}

function reply(x, entry, n) {
  const { answer: a } = entry
  const current = a && a.receipt === x.track.receipt
  if (!a)
    return `<article class="xp-turn"><div class="xp-question">${esc(entry.text)}</div>${entry.error ? `<div class="xp-message-error">${esc(entry.error)}</div>` : '<p class="xp-thinking"><i class="spinner"></i>正在核对执行轨迹与约束…<button type="button" data-ex="stop-question" class="text-button">停止追问</button></p>'}</article>`
  const next = a.suggestion
  return `<article class="xp-turn">
  <div class="xp-question">${esc(entry.text)}</div>
  <div class="xp-model">${icon('sparkle', 14)}${a.model.mode === 'replay' ? '实测回放 · ' + esc(a.model.model) : a.model.mode === 'live' ? esc(a.model.model) + ' · ' + a.model.requests + ' 次请求' : '本地核对'} · ${clock(a.at)} ${esc(entry.name)}${!current ? ' · 先前分支' : ''}</div>
  <h3>${a.title}${current && x.at !== a.at ? exbutton('goto', 'aim', '定位 ' + clock(a.at), 'text-button', 'data-at="' + a.at + '"') : ''}</h3>
  ${a.lines.map((t) => `<p>${esc(t)}</p>`).join('')}
  ${a.move && current ? exbutton('reply-move', 'edit', '打开调整预览', 'small-button', 'data-id="' + n + '"') : ''}
  ${next && next.better !== false && current ? exbutton('suggestion', 'branch', next.explicit ? '试用并保留 ' + next.explicit.length + ' 项时段' : '在新分支预览', 'primary', 'data-id="' + n + '"') : ''}
  ${
    next?.attempts?.length
      ? `<details class="xp-diffs"><summary>起点筛选 · ${next.attempts.length} 个候选</summary>
    ${next.attempts.map((trial, idx) => `<p><b>${idx + 1}. ${strategies[trial.strategy]}</b> · ${trial.start_sha256.slice(0, 8)}${trial.start_sha256 === next.recipe?.start_sha256 ? ' · 已选' : ''}<br>${trial.eligible ? `满足条件。急单延期 ${trial.metrics.urgent_delay} 分，${trial.metrics.late_orders} 单共延 ${trial.metrics.total_delay} 分。` : esc(trial.reason)}</p>`).join('')}</details>`
      : ''
  }
  ${next?.details?.length ? `<details class="xp-diffs"><summary>核对候选变化</summary>${next.details.map((line) => `<p>${esc(line)}</p>`).join('')}</details>` : ''}
  <details class="xp-evidence"><summary>核对依据 · ${a.evidence
    .slice(0, 4)
    .map((d) => d.id)
    .join(' / ')}${a.evidence.length > 4 ? ' …' : ''}</summary>
   ${a.model.mode === 'live' ? `<p>${esc(a.model.model)} · ${a.model.requests} 次请求 · 工具 ${esc(a.model.submitted)}${a.model.usage?.total_tokens ? ' · ' + Number(a.model.usage.total_tokens) + ' tokens' : ''}</p>` : ''}
   ${verification(x, a)}
   ${a.model.corrected ? '<p>模型意图已按明确的本轮问题纠正。</p>' : ''}
   ${a.evidence.map((d) => `<p><b>${d.id} ${esc(d.title)}</b></p><p>${esc(d.body)}</p><small>${esc(d.file)} · 第 ${Number(d.line)} 行</small>`).join('')}
   <p>执行凭据 ${a.receipt.slice(0, 12)} · 对照 ${a.reference.slice(0, 12)}</p>
   ${exbutton('answer-export', 'export', '导出本轮追问与双轨复核', 'small-button', `data-id="${n}"`)}
  </details>
 </article>`
}
export function suggestions(x) {
  if (x.track.recipe.seed === 'nominal')
    return ['这项任务的前后序是什么？', '哪些订单会压线？', '现在车间状态如何？']
  const focus = x.focus
  return [
    focus + ' 为什么这样安排？',
    '这次调整影响哪些订单？',
    locked(x, focus) ? '现在车间状态如何？' : focus + ' 晚开工 10 分钟会怎样？',
    '保留人工指定，重新比较。',
    '利用空档提前加工，保留指定。',
  ]
}
export function questions(x) {
  const hint = suggestions(x)
  if (x.guide && x.messages.length) return x.messages.map((m, i) => reply(x, m, i)).join('')
  return `<div class="xp-intro">
   <h3>${icon('sparkle', 16)}沿着这条轨迹提问</h3>
   <p>回答会引用所选工序、仿真时刻与对照方案。试算只在你选择后显示为沙盘分支。</p>
   <div class="xp-prompts">${hint.map((q, n) => `<button data-ex="prompt" data-id="${n}">${esc(q)}${icon('arrow', 13)}</button>`).join('')}</div></div>
   ${x.messages.map((m, i) => reply(x, m, i)).join('')}`
}
export function sidebar(x) {
  const editing = x.panel === 'task'
  const live = x.model === 'live'
  return `<div class="xp-head">
  <div><h2>${icon('sparkle', 19)}调度智能体</h2><button data-ex="conversation">${x.context.run ? '原轮对话' : '调度对话'}${icon('diagonal', 13)}</button></div>
  <div><span>${esc(x.label())} · ${x.focus}</span><b data-ex-clock-side>${clock(x.at)}</b></div>
 </div>
 <div class="xp-tabs">
   <button data-ex="panel" data-id="task" aria-pressed="${editing}">${icon('edit', 15)} 工序与调整</button>
   <button data-ex="panel" data-id="chat" aria-pressed="${!editing}">${icon('chat', 15)} 推演追问${x.messages.length ? ' · ' + x.messages.length : ''}</button>
 </div>
 <div class="xp-scroll">${editing ? taskInfo(x) + editControls(x) + recent(x) : questions(x)}</div>
 <div class="xp-bottom">
  ${
    editing
      ? `<div class="xp-chips">
   ${exbutton('cause', 'sparkle', '解释当前工序', 'text-button')}
   ${exbutton('compare', 'balance', '比较影响', 'text-button')}
   ${exbutton('improve', 'graph', '再求解', 'text-button', x.track.recipe.seed === 'nominal' ? 'disabled' : '')}
  </div>`
      : ''
  }
  <form id="ex-question-form">
   <textarea id="ex-question" placeholder="问 ${x.focus} 的等待原因，或试着改派…" maxlength="360" rows="2" aria-label="询问当前推演">${esc(x.question)}</textarea>
   <div>
    <select id="ex-model" aria-label="推演追问方式"><option value="offline" ${live ? '' : 'selected'}>本地分析</option><option value="live" ${live ? 'selected' : ''} ${available(x.vm) ? '' : 'disabled'}>真实模型</option></select>
    <small>${live ? esc(active(x.vm).model) + ' · 使用额度' : '仅本机 · 不改原计划'}</small>
    <button class="send" type="submit" title="Enter 发送" aria-label="发送推演追问" ${x.asking ? 'disabled' : ''}>${icon('up', 19)}</button>
   </div>
  </form>
 </div>`
}
export function conditions(x) {
  const t = x.track,
    s = x.s
  const faults = x.context.events.filter((e) => e.kind === 'fault')
  const policy = t.recipe.seed === 'nominal' ? x.context : t
  const ids = Object.keys(s.tasks).filter((i) => !s.tasks[i].protected && s.tasks[i].eligible.length > 1)
  return `<div class="xc-note">在 ${clock(s.as_of)} 课程快照上另开分支。重新运行任务右移与设备替代，不沿用手动时段。已保存分支与对话记录不变。</div>
 <h3>预计恢复时间</h3>
 ${
   faults
     .map((e, k) => {
       const b = policy.events.find((v) => v.id === e.id)
       return `<div class="xc-fault" data-id="${esc(e.id)}"><div><b>${e.target} · ${clock(e.start)} 起故障</b><small>调度记录 ${clock(e.end)} 恢复</small></div>${editTime('ex-fault-' + k, b.end)}</div>`
     })
     .join('') || '<p>当前日历没有故障，仍可调整换机范围。</p>'
 }
 ${x.context.events
   .filter((e) => e.kind !== 'fault')
   .map(
     (e) =>
       `<p class="xc-fixed">${icon('lock', 13)}${esc(e.target)} ${machineStates[e.kind]} ${span(e)} · 固定</p>`,
   )
   .join('')}
 <h3>设备替代范围</h3>
 <label class="xc-check"><input type="checkbox" id="ex-allow" ${policy.allow ? 'checked' : ''}>允许使用具备资格的替代设备</label>
 <div id="ex-permits">${ids
   .flatMap((i) =>
     s.tasks[i].eligible
       .filter((m) => m !== s.before[i].machine)
       .map(
         (m) =>
           `<label class="xc-check"><input type="checkbox" data-transfer="${i}" value="${m}" ${!policy.blocked[i]?.includes(m) ? 'checked' : ''}>${i} · ${s.before[i].machine} ${icon('arrow', 13)} ${m} ${esc(s.machines[m].name)}</label>`,
       ),
   )
   .join('')}</div>
 <div class="xc-bottom"><button class="small-button" data-act="close">取消</button>${exbutton('replan', 'play', '计算并验证新分支', 'primary')}</div>`
}
function proofTable(x) {
  const t = x.track
  return `<div class="xr-hash">${['snapshot', 'calendar', 'policy', 'plan', 'frames'].map((k, n) => `<div><span>${['课程快照', '事件日历', '换机权限', '任务计划', '执行轨迹'][n]}</span><code>${t.audit[k]}</code></div>`).join('')}</div>`
}
export function review(x, report) {
  const t = report.execution
  return `<div class="xr-verified">${icon('verify', 18)}<b>${esc(x.label())} · 按源记录重新计算一致</b></div>
 <p>${esc(report.context.ref)} · ${t.frames.length} 个事件时刻，${Object.keys(t.plan).length} 项任务，${clock(t.finish)} 全部完工。${t.metrics.late_orders} 单延期，共 ${t.metrics.total_delay} 分钟。</p>
 <p>${t.manual ? '人工调整仅通过沙盘约束复核，未改变调度推荐。' : t.origin === 'record' ? `调度来源 ${report.context.run.slice(0, 10)} · 方案验证 #${t.audit.validation} · 最终复核 #${t.audit.verified}。` : '独立推演，仅用于执行与风险对照。'}</p>
 ${t.comparison ? `<h3>条件重算</h3><p>按 D07 比较，${t.comparison.trials.length} 个试算，采用${strategies[t.recipe.seed]}作为分支起点。${!t.manual && t.comparison.criterion in metrics ? '默认候选的首个差异为' + metrics[t.comparison.criterion] + '。' : ''}</p>` : ''}
 ${t.comparison?.variant ? `<p>逐个重放算法候选并保留人工指定与已执行时段。所用起点与该策略默认方案不同。</p><details><summary>起点校验</summary><p>所用起点</p><code>${t.comparison.variant.plan_sha256}</code><p>该策略默认起点</p><code>${t.comparison.variant.default_sha256}</code></details>` : ''}
 ${t.events.map((e) => `<p>${esc(e.target)} · ${machineStates[e.kind]} ${span(e)} · ${{ simulation: '沙盘假设', user: '对话设定', scenario: '课程场景', database: '课程库' }[e.origin] || '调度条件'}</p>`).join('')}
 ${t.log
   .map(
     (r, n) => `<h3>第 ${n + 1} 步 · ${clock(r.move.at)} · ${methodsUI[r.move.method]}</h3>
   <p>指定 ${r.move.task} 到 ${r.move.machine}，请求 ${clock(r.move.start)} 开工。</p>
   ${
     Object.entries(r.delta)
       .map(
         ([k, d]) =>
           `<p><b>${k}</b>　${d.before.machine} ${span(d.before)} → ${d.after.machine} ${span(d.after)}</p><p>${esc(r.steps[k]?.join(''))}</p>`,
       )
       .join('') || '<p>起点已满足指定，继续保留该条件。</p>'
   }`,
   )
   .join('')}
 ${
   t.checks.length
     ? `<h3>${t.manual ? '沙盘独立校验' : '方案校验'} · ${t.checks.length} 项通过</h3>
 <div class="checks">${t.checks.map((k) => `<p>${icon('check', 15)}${x.context.checks[k][0]}<small>${x.context.checks[k][1]}</small></p>`).join('')}</div>`
     : ''
 }
 <details><summary>SHA-256 复核凭据</summary>${proofTable(x)}</details>
 <div class="xc-bottom"><button data-act="close" class="small-button">关闭</button>${exbutton('download', 'export', '导出推演 JSON', 'primary')}</div>`
}
export function archiveRows(list) {
  return `<p class="xc-note">保存的分支与正式记录分开存放。打开时会重放操作并校验结果。</p>
 ${list.unreadable ? `<p class="danger-link">${list.unreadable} 个分支未通过完整性核验，已跳过。</p>` : ''}
 ${list.items.map((row, i) => `<button data-ex="load" data-id="${i}" class="xr-entry"><div><b>${esc(row.name)}</b><small>${esc(row.ref)} · ${names[row.recipe.seed]} · ${row.recipe.moves.length} 步 · ${stamp(row.created)}</small></div><div>${clock(row.finish)} 完工<small>${row.metrics.late_orders} 单延期</small></div>${icon('right', 15)}</button>`).join('') || '<p class="empty">这里还没有保存的分支。</p>'}`
}
