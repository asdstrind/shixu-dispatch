import {
  icon,
  esc,
  span,
  clock,
  methods,
  states,
  machineStates,
  strategies,
  badge,
  table,
  tinyTask,
  eventLabel,
  metrics,
} from './ui.js'
import { attention, deliveryRows, orderAxis } from './delivery.js'
import { impactGraph } from './impact.js'
import { miniCalendar } from './capacity.js'
import { equipment } from './equipment.js'
import { rationale } from './review.js'
import { gantt, zoomTools } from './timeline.js'

export const title = (iconName, label, tag = '') => `<h2>${icon(iconName, 19)}${esc(label)}${tag}</h2>`
export const taskLinks = (ids) => ids.map(tinyTask).join(' <span class="arrow">→</span> ')
export function machines(vm) {
  const { s, state, events } = vm
  return `<section class="machines" aria-label="设备状态">${Object.entries(s.machines)
    .map(([id, m]) => {
      const st = state[id],
        label = machineStates[st.status]
      const next = st.queue.find((i) => !s.tasks[i].protected)
      const upcoming = events.find((e) => e.target === id && e.start > s.as_of)
      const detail = st.active.length
        ? `预计 ${clock(st.active[0].end)} ${st.status === 'busy' ? '释放' : '恢复'}`
        : st.running
          ? `${st.running} · 至 ${clock(s.before[st.running].end)}`
          : upcoming
            ? `${clock(upcoming.start)} ${machineStates[upcoming.kind]}`
            : next
              ? `${next} · 原定 ${clock(s.before[next].start)}`
              : '暂无在制任务'
      return `<button data-act="machine" data-id="${id}" class="machine panel ${st.status}">
        <span class="machine-art">${equipment(m.skills, st.active.length ? 'blocked' : st.status, id)}</span>
        <span class="machine-body"><span class="machine-id">${id}<span class="machine-state"><i></i>${label}</span></span>
          <span class="machine-name">${esc(m.name)}</span><span class="detail">${esc(detail)}</span>${miniCalendar(vm, id)}</span>
        ${icon('right', 14)}</button>`
    })
    .join('')}</section>`
}

export function planTable(vm, full = false) {
  const { s, candidate } = vm
  let rows = Object.entries(s.tasks)
  if (vm.changedOnly && candidate && !full) rows = rows.filter(([id]) => candidate.changes[id])
  return table(
    candidate
      ? ['任务', '订单', '状态', '原设备与时段', '调整后设备与时段', '偏移 / 分']
      : ['任务', '订单', '工序', '状态', '设备', '原计划时段', '工时 / 分', '前序'],
    rows.map(([id, t]) => {
      const b = s.before[id],
        p = candidate?.plan[id],
        ch = candidate?.changes[id]
      const key = tinyTask(id) + (s.orders[t.order].priority === 1 ? ' <em class="urgent-flag">急</em>' : '')
      const status =
        !candidate && vm.impact.direct[id]
          ? badge('直接受阻', 'amber')
          : badge(states[t.state], t.state === 'running' ? 'green' : t.protected ? '' : 'blue')
      const lbl = (p) => `<b>${p.machine}</b> <span class="num">${span(p)}</span>`
      return candidate
        ? [
            key,
            t.order,
            status,
            lbl(b),
            `<span class="${ch ? 'emphasis' : ''}">${lbl(p)}</span>`,
            ch ? `${ch.shift > 0 ? '+' : ''}${ch.shift}${ch.reassigned ? ' · 换机' : ''}` : '—',
          ]
        : [key, t.order, methods[t.method], status, b.machine, span(b), t.duration, taskLinks(t.after) || '—']
    }),
    candidate ? 'plan-table compared' : 'plan-table',
  )
}
export function deliveries(vm) {
  const { s, candidate } = vm
  const rows = deliveryRows(vm)
  const ontime = rows.filter((r) => r.margin >= 0).length
  const exposed = rows.filter((r) => r.risk).length
  return `<section class="panel orders"><div class="panel-head">${title('order', '订单交付', badge(candidate ? '当前方案' : '异常前原计划'))}
     ${!candidate && exposed ? `<div class="on-time before-risk">${icon('alert', 14)}<strong>${exposed}</strong> 单待核对</div>` : `<div class="on-time ${ontime < rows.length ? 'late-text' : ''}"><strong>${ontime}</strong> / ${rows.length} 单按期</div>`}</div>
     ${table(
       [
         '订单',
         '工序链',
         candidate ? '预计完工' : '原定完工',
         '交期',
         candidate ? '交付余量' : '原定余量',
         '状态',
       ],
       rows.map(({ key, o, ids, end, margin, risk }) => [
         `<button data-act="order" data-id="${key}" class="order-id">${key}</button>${o.priority === 1 ? ' <em class="urgent-flag">急</em>' : ''}`,
         taskLinks(ids),
         clock(end),
         clock(o.due),
         `<div class="margin ${margin < 0 ? 'late-text' : ''}"><i><b style="width:${Math.min(100, (100 * Math.abs(margin)) / Math.max(60, o.due - s.as_of))}%"></b></i>${margin > 0 ? '+' : ''}${margin} 分</div>`,
         candidate
           ? margin < 0
             ? badge('晚 ' + -margin + ' 分', 'red')
             : margin
               ? badge('按期', 'green')
               : badge('压线按期', 'amber')
           : risk
             ? badge(risk, 'amber')
             : badge('未受阻'),
       ]),
     )}</section>`
}
export function impacts(vm) {
  const { impact, candidate, events } = vm
  return `<div class="impact-body"><div class="event-list">${events.map((e) => `<button data-act="calendar" data-id="${e.id}" class="event-label ${e.kind}">${icon('clock', 15)}${eventLabel(e)}</button>`).join('')}</div>
    ${impactGraph(vm)}
    <h3>保护范围</h3><p>${impact.protected.map(tinyTask).join('、')} 已完成或在制，保持原设备和时段。</p>
    ${
      candidate
        ? `<h3>交付分析</h3>${
            Object.entries(candidate.orders)
              .filter(([, o]) => o.delay)
              .map(
                ([j, o]) =>
                  `<p>${j} 在 ${clock(o.end)} 完工，延期 ${o.delay} 分钟。</p><p class="dim">${vm.result.bounds[j].delay ? esc(vm.result.bounds[j].explanation) : '这是当前方案的延期，尚无证据证明所有方案均会延期。'}</p>`,
              )
              .join('') || '<p>本方案所有订单均按期。</p>'
          }`
        : ''
    }
  </div>`
}
export function schedule(vm) {
  const direct = Object.keys(vm.impact.direct).length
  const summary =
    !vm.candidate && direct
      ? badge(direct + ' 项受阻', 'amber')
      : badge(Object.keys(vm.s.tasks).length + ' 项任务')
  return `<section class="panel schedule"><div class="panel-head">${title('schedule', vm.candidate ? '计划对照' : '生产计划', summary)}
    <div class="flex timeline-tools"><div class="segment">${[
      ['gantt', '甘特图'],
      ['orders', '订单轴'],
      ['table', '计划表'],
      ['impact', '影响链'],
    ]
      .map(
        ([key, label]) =>
          `<button aria-pressed="${vm.view === key}" data-act="view" data-id="${key}">${label}</button>`,
      )
      .join('')}</div>
    ${vm.view === 'gantt' ? zoomTools(vm) : vm.view === 'table' && vm.candidate ? `<label class="small-label"><input type="checkbox" id="changed" ${vm.changedOnly ? 'checked' : ''}>只看变更</label>` : ''}</div></div>
    ${vm.view === 'orders' ? orderAxis(vm) : attention(vm)}
    ${vm.view === 'orders' ? '' : vm.view === 'gantt' ? gantt(vm) : vm.view === 'table' ? planTable(vm) : impacts(vm)}</section>`
}
export function compare(vm) {
  const { result: r, candidate } = vm
  return `<div class="decision-area"><div class="comparisons">${Object.entries(strategies)
    .map(([k, label]) => {
      const c = r.candidates[k],
        selected = c.strategy === candidate.strategy,
        rec = k === r.recommended
      if (!c.valid)
        return `<div class="panel option unavailable"><h3>${icon('info')}${label}</h3><p>${esc(c.reason)}</p></div>`
      return `<button class="panel option ${selected ? 'picked' : ''} ${rec ? 'recommended' : ''}" aria-pressed="${selected}" data-act="choice" data-id="${k}">
      <span class="option-heading"><b>${icon(k === 'right_shift' ? 'schedule' : 'swap')}${label}</b>${rec ? badge('推荐', 'green') : ''}<span class="valid">${icon('verify', 15)}校验通过</span></span>
      <span class="stats">${r.priority
        .map((id) => [id, metrics[id]])
        .map(
          ([id, label]) =>
            `<span class="${r.decision.criterion === id ? 'decides' : ''}"><b class="${['urgent_delay', 'total_delay', 'late_orders'].includes(id) && c.metrics[id] ? 'late-text' : ''}">${c.metrics[id]}<small>${id === 'late_orders' ? '单' : id.endsWith('changes') ? '项' : '分'}</small></b><span>${label}</span></span>`,
        )
        .join('')}</span></button>`
    })
    .join('')}</div>${rationale(r)}</div>`
}
function entry(vm, resume) {
  if (vm.run?.status === 'running') return ''
  const { s, candidate } = vm
  const id = Object.keys(vm.impact.direct)[0]
  const focus = vm.trace || id || Object.keys(s.tasks).find((i) => !s.tasks[i].protected)
  const label = candidate ? strategies[vm.choice] : '受阻后原机等待'
  const fault = vm.events.find((e) => e.kind === 'fault')
  const cause = fault ? fault.target + ' 故障 · ' + span(fault) : vm.events.length + ' 项日历约束'
  return `<div class="execution-entry">
    <button class="entry-launch" data-act="execution" title="从当前快照查看执行与调整工序">
      <i>${icon('play', 15)}</i><b>执行推演</b><span>${label}</span>
    </button>
    <div class="entry-note">${icon('clock', 14)}${esc(cause)}</div>
    <button class="text-button" data-act="execution-start">${icon('reset', 14)}<span>从 ${clock(s.start)} 播放</span></button>
    <button class="small-button" data-act="${resume ? 'execution-resume' : 'execution-edit'}" data-id="${focus}" title="${resume ? '复算并继续本标签页上次的沙盘分支' : '试排工序并核对约束'}">${icon('branch', 15)}${resume ? '继续沙盘' : '手动试排'}${icon('right', 13)}</button>
  </div>`
}
export function board(vm, resume = false) {
  const { s, result, choice } = vm
  const caseId = s.ref !== s.dataset
  return `<div class="board-head">
   <div><h1>${result ? '方案比较' : '生产现场'}</h1><span class="asof">${icon('clock', 15)}${clock(s.as_of)} 快照</span></div>
   <div class="head-actions">${
     result
       ? `<button class="small-button" data-act="verify">${icon('verify', 16)}复核</button>
    <button class="small-button" data-act="export">${icon('export', 16)}导出</button>`
       : ''
   }
    <button class="small-button switcher" data-act="scenes">${icon('factory', 16)}<span>${caseId ? s.ref + ' · ' + esc(s.title) : s.ref === 'BASE' ? '基础车间' : s.ref + ' · ' + esc(s.title)}</span>${icon('down', 14)}</button></div>
   </div>
   ${result?.intent.hypothetical ? `<div class="simulation"><span>${icon('branch', 17)}<b>假设试算</b></span><span>仅本轮生效，下轮沿用已确认条件。</span><button class="text-button" data-act="adopt">填入假设条件 ${icon('arrow', 14)}</button></div>` : ''}
   ${result && vm.run?.id !== vm.sourceRun.id ? `<div class="source-note">${icon('history', 15)}沿用已确认方案 · ${strategies[result.recommended]}<button data-act="history-item" data-id="${vm.sourceRun.id}">回到原轮次 ${icon('arrow', 13)}</button></div>` : ''}
   ${result ? compare(vm) : machines(vm)}
   ${result && choice !== result.recommended ? `<div class="notice amber">正在预览备选方案，推荐仍为${strategies[result.recommended]}。<button data-act="choice" data-id="${result.recommended}">返回推荐</button></div>` : ''}
   ${entry(vm, resume)}${schedule(vm)}${vm.view === 'orders' ? '' : deliveries(vm)}`
}
