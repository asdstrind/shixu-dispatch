import {
  icon,
  esc,
  clock,
  span,
  methods,
  statuses,
  modes,
  stamp,
  eventLabel,
  modal,
  strategies,
  metrics,
} from './ui.js'
import { policySummary } from './policy.js'
import { byUrgency, limits } from './delivery.js'
export function sceneDesc(s) {
  const f = s.events.find((e) => e.kind === 'fault')
  const busy = s.events.filter((e) => e.kind === 'busy' && e.end > s.as_of)
  return `${f ? clock(f.end) + ' 恢复' : ''}${busy.length ? ' · ' + busy.map((e) => e.target + ' 外占').join('、') : ''}`
}
export function scenePicker(vm) {
  const rows = vm.boot.catalog
  const section = (label, filter) =>
    `<h3>${label}</h3><div class="scene-grid">${rows
      .filter(filter)
      .map(
        (
          s,
        ) => `<button class="scene-card ${s.ref === vm.s.ref ? 'current' : ''}" data-act="scene" data-id="${s.ref}">
    <span><b>${s.ref}</b> ${esc(s.title)} ${s.ref === vm.s.ref ? icon('check', 16) : ''}</span><small>${s.counts.orders} 单 · ${s.counts.tasks} 项任务 · ${s.counts.machines} 台设备</small>
    <span>${s.events.map((e) => `<small>${eventLabel(e)}</small>`).join('')}</span></button>`,
      )
      .join('')}</div>`
  modal(
    '选择生产快照',
    `<p class="subtext">切换后开启独立对话，保留当前记录。场景只加载课程事件和任务要求，不会自动调用模型。</p>
  ${section('规定场景', (s) => s.ref.startsWith('S'))}${section('扩展场景', (s) => /^E\d/.test(s.ref))}${section('数据库快照', (s) => s.ref === s.dataset)}`,
    'wide',
  )
}
export function prompts(vm) {
  const { s, impact } = vm
  const focus = Object.keys(impact.direct)[0] || Object.keys(s.tasks).find((k) => !s.tasks[k].protected)
  return [
    s.instruction
      ? s.description + s.instruction
      : '请比较当前异常下的任务右移与设备替代方案，优先保障急单和交期。',
    focus + ' 可以用哪些设备，最早什么时候能加工？',
    '哪些任务会受影响？',
    '哪些设备有连续空档？',
  ]
}
function welcome(vm) {
  const { s, events, impact } = vm
  const main = events.find((e) => e.kind === 'fault'),
    more = events.filter((e) => e.kind !== 'fault' && e.end > s.as_of)
  const active = Object.keys(impact.direct)
  const heading = main ? `${main.target} 故障，预计 ${clock(main.end)} 恢复` : '已读取车间快照'
  const hints = prompts(vm)
  return `<div class="welcome">
   <section class="brief">
     <div class="assistant-kicker">${icon('flash', 15)}当前异常</div><strong>${heading}</strong>
     ${more.length ? `<p>${more.map(eventLabel).join('，')}。</p>` : ''}
     <p>${active.length ? '原计划中 ' + active.join('、') + ' 与异常时段冲突。' : '未发现直接冲突。'}${impact.possible.length ? '另有 ' + impact.possible.length + ' 项任务可能受影响。' : ''}</p>
     <button data-act="quick" class="primary run-prompt">${s.instruction ? '分析场景 ' + s.ref : '比较调整方案'}${icon('arrow', 17)}</button>
   </section>
   <section class="presets">
     <div class="line-title"><h3>课程场景</h3><button class="xg-button" data-act="walkthrough" title="离线复算三条 S2 实测问答，进入执行推演">${icon('play',13)} S2 实测推演</button><button class="text-button" data-act="scenes">全部 8 个 ${icon('right', 14)}</button></div>
     ${vm.boot.catalog
       .filter((x) => x.ref.startsWith('S'))
       .map(
         (x) => `<button data-act="scene" class="preset ${s.ref === x.ref ? 'here' : ''}" data-id="${x.ref}">
       <span class="code">${x.ref}</span><b>${esc(x.title)}</b><small>${sceneDesc(x)}</small>${icon('right', 14)}</button>`,
       )
       .join('')}
   </section>
   <section class="quick-questions"><h3>快速提问</h3>${hints
     .slice(1, 4)
     .map((q, i) => `<button data-act="prompt" data-id="${i + 1}">${esc(q)}${icon('diagonal', 15)}</button>`)
     .join('')}</section>
  </div>`
}
const stages = {
  understand: '理解输入',
  snapshot: '读取计划',
  lookup: '查询',
  recovery: '恢复推演',
  retrieve: '调度知识',
  impact: '分析影响',
  choose: '选择策略',
  repair: '试算校验',
  compare: '比较方案',
  publish: '复核结果',
  headroom: '开工余量',
}
export function progress(vm) {
  const log = vm.progress || []
  const latest = log.findLast((e) => e.type === 'stage')
  const tools = log.filter((e) => e.type === 'tool').length
  const models = log.filter((e) => e.type === 'decision').length
  const recent = log.at(-1)
  const message =
    recent?.type === 'indexing'
      ? `正在建立课程规则索引 · ${recent.end} / ${recent.total}`
      : recent?.type === 'chunk'
        ? '接收模型响应 · ' + recent.count + ' 个片段'
        : recent?.type === 'model_error'
          ? recent.message
          : latest?.label || '提交现场信息'
  const seen = [...new Set(log.filter((e) => e.type === 'stage' && stages[e.name]).map((e) => e.name))]
  const checked = log.filter((e) => e.type === 'tool' && e.name === 'validate_plan').length
  return `<div class="agent-tag"><span class="spinner"></span>正在分析</div>
    <div class="progress-steps">${seen.map((step, i) => `<span class="${i === seen.length - 1 ? 'active' : ''}">${i === seen.length - 1 ? '' : icon('check', 13)}${stages[step]}</span>`).join('')}</div>
    <p class="stage-label">${esc(message)}</p><small>${tools} 次工具调用${checked ? ' · 校验 ' + checked + ' 项候选' : ''}${vm.run.mode === 'live' ? ' · ' + models + ' 次模型决策' : ''}</small>`
}
function delayProof(proof) {
  if (!proof?.length) return ''
  return `<details class="delay-proof"><summary>查看延期下界与工序依据</summary>${proof.map((t) => `<p>${esc(t)}</p>`).join('')}</details>`
}
function supplement(node) {
  const answer = node.supplement
  return `<div class="local-review"><span>${icon('verify', 14)}本地复核 · ${answer.delivery_check ? '按已确认日历核对交期' : '按上轮方案补充解释'}</span>
    <strong>${esc(answer.title)}</strong>
    ${answer.lines.map((text) => `<p>${esc(text)}</p>`).join('')}
    ${delayProof(answer.proof)}
    <details><summary>原始记录 · ${esc(modes[node.mode])} · ${esc(statuses[node.status])}</summary><p>${esc(node.message)}</p></details>
  </div>`
}
function deliveryBarrier(r, chain, due) {
  const first = chain.find((i) => r.windows[i]?.end > due && r.windows[i]?.options)
  if (!first) return ''
  const t = r.snapshot.tasks[first]
  const starts = Object.entries(r.windows[first].options).map(([m, g]) => `${esc(m)} 最早 ${clock(g.start)}`)
  return `<p class="barrier">${esc(first)} 需连续${esc(methods[t.method])} ${t.duration} 分钟。${starts.join('、')} 可开工，最快也要到 ${clock(r.windows[first].end)} 才能完成这道工序。</p>`
}
function recommendation(r) {
  const e = r.explanation
  const p = r.candidates[r.recommended]
  // "Earliest" needs both a lower bound and a validated plan attaining that bound.
  const match = Object.entries(p.orders).find(
    ([id, o]) => o.urgent && o.delay > 0 && r.bounds?.[id]?.end === o.end && r.bounds[id].delay === o.delay,
  )
  if (!match)
    return `<strong>${esc(e.headline)}</strong>
      <p class="answer-summary ${e.risks.length ? 'late-text' : ''}">${esc(e.summary)}</p>
      ${[...e.reasons, ...e.risks].map((t) => `<p>${esc(t)}</p>`).join('')}`
  const [id, o] = match
  const chain = r.bounds[id].chain
  const onlyRoute = e.risks.length === 1 && Object.keys(p.changes).every((i) => chain.includes(i))
  const lines = onlyRoute ? e.reasons.slice(1) : [e.summary, ...e.reasons, ...e.risks]
  return `<strong>${esc(id)} 无法按期交付</strong>
   <div class="due-verdict">
     <span>订单交期<b>${clock(o.due)}</b></span><span>最早完工<b>${clock(o.end)}</b></span><span>至少延期<b>${o.delay} 分钟</b></span>
   </div>
   ${deliveryBarrier(r, chain, o.due)}
   <p class="answer-summary">${esc(e.headline)}</p>
   <button data-act="track-order" data-id="${esc(id)}" data-strategy="${r.recommended}" class="due-route" aria-label="查看 ${esc(id)} 推荐方案的订单路线">
    ${chain.map((i) => `<span><b>${esc(i)}</b><span>${esc(p.plan[i].machine)} · ${esc(methods[r.snapshot.tasks[i].method])}</span><time>${span(p.plan[i])}</time></span>`).join('')}
    <small>查看订单路线 ${icon('right', 13)}</small>
   </button>
   ${lines.map((t) => `<p>${esc(t)}</p>`).join('')}`
}
function decisionTrail(run) {
  const r = run.result
  const events = run.events
  const tools = events.filter((x) => x.type === 'tool')
  const source = { decision: '模型', local: '本地规则', replay: '回放' }
  const accepted = events.filter((x) => Object.hasOwn(source, x.type))
  const actor = (name) => source[accepted.find((e) => e.tool === name)?.type] || '工作流'
  const count = events.filter((e) => e.type === 'decision').length
  const label = count ? count + ' 次模型决策' : run.mode === 'replay' ? '记录回放' : '本地规则'
  const score = metrics[r.decision.criterion] || (r.decision.criterion === 'tie' ? '指标相同' : '仅一案可用')
  const feedback = events.find((e) => e.type === 'feedback')
  const rows = [
    ...(r.intent.resolution ? [['核对', r.intent.resolution.reason]] : []),
    [
      '读取',
      '快照 #' +
        r.source_call +
        ' · ' +
        Object.keys(r.impact.direct).length +
        ' 项直接受阻 · ' +
        r.impact.protected.length +
        ' 项锁定',
    ],
    [
      '检索',
      Object.keys(r.evidence).length +
        ' 条依据 · ' +
        (r.retrieval?.status === 'hybrid' ? '关键词 + 向量' : '关键词与编号'),
    ],
    [actor('choose_repair'), '首试' + strategies[r.first.strategy] + ' · ' + r.first.rule],
    ...(feedback ? [['反馈', feedback.reason]] : []),
    ['试算', r.trials.filter((t) => t.valid).length + ' / ' + r.trials.length + ' 个候选通过独立校验'],
    [
      actor('recommend_plan'),
      strategies[r.recommended] + ' · ' + score + ' · ' + r.decision.references.join('、'),
    ],
    ['复核', '推荐校验 #' + r.verified + ' · ' + r.candidates[r.recommended].checks.length + ' 项通过'],
  ]
  const call = tools.find((t) => t.name === 'start_limits')
  if (call && r.headroom)
    rows.push([
      '余量',
      '边界验证 #' +
        call.call +
        ' · ' +
        Object.values(r.headroom).reduce((n, x) => n + x.checked, 0) +
        ' 次正推',
    ])
  return `<details class="trail-summary"><summary>${icon('trace', 15)}决策路径<span>${label} · ${tools.length} 次工具调用</span>${icon('down', 14)}</summary>
    <div>${rows.map(([who, what]) => `<p><b>${esc(who)}</b><span>${esc(what)}</span></p>`).join('')}</div>
  </details>`
}
function reminder(vm) {
  const r = vm.run.result
  const basis = { ...vm, result: r, choice: r.recommended, candidate: r.candidates[r.recommended] }
  const facts = limits(basis),
    zero = byUrgency(basis).filter((i) => !facts[i].minutes)
  if (!zero.length) return ''
  const i = zero[0],
    jobs = facts[i].limiting
  const together = zero.filter((k) => facts[k].limiting.join() === jobs.join())
  return `<button class="agent-watch" data-act="project" data-id="${i}" data-strategy="${r.recommended}">
    ${icon('clock', 16)}<span><b>${together.join('、')} 开工余量为零</b>
    <small>任一项晚开工，${jobs.join('、')} 的延期就会增加</small></span>${icon('right', 15)}
    </button>`
}
function turn(vm, node) {
  const latest = vm.run?.id === node.id,
    run = vm.run
  const e = latest && run.result?.explanation
  const review =
    latest &&
    (node.supplement ||
      ((run.result?.intent?.strategy_review || run.result?.answer?.review === 'alternatives') &&
        run.result.answer))
  const replayable =
    latest && run.mode === 'live' && run.status === 'done' && run.events.some((x) => x.type === 'decision')
  const mode = node.supplement ? '原记录' : node.display === 'local' ? '本地核对' : modes[node.mode]
  return `<article class="turn ${latest ? 'current' : ''}">
    <div class="user-bubble">${esc(node.text)}</div>
    <div class="message-label">${icon('sparkle', 16)}调度智能体 <small>${node.hypothetical ? '假设试算 · ' : ''}${mode} · ${stamp(node.created)}</small></div>
    ${
      latest && run.status === 'running'
        ? `<div class="working"><div id="progress" aria-live="polite">${progress(vm)}</div><button class="small-button" data-act="cancel">${icon('stop', 14)}取消分析</button></div>`
        : `<div class="answer">
      ${node.reference ? `<div class="turn-reference">${icon('branch', 14)}<span>${esc(node.reference.reason)}</span></div>` : ''}
      ${
        e
          ? `${node.hypothetical ? '<p class="hypothesis-hint">假设试算已完成，原计划和后续对话条件保持不变。</p>' : ''}${recommendation(run.result)}
       ${delayProof(e.proof)}
       <div class="validated">${icon('verify', 15)}推荐方案通过独立验证</div>
       ${reminder(vm)}${decisionTrail(run)}`
          : node.supplement
            ? supplement(node)
            : node.status === 'done'
              ? (node.title ? `<strong>${esc(node.title)}</strong>` : '') +
                node.reply.map((t) => `<p>${esc(t)}</p>`).join('') +
                (latest ? delayProof(run.result?.answer?.proof) : '')
              : `<strong>${node.status === 'clarify' && !node.pending ? '请核对本轮要求' : statuses[node.status]}</strong><p>${esc(node.message)}</p>`
      }
       ${latest && node.pending && node.kind === 'query' ? '<p class="notice amber">上一条异常仍待补充，查询未改变已确认条件。</p>' : ''}
       ${latest && run.result?.retrieval?.message ? `<p class="notice amber">${esc(run.result.retrieval.message)}</p>` : ''}
       ${
         latest
           ? `<div class="turn-actions">
       ${node.supplement?.delivery_check ? `<button class="review-action" data-act="retry">${icon('reset', 14)}按原文重新分析</button>` : ''}
       ${node.supplement?.preset && vm.boot.archives.course421?.includes(run.ref) ? `<button data-act="sample" data-id="${run.ref}" data-channel="course421">${icon('play', 14)}回放同场景实测</button>` : ''}
       ${run.result?.answer?.delivery_check && !run.result.answer.based_on ? `<button class="review-action" data-act="assess-delivery">${icon('balance', 14)}比较调整方案</button>` : ''}
       ${run.result?.answer?.projection && run.result.answer.based_on === vm.sourceRun?.id ? `<button data-act="project" data-id="${run.result.answer.projection.task}" data-strategy="${run.result.answer.strategy}" data-minutes="${run.result.answer.projection.minutes}">${icon('clock', 14)}查看开工推演</button>` : ''}
       ${run.result?.answer?.strategy && !run.result.answer.projection && run.result?.intent?.headroom && run.result.answer.based_on === vm.sourceRun?.id ? `<button data-act="project" data-strategy="${run.result.answer.strategy}">${icon('clock', 14)}逐项推演</button>` : ''}
       ${(e || run.result?.recovery) && run.result.intent.events.some((e) => e.kind === 'fault') ? `<button data-act="recovery">${icon('clock', 14)}恢复推演</button>` : ''}
       ${review?.based_on && review.based_on === vm.sourceRun?.id && vm.result ? `<button class="review-action" data-act="differences">${icon('balance', 14)}查看方案差异</button>` : ''}
       ${e ? `<button data-act="execution">${icon('play', 14)}观察执行</button>` : ''}
       ${node.hypothetical ? `<button data-act="adopt">${icon('branch', 14)}填入假设条件</button>` : ''}
       ${run.result?.revision || (run.result?.answer?.review === 'revision' && vm.result?.revision) ? `<button data-act="revision">${icon('branch', 14)}与上一版对比</button>` : ''}
       ${run.mode === 'replay' && run.replay_of ? `<button data-act="original">${icon('history', 14)}查看原始实测</button>` : ''}
       ${run.result?.evidence && Object.keys(run.result.evidence).length ? `<button data-act="evidence">${icon('book', 14)}知识依据</button>` : ''}
       <button data-act="audit">${icon('trace', 14)}执行记录</button>
       ${['failed', 'cancelled', 'interrupted'].includes(node.status) ? `<button data-act="retry">${icon('reset', 14)}重试</button>` : ''}
       ${node.status === 'failed' && run.mode === 'live' && vm.mode === 'live' ? `<button data-act="retry-offline">${icon('device', 14)}改用离线试算</button><button data-act="settings">${icon('setting', 14)}检查连接</button>` : ''}
       ${replayable ? `<button data-act="replay">${icon('history', 14)}离线回放</button>` : ''}
       </div>${e ? '<button class="primary show-board" data-act="mobile-plan">查看计划对照</button>' : ''}`
           : `<button class="text-button" data-act="history-item" data-id="${node.id}">从此轮继续 ${icon('branch', 14)}</button>`
       }
      </div>`
    }
   </article>`
}
export function assistant(vm) {
  const running = vm.run?.status === 'running',
    mode = vm.mode,
    policy = vm.run?.context || {},
    earlier = vm.trail[0]?.parent,
    restricted = policy.allow === false || Object.keys(policy.blocked || {}).length > 0
  return `<div class="agent-top ${vm.run ? 'compact' : ''}">
   <div><h2>${icon('sparkle', 22)}调度智能体</h2><p>${vm.run ? (earlier ? '最近 ' : '当前对话 · ') + vm.trail.length + ' 轮' : '分析异常，比较可执行的调整方案'}</p></div>
   ${vm.run ? `<button class="new-session" data-act="fresh">${icon('plus', 16)}新对话</button>` : ''}</div>
   <div class="messages">${earlier ? `<button class="text-button earlier" data-act="earlier-turns" data-id="${earlier}">${icon('history', 15)}查看更早的对话</button>` : ''}${vm.run ? vm.trail.map((t) => turn(vm, t)).join('') : welcome(vm)}</div>
   <div class="composer-wrap"><form id="composer"><textarea id="query" aria-label="报告异常或提问" maxlength="600" rows="2" placeholder="${vm.trail?.at(-1)?.pending ? '补充设备或时间信息…' : vm.run ? '继续追问，或补充新的异常…' : '描述异常，或询问生产计划…'}">${esc(vm.draft)}</textarea>
   <div class="send-row"><div class="flex"><button class="mode-button" type="button" data-act="mode" aria-label="选择运行方式，当前${modes[mode]}" ${running ? 'disabled' : ''}>${icon(mode === 'live' ? 'cpu' : 'device', 15)}<span>${modes[mode]}</span>${icon('down', 13)}</button>
   <button class="report-events" type="button" data-act="incidents" ${running ? 'disabled' : ''}>${icon('edit', 15)}填报异常</button>
   <button class="report-events ${restricted ? 'active' : ''}" type="button" data-act="policy" aria-label="换机范围" title="当前对话 · ${esc(policySummary(policy))}" ${running ? 'disabled' : ''}>${icon('swap', 15)}${policy.allow === false ? '仅原机' : restricted ? '已限制' : '换机'}</button>
   <button class="report-events" type="button" data-act="inspect" aria-label="发送前核对" title="发送前在本地核对" ${running ? 'disabled' : ''}>${icon('verify', 15)}核对</button></div>
    <button class="send" aria-label="发送" title="Enter 发送，Shift + Enter 换行" ${running ? 'disabled' : ''}>${icon('up', 19)}</button></div></form>
    <small>${icon('lock', 12)}${mode === 'live' ? '云端模型 · 仅输入脱敏的现场信息' : '本地算法 · 不调用云端模型'}</small>
   </div>`
}
