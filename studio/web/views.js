import {
  $,
  api,
  esc,
  icon,
  iconBtn,
  kv,
  badge,
  options,
  table,
  clock,
  span,
  stamp,
  strategies,
  modes,
  statuses,
  empty,
  pre,
  modal,
  download,
} from './ui.js'
import { exchange } from './platform.js'
import { deliveries, planTable, machines, title } from './board.js'
import { metrics } from './ui.js'
const toolNames = {
  interpret_report: '识别异常与目标',
  choose_repair: '选择首试策略',
  recommend_plan: '比较并决策',
  read_snapshot: '读取原始快照',
  analyze_impact: '分析受影响任务',
  equipment_state: '设备状态与队列',
  search_knowledge: '检索调度知识',
  resource_windows: '计算可用窗口',
  task_window: '补查任务窗口',
  delivery_bounds: '计算交付下界',
  right_shift: '任务右移',
  substitute: '设备替代',
  validate_plan: '独立约束验证',
  compare: '指标逐项比较',
  verify_recommendation: '复核推荐方案',
  recheck_windows: '重新检查空档',
  lookup: '查询现场事实',
  start_limits: '开工余量与边界核验',
  project_start: '推迟开工与交付影响',
}
const events = {
  request: '模型请求',
  decision: '模型决策',
  local: '离线决策',
  replay: '存档决策',
  sole_choice: '单一可行策略',
  model_error: '模型异常',
  rejected: '决策修正',
  intent_resolution: '查询与试算请求核对',
  followup: '追问引用',
  tool_error: '工具失败',
  feedback: '反馈调整',
  invalid: '候选未通过',
  protocol: '输出方式切换',
  fault: '执行失败',
}
events.decision_feedback = '独立核对反馈'
Object.assign(events, { semantic: '向量检索', semantic_replay: '检索排名回放', indexing: '建立课程规则索引' })
const labels = { rule: '规则', case: '历史案例' }
function docView(d, open = false) {
  return `<details class="document" ${open ? 'open' : ''}><summary>${badge(d.id, d.kind === 'case' ? 'amber' : 'green')}<b>${esc(d.title)}</b>${icon('down', 15)}</summary>
    <div class="doc-copy">${d.body
      .split('\n')
      .filter((r) => r.trim())
      .map((r) => `<p>${esc(r.replace(/^[-*]\s+|\*\*/g, ''))}</p>`)
      .join('')}
      <small>${d.kind === 'case' ? '历史教学案例，参数不用于当前快照。' : ''}${esc(d.file)} · 第 ${d.line} 行</small>
      ${d.call ? `<small>工具 #${d.call} · ${esc(d.source_query)}</small>` : ''}
      ${d.rank ? `<small>关键词排名 ${d.rank.bm25 || '—'} · 语义排名 ${d.rank.vector || '—'} · 融合分 ${d.rank.fusion}</small>` : ''}
      <details><summary>适用范围和来源校验</summary><p>${esc(d.scope)}</p><code>SHA-256 ${d.file_sha256}</code></details></div></details>`
}
export function evidence(run) {
  const r = run.result,
    used = new Set([r.first?.rule, ...(r.decision?.references || [])])
  const docs = Object.values(r.evidence).sort(
    (a, b) => Number(used.has(b.id)) - Number(used.has(a.id)) || a.id.localeCompare(b.id),
  )
  const description =
    r.retrieval?.status === 'hybrid'
      ? `BM25 + ${esc(r.retrieval.model)} · ${r.retrieval.dimension} 维 · 排名融合`
      : '本地关键词与规则编号'
  modal(
    '知识依据',
    `<p class="subtext">${description}</p><p class="subtext">${r.decision ? '首试与最终决策引用 ' + [...used].join('、') + '。' : ''}共检索到 ${docs.length} 条依据。点击标题查看规则释义和定位。</p>${docs.map((d) => docView(d, used.has(d.id))).join('')}`,
    'side',
  )
}
export function revision(vm) {
  const r = vm.result.revision
  const diff = Object.entries(r.metrics).map(([id, m]) => [
    metrics[id],
    m.before,
    m.after,
    `<span class="${m.delta > 0 ? 'late-text' : m.delta < 0 ? 'success' : ''}">${m.delta > 0 ? '+' : ''}${m.delta}</span>`,
  ])
  const cell = (p) => `<b>${p.machine}</b> ${span(p)}`
  const changes = Object.entries(r.changes).map(([id, c]) => [id, cell(c.before), cell(c.after)])
  modal(
    '两版推荐对比',
    `<div class="line-title"><h3>${strategies[r.before]} → ${strategies[r.after]}</h3>
    <button class="text-button" data-act="history-item" data-id="${r.previous}">打开上一版 ${icon('right', 14)}</button></div>
    <p>对比本轮和同一对话中上一版通过验证的推荐。两版均从原始计划计算，时间差以分钟计。</p>
    ${table(['指标', '上一版', '本轮', '变化'], diff)}
    <h3>${changes.length} 项任务不同</h3>${changes.length ? table(['任务', '上一版', '本轮'], changes) : '<p>任务时段与设备均保持上一版安排。</p>'}`,
    'wide',
  )
}
export async function original(vm) {
  const id = vm.run.replay_of
  let record
  const provider = vm.run.profile?.id
  const channel =
    provider === 'course'
      ? { '4.1.0': 'course41', '4.2.0': 'course42', '4.2.1': 'course421', '5.0.0': 'course50' }[vm.run.result?.version] || provider
      : provider
  if (vm.boot.archives[channel]?.includes(vm.run.ref)) {
    const sample = await api('samples/' + vm.run.ref + '?channel=' + channel)
    if (sample.id === id) record = sample
  }
  record = record || (await api('runs/' + id))
  if (record.mode !== 'live' || record.id !== id) throw Error('找不到对应的实测记录。')
  audit(record, vm.boot, true)
  $('#save-original').onclick = () =>
    download('live-' + record.ref + '-' + record.id.slice(0, 8) + '.json', JSON.stringify(record, null, 2))
}
export function audit(run, boot, archive = false) {
  const model = run.events.filter((e) => e.type === 'decision'),
    tools = run.events.filter((e) => e.type === 'tool'),
    r = run.result
  const tokens = run.events.reduce((n, e) => n + (e.usage?.total_tokens || 0), 0)
  const verified =
    r?.kind === 'schedule'
      ? `<h3>方案验证</h3>${Object.values(r.candidates)
          .filter((c) => c.valid)
          .map(
            (
              c,
            ) => `<details class="call"><summary>${icon('verify', 16)}${strategies[c.strategy]} · #${c.validation} · ${c.checks.length} 项通过</summary>
    <div class="checks">${c.checks.map((k) => `<p>${icon('check', 15)}${boot.checks[k][0]}<small>${boot.checks[k][1]}</small></p>`).join('')}</div><code>${c.plan_sha256}</code></details>`,
          )
          .join('')}`
      : ''
  const activity = run.events
    .filter((e) => e.type !== 'chunk')
    .map((e) => {
      if (e.type === 'stage') return `<h4>${esc(e.label)}</h4>`
      const label = e.type === 'tool' ? '#' + e.call : events[e.type] || e.type
      const item =
        e.name === 'measure_recovery'
          ? '逐分钟推演与验证'
          : toolNames[e.name || e.tool] || e.name || e.tool || ''
      return `<details class="call"><summary>${badge(label, e.type.includes('error') || e.type === 'rejected' ? 'amber' : e.type === 'decision' ? 'green' : '')}<b>${esc(item)}</b><small>${e.elapsed_ms != null ? e.elapsed_ms + ' ms' : e.at.slice(11, 19)}</small></summary>
     ${e.reason ? `<p>${esc(e.reason)}</p>` : ''}${pre(e)}</details>`
    })
    .join('')
  const mode =
    run.mode === 'live' && run.status !== 'running' && !run.events.some((e) => e.type === 'request')
      ? '本地核对'
      : modes[run.mode]
  modal(
    archive ? '原始实测记录' : '执行记录',
    `<p class="subtext">${run.id}</p>
    ${archive ? `<button class="small-button" id="save-original">${icon('export', 15)}保存原始 JSON</button><p>${stamp(run.created)} · 已存档的真实调用，本次查看不消耗额度。</p>` : ''}
    <div class="facts">${kv('运行方式', mode)}${kv('模型', run.profile?.model || '本地规则')}${kv('模型决策', model.length + ' 次')}${kv('工具调用', tools.length + ' 次')}${kv('状态', statuses[run.status])}${kv('返回用量', tokens ? tokens + ' tokens' : '—')}</div>${verified}<h3>运行过程</h3>${activity}<p class="subtext">记录摘要</p><code>${run.digest}</code>`,
    'side audit',
  )
}
export async function handover(vm) {
  const { sourceRun: run, choice, candidate } = vm
  modal('交接摘要', '<p class="handover-slot">正在对照当前课程原件…</p>', 'wide')
  const slot = $('.handover-slot')
  const brief = await api('runs/' + run.id + '/brief?strategy=' + choice)
  if (!slot.isConnected || !$('#overlay').open) return
  if (brief.plan_sha256 !== candidate.plan_sha256 || brief.strategy !== choice)
    throw Error('方案校验不一致，请重新打开。')
  slot.outerHTML = `<pre class="handover-text">${esc(brief.text)}</pre>
    <div class="line-title"><button class="text-button" data-act="export">${icon('left', 15)}返回导出</button>
    <button class="primary" id="save-brief">${icon('export', 15)}保存交接摘要</button></div>`
  $('#save-brief').onclick = () =>
    download(
      (run.result.intent.hypothetical ? '假设-' : '') +
        '交接-' +
        run.ref +
        '-' +
        strategies[choice] +
        '-' +
        run.id.slice(0, 8) +
        '.txt',
      '\ufeff' + brief.text,
      'text/plain;charset=utf-8',
    )
}
export function exportMenu(vm) {
  const r = vm.sourceRun.result
  modal(
    '导出计划',
    `${r.intent.hypothetical ? '<p class="notice amber">本次导出为假设试算，仅供比较。当前对话仍沿用之前的条件。</p>' : ''}<p>已验证的推荐方案为 <b>${strategies[r.recommended]}</b>。${vm.choice !== r.recommended ? '当前预览的是备选方案。' : ''}</p>
  <div class="method-options"><button data-act="brief">${icon('order', 22)}<span><b>交接摘要 · ${strategies[vm.choice]}${vm.choice !== r.recommended ? '（备选）' : ''}</b><small>当前所选方案的变更、开工余量和交期，核对后保存为 TXT</small></span>${icon('right')}</button>
    <button data-act="download-json">${icon('file', 22)}<span><b>完整 JSON</b><small>包含原计划、所有候选、指标、异常、知识依据及执行记录</small></span>${icon('export')}</button>
    <button data-act="download-csv">${icon('table', 22)}<span><b>推荐计划 CSV</b><small>含新旧时段、换机、开工偏移和订单延期，可用 Excel 打开</small></span>${icon('export')}</button>
    <button data-act="download-svg">${icon('schedule', 22)}<span><b>甘特图 SVG</b><small>可缩放的原计划与推荐方案对照图，附异常时段和交付明细</small></span>${icon('export')}</button></div>`,
  )
}
export async function downloadPlan(vm, format) {
  const run = vm.sourceRun
  const headers = { 'X-Dispatch': $('meta[name="dispatch-token"]').content }
  const r = await exchange('/api/runs/' + run.id + '/' + format, { headers })
  if (!r.ok) throw new Error((await r.json()).error)
  download(
    (run.result?.intent.hypothetical ? 'simulation-' : 'dispatch-') +
      run.ref +
      '-' +
      run.id.slice(0, 8) +
      '.' +
      format,
    await r.blob(),
    r.headers.get('Content-Type'),
  )
}
export function database(vm) {
  const complete = {
    ...vm,
    candidate: null,
    result: null,
    events: vm.base.snapshot.events,
    state: vm.base.state,
    impact: vm.base.impact,
    windows: vm.base.windows,
  }
  return `<div class="page-title"><div><h1>计划与设备</h1><p>${esc(vm.s.name)} · ${clock(vm.s.as_of)} 快照 · 只读原计划</p></div><button class="small-button" data-act="scenes">${icon('factory', 16)}${vm.s.ref}${icon('down', 15)}</button></div>
 ${machines(complete)}
 <section class="panel"><div class="panel-head">${title('schedule', '原始计划')}${badge('工时按整批计')}</div>${planTable(complete, true)}</section>${deliveries(complete)}
 <section class="panel info-section">${title('database', '数据来源')}<p>03_车间动态调度 · dynamic_dispatching.db</p><code>${vm.s.source.sha256}</code>
 ${vm.s.applied.length ? `<details><summary>本场景已应用 ${vm.s.applied.length} 项变化</summary>${pre(vm.s.applied)}</details>` : ''}</section>`
}
export function library() {
  return `<div class="page-title"><div><h1>调度知识</h1><p>规则释义 · 32 条规则与 6 个历史案例</p></div></div>
   <section class="panel directory"><div class="filters"><label class="search">${icon('search')}<input id="kb-search" type="search" maxlength="160" placeholder="搜索规则编号、术语或现场问题" aria-label="检索知识"></label>
   <select id="kb-kind" aria-label="知识类型">${options({ all: '全部知识', ...labels }, 'all')}</select></div><div id="documents"></div></section>`
}
let kbVersion = 0
export async function search() {
  const requested = ++kbVersion,
    target = $('#documents')
  if (!target) return
  const params = new URLSearchParams({ q: $('#kb-search').value, kind: $('#kb-kind').value })
  const { items } = await api('knowledge?' + params).finally(() => {
    if (requested === kbVersion) target.inert = false
  })
  if (requested === kbVersion)
    target.innerHTML = items.length
      ? items.map((x) => docView(x, items.length === 1)).join('')
      : empty('没有匹配的证据。可尝试“设备替代”或规则编号。')
}
export function archives() {
  return `<div class="archives xg-latest">
    <button data-act="walkthrough" class="xg-card">${icon('play',18)}
      <span><b>进入 S2 实测推演</b><small>从 T06 受阻到 T05 试排，再看如何保留人工指定。三处追问在本机复算。</small></span>
      ${icon('right',15)}
    </button>
  </div>`
}
export function history(vm) {
  return `<div class="page-title"><div><h1>调度记录</h1><p>选择一轮查看结果或继续分析。模型实测、离线试算与历史回放分别标识。</p></div><div class="flex lab-history-actions"><button class="small-button" data-act="archive-lab">${icon('branch', 16)}沙盘分支</button><button class="small-button" data-act="system">${icon('database', 16)}数据维护</button></div></div>
  <section id="archives">${archives(vm)}</section>
  <section class="panel directory"><div class="filters">
    <label class="search">${icon('search')}<input type="search" id="history-query" placeholder="搜索问题或记录编号" aria-label="搜索历史"></label>
    <select id="history-mode" aria-label="运行方式">${options({ '': '全部方式', ...modes, local: '本地核对' }, '')}</select>
    <select id="history-status" aria-label="运行状态">${options({ '': '全部状态', ...statuses }, '')}</select>
    <select id="history-ref" aria-label="筛选场景">${options({ '': '全部快照', ...Object.fromEntries(vm.boot.catalog.map((x) => [x.ref, x.ref])) }, '')}</select></div>
    ${vm.run ? `<label class="session-filter"><input id="history-session" type="checkbox" value="${vm.run.session}">${icon('branch', 15)}只看当前对话和分支</label>` : ''}
    <div id="records"></div></section>`
}
let historyVersion = 0
export async function records(offset = 0) {
  const request = ++historyVersion,
    root = $('#records')
  if (!root) return
  const params = new URLSearchParams({
    q: $('#history-query').value,
    mode: $('#history-mode').value,
    status: $('#history-status').value,
    ref: $('#history-ref').value,
    session: $('#history-session:checked')?.value || '',
    limit: 20,
    offset,
  })
  root.inert = true
  const { items, total } = await api('runs?' + params).finally(() => {
    if (request === historyVersion) root.inert = false
  })
  if (request !== historyVersion) return
  root.innerHTML = items.length
    ? items
        .map(
          (row) => `<button class="record" data-act="history-item" data-id="${row.id}">
  <span class="code">${row.ref}</span><span class="record-info"><strong>${esc(row.text)}</strong><small>${stamp(row.created)} · ${row.hypothetical ? '假设试算 · ' : ''}${row.display === 'local' ? '本地核对' : modes[row.mode]}${row.profile && row.display !== 'local' ? ' · ' + esc(row.profile.model) : ''} · ${row.id.slice(0, 8)}</small></span>
  <span class="record-answer">${row.strategy ? strategies[row.strategy] + ' · ' + (row.metrics.late_orders ? row.metrics.late_orders + ' 单延期' : '全部按期') : row.kind === 'query' ? '现场查询' : ''}</span>
  ${badge(statuses[row.status], row.status === 'done' ? 'green' : row.status === 'failed' ? 'red' : 'amber')}${icon('right', 16)}</button>`,
        )
        .join('') +
      `<div class="pager">共 ${total} 轮 ${iconBtn('previous', 'left', '上一页', 'data-id="' + (offset - 20) + '" ' + (offset ? '' : 'disabled'))} ${1 + offset / 20} / ${Math.ceil(total / 20)} ${iconBtn('next', 'right', '下一页', 'data-id="' + (offset + 20) + '" ' + (total > offset + 20 ? '' : 'disabled'))}</div>`
    : empty('暂无匹配的调度记录。')
}
