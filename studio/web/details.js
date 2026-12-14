import {
  modal,
  esc,
  clock,
  span,
  kv,
  states,
  methods,
  strategies,
  machineStates,
  badge,
  icon,
  tinyTask,
  eventLabel,
  table,
} from './ui.js'
import { taskLinks } from './board.js'
import { calendarDetails } from './capacity.js'
import { equipment } from './equipment.js'
const plan = (vm) => vm.candidate?.plan || vm.s.before
export function detail(vm, act, id) {
  const { s, candidate: c, events, windows, impact } = vm
  if (act === 'task') {
    const t = s.tasks[id],
      o = s.orders[t.order],
      b = s.before[id],
      p = plan(vm)[id],
      w = windows[id]
    const next = Object.keys(s.tasks).filter((k) => s.tasks[k].after.includes(id))
    const tip = c
      ? c.reasons[id].join('')
      : t.protected
        ? '已完成或在制，调度时锁定。'
        : impact.direct[id]
          ? '与日历中的异常重叠，需要试算调整。'
          : impact.possible.includes(id)
            ? '处于影响链中，需核对工序和设备冲突。'
            : '原时段未直接受阻。'
    modal(
      '任务详情',
      `<div class="detail-title"><strong>${id}</strong>${badge(states[t.state])}${o.priority === 1 ? badge('急件', 'amber') : ''}</div>
    <p>${t.order} · ${esc(o.name)} · ${methods[t.method]}</p>
    <div class="facts">${kv('原计划', b.machine + ' · ' + span(b))}${c ? kv(strategies[c.strategy], p.machine + ' · ' + span(p)) : ''}
    ${kv('整批工时', t.duration + ' 分钟')}${kv('交期', clock(o.due))}${kv('释放', clock(t.release))}${kv('设备资格', t.eligible.join('、'))}</div>
    <p class="notice">${esc(tip)}</p>
    ${vm.page === 'desk' && vm.run?.status !== 'running' ? `<button class="project-entry live-link" data-act="execution" data-id="${id}">${icon('play', 16)}查看生产执行 <span>${t.protected ? '观察工序' : '可在沙盘调整'}</span>${icon('right', 15)}</button>` : ''}
    ${
      c && !t.protected
        ? `<button class="project-entry" data-act="project" data-id="${id}">
      ${icon('clock', 16)}开工推演 <span>${vm.result.headroom ? '余量 ' + vm.result.headroom[c.strategy].tasks[id].minutes + ' 分钟' : '核对顺延影响'}</span>${icon('right', 15)}</button>`
        : ''
    }
    ${vm.result && !t.protected && t.eligible.length > 1 && (!vm.result.intent.allow || vm.result.intent.blocked?.[id]) ? `<p class="notice amber">${!vm.result.intent.allow ? '当前方案仅允许原机加工。' : '已排除备选设备 ' + vm.result.intent.blocked[id].join('、') + '。'}</p>` : ''}
    <div class="line-title"><h3>工序依赖</h3><button class="text-button" data-act="locate-task" data-id="${id}">${icon('aim', 15)}在甘特图追踪</button></div><p class="task-flow">${t.after.length ? taskLinks(t.after) + ' → ' : ''}<b>${id}</b>${next.length ? ' → ' + taskLinks(next) : ''}${!next.length && !t.after.length ? ' · 独立任务' : ''}</p>
    ${
      w.fixed
        ? ''
        : `<h3>连续窗口</h3>${table(
            ['设备', '保留其他原时段', '乐观完工下界'],
            Object.keys(w.options).map((m) => [m, span(w.reserved[m]), clock(w.options[m].end)]),
          )}
    ${Object.entries(w.reserved)
      .map(([m, g]) =>
        g.blockers.length
          ? `<p class="subtext">${m} 避开 ${g.blockers.map((x) => esc(x.id) + ' ' + span(x)).join('、')}</p>`
          : '',
      )
      .join('')}
    <p class="subtext">下界只保留冻结任务、故障、外占与工序限制。空档需要放入完整方案后再验证。</p>`
    }
    ${c ? `<p class="subtext">本方案通过独立验证 · 调用 #${c.validation}</p>` : ''}`,
      'side',
    )
  } else if (act === 'machine') {
    const m = s.machines[id],
      st = vm.state[id],
      rows = Object.entries(plan(vm))
        .filter(([, p]) => p.machine === id)
        .sort((a, b) => a[1].start - b[1].start)
    const ev = events.filter((e) => e.target === id)
    modal(
      '设备日历',
      `<div class="machine-hero">${equipment(m.skills, st.active.length ? 'blocked' : st.status, id)}<div><h2>${id} · ${esc(m.name)}</h2><p>${machineStates[st.status]} · ${m.skills.map((x) => methods[x]).join('、')}</p></div></div>
    <div class="facts">${kv('设备可用起点', clock(m.available))}${kv('当前加工', st.running || '无')}</div>
    <section id="capacity" aria-live="polite"><p class="subtext">正在核对连续空档…</p></section>
    <h3>故障与外部占用</h3>${ev.map((e) => `<p><b>${eventLabel(e)}</b></p><p class="subtext">${esc(e.note)}</p>`).join('') || '<p>无异常时段。</p>'}
    <h3>${c ? strategies[c.strategy] : '原计划'}队列</h3>${table(
      ['任务', '执行状态', '安排时段'],
      rows.map(([i, row]) => [tinyTask(i), states[s.tasks[i].state], span(row)]),
    )}
    <p class="subtext">快照锁定在 ${clock(s.as_of)}，任务与设备状态取自课程资料。</p>`,
      'side',
    )
    return calendarDetails(vm, id)
  } else if (act === 'calendar') {
    const e = events.find((e) => e.id === id),
      affected = Object.keys(impact.direct).filter((t) => impact.direct[t].includes(id))
    modal(
      '异常详情',
      `<div class="detail-title"><strong>${e.target}</strong>${badge(machineStates[e.kind], 'amber')}</div>
    ${kv('区间', span(e))}${kv('持续', e.end - e.start + ' 分钟')}${kv('编号', e.id)}${kv('来源', { user: '本次对话', database: '课程数据库', scenario: '课程场景' }[e.origin])}
    <p>${esc(e.note)}</p><h3>直接影响</h3>${affected.map(tinyTask).join(' ') || '未与原计划直接重叠。'}`,
      'side',
    )
  } else if (act === 'order') {
    const o = s.orders[id],
      tasks = Object.keys(s.tasks).filter((k) => s.tasks[k].order === id)
    const end = Math.max(...tasks.map((i) => plan(vm)[i].end))
    modal(
      '订单交付',
      `<div class="detail-title"><strong>${id}</strong>${badge(o.name)}</div>
    <div class="facts">${kv('紧急程度', ['', '紧急', '普通', '较低'][o.priority])}${kv('批量', o.quantity + ' 件')}${kv('交期', clock(o.due))}${kv(c ? '预计完工' : '原定完工', clock(end))}</div>
    ${table(
      ['任务', '工序', '设备', '时段'],
      tasks.map((i) => [tinyTask(i), methods[s.tasks[i].method], plan(vm)[i].machine, span(plan(vm)[i])]),
    )}
    <p class="notice">${c ? (end > o.due ? '预计延期 ' + (end - o.due) + ' 分钟。' : end === o.due ? '压线按期，交付余量为 0 分钟。' : '预计按期交付。') : '当前为异常前原计划。'}</p>
    ${vm.page === 'desk' ? `<button data-act="track-order" data-id="${id}" class="text-button">${icon('graph', 16)}在订单轴中核对 ${icon('arrow', 14)}</button>` : ''}
    ${vm.result?.bounds[id].delay ? `<h3>交期下界</h3><p>${esc(vm.result.bounds[id].explanation)}</p>` : ''}`,
      'side',
    )
  }
}
