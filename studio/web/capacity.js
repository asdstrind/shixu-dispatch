import { $, api, badge, clock, esc, icon, span } from './ui.js'

function track(calendar, events, id) {
  const { start, end } = calendar
  const pos = (n) => Math.max(0, Math.min(1, (n - start) / (end - start)))
  const mark = (row, cls) => {
    const x = pos(row.start),
      w = pos(row.end) - x
    return w > 0 ? `<i class="${cls}" style="left:${x * 100}%;width:${w * 100}%"></i>` : ''
  }
  const free = calendar.machines[id].windows.map((w) => mark(w, 'free')).join('')
  const reservations = events
    .filter((e) => e.target === id)
    .map((e) => mark(e, e.kind === 'fault' ? 'stop' : 'held'))
    .join('')
  return `<span class="usage" aria-hidden="true">${free}${reservations}</span>`
}
export function miniCalendar(vm, id) {
  const cal = vm.base.capacity
  if (!cal || cal.start >= cal.end) return ''
  const machine = cal.machines[id]
  const info = `原计划 ${span(cal)} · ${machine.windows.length ? '最长空档 ' + machine.longest + ' 分钟' : '无连续空档'}`
  return `<span class="mini-calendar" title="${esc(info)}">${track(cal, vm.events, id)}<span class="visually-hidden">${esc(info)}</span></span>`
}
export async function calendarDetails(vm, id) {
  const target = $('#capacity')
  try {
    const data = vm.candidate
      ? await api('runs/' + vm.sourceRun.id + '/capacity?strategy=' + vm.choice)
      : vm.base.capacity
    if (!target.isConnected) return
    const { windows, minutes, longest } = data.machines[id]
    target.innerHTML = `<div class="line-title"><h3>连续空档</h3>${badge('最长 ' + longest + ' 分钟', longest ? 'green' : '')}</div>
    <div class="capacity-chart"><div class="capacity-axis"><span>${clock(data.start)} 快照</span><span>${clock(data.end)} 最晚交期</span></div>
    ${track(data, vm.events, id)}
    <div class="capacity-key"><span>队列占用</span><span>空档</span>${vm.events.some((e) => e.target === id && e.end > data.start && e.start < data.end) ? '<span>设备受限</span>' : ''}</div></div>
    <div class="free-slots">${windows.map((w) => `<div>${icon('clock', 14)} ${span(w)} <b>${w.end - w.start} 分</b></div>`).join('') || '<p>最晚交期前没有连续空档。</p>'}</div>
    <p class="subtext">扣除${vm.candidate ? '当前预览' : '原计划'}队列及设备受限时段，共余 ${minutes} 分钟。任务还需满足整批工时、工序和物料要求。</p>`
  } catch (error) {
    if (target.isConnected)
      target.innerHTML = `<p class="notice amber" role="alert">${esc(error.message)}</p>`
  }
}
