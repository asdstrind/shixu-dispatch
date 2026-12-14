import {
  $,
  $$,
  api,
  esc,
  icon,
  iconBtn,
  modal,
  toast,
  dismissToast,
  close,
  follow,
  strategies,
} from './ui.js'
import {
  tab,
  saveView,
  restoreView,
  beginSubmission,
  acknowledged,
  recoverSubmission,
  clearSubmission,
} from './session.js'
import { board } from './board.js'
import { Execution } from './execution.js'
import { differences } from './review.js'
import {
  gantt,
  zoomTools,
  zoomAction,
  bindTips,
  syncPanTools,
  revealTrace,
  locate,
  captureTasks,
  transitionTasks,
} from './timeline.js'
import { assistant, progress, prompts, scenePicker } from './assistant.js'
import { active, available, connections, changeConnection, modeMenu, systemInfo } from './connections.js'
import { detail } from './details.js'
import { incidentEditor } from './incidents.js'
import { recovery } from './recovery.js'
import { projection } from './projection.js'
import { policyEditor, inspectDraft, adoptDraft } from './policy.js'
import {
  library,
  search,
  history as historyView,
  records,
  database,
  evidence,
  audit,
  exportMenu,
  handover,
  downloadPlan,
  revision,
  original,
  archives,
} from './views.js'

const pages = {
  desk: ['desk', '调度工作台'],
  data: ['factory', '计划与设备'],
  library: ['book', '调度知识'],
  history: ['history', '调度记录'],
}
const vm = {
  page: 'desk',
  ref: 'BASE',
  run: null,
  trail: [],
  view: 'gantt',
  zoom: 1,
  choice: null,
  changedOnly: false,
  trace: '',
  orderFocus: '',
  draft: '',
  mobile: 'plan',
  mode: 'offline',
  progress: [],
}
let generation = 0,
  controller = null,
  sending = false,
  debounce
const draftKey = () => `draft.${vm.ref}.${vm.run?.id || 'root'}`
const validDraft = (t) => !/(?:sk-|bearer |api.?key|密钥|token|[a-zA-Z0-9_./+-]{36,})/i.test(t)
const report = (error) => {
  if (error.name === 'AbortError') return
  const message = error.message === 'Failed to fetch' ? '无法连接到本机工作台，请检查服务。' : error.message
  const inline = $('#overlay[open] .dialog-error')
  if (inline) {
    inline.textContent = message
    inline.hidden = false
    inline.scrollIntoView({ block: 'nearest' })
  } else toast(message, true)
}
const actOn = (fn) => Promise.resolve().then(fn).catch(report)
const execution = new Execution(vm, { refresh, mobilePane, route, submit, report })
function top() {
  const p = active(vm)
  $('#top').innerHTML =
    `<div class="bar"><button data-act="page" data-id="desk" class="brand"><img alt="" width="36" height="36" src="./mark.svg"><b>时序</b><i></i><span>车间动态调度</span></button>
    <nav>${Object.entries(pages)
      .map(
        ([key, [ico, label]]) =>
          `<button data-act="page" data-id="${key}" aria-current="${key === vm.page ? 'page' : 'false'}">${icon(ico, 17)}${label}</button>`,
      )
      .join('')}</nav>
    <div class="account"><button data-act="settings" class="profile-pick" title="配置模型与 API" aria-label="配置模型与 API"><i class="signal ${vm.mode}"></i><span>${vm.mode === 'live' ? esc(p.model) : '离线试算'}</span>${icon('down', 14)}</button>${iconBtn('system', 'setting', '工作台与数据')}</div></div>`
}
function refresh() {
  top()
  if (vm.page === 'desk') {
    if (execution.visible) return execution.refreshWorkspace()
    $('#main').innerHTML =
      `<div class="mobile-tabs segment"><button data-act="mobile-plan">${icon('schedule', 16)}计划与方案</button><button data-act="mobile-chat">${icon('sparkle', 16)}调度智能体</button></div>
     <div class="workspace"><div id="board" class="board">${board(vm, execution.hasTrial())}</div><aside id="assistant" class="panel">${assistant(vm)}</aside></div>`
    mobilePane(vm.mobile)
    if (vm.run) bottom()
  } else {
    const view = vm.page === 'history' ? historyView(vm) : vm.page === 'data' ? database(vm) : library()
    $('#main').innerHTML = `<div class="page ${vm.page}">${view}</div>`
    if (vm.page === 'history') actOn(() => records())
    if (vm.page === 'library') actOn(() => search())
  }
}
function bottom() {
  const el = $('.messages')
  if (!el) return
  const last = $('.turn.current', el)
  if (last && vm.run?.status !== 'running') {
    const start = last.getBoundingClientRect().top - el.getBoundingClientRect().top + el.scrollTop - 14
    const max = el.scrollHeight - el.clientHeight
    const message =
      $('.message-label', last).getBoundingClientRect().top -
      el.getBoundingClientRect().top +
      el.scrollTop -
      12
    el.scrollTop = Math.max(0, max - start > 42 ? Math.min(max, message) : start)
  } else el.scrollTop = el.scrollHeight
}
function mobilePane(name) {
  vm.mobile = name
  if (matchMedia('(max-width:940px)').matches) tab.setItem('dispatch-pane', name)
  const root = $('.workspace')
  if (!root) return
  root.dataset.pane = name
  $$('.mobile-tabs button').forEach((b) => b.setAttribute('aria-pressed', b.dataset.act === 'mobile-' + name))
  syncPanTools()
  const chart = $('#board .chart')
  if (
    chart &&
    vm.candidate &&
    name === 'plan' &&
    matchMedia('(max-width:940px)').matches &&
    !chart.dataset.located
  ) {
    if (vm.trace) revealTrace(chart)
    else locate(chart, true, false)
    chart.dataset.located = 'yes'
  }
}
function renderBoard() {
  saveView(vm)
  const el = $('#board')
  if (!el) return
  const x = $('.g-scroll', el)?.scrollLeft || 0
  const orderX = $('.route-overflow', el)?.scrollLeft || 0
  el.innerHTML = board(vm, execution.hasTrial())
  if ($('.g-scroll', el)) $('.g-scroll', el).scrollLeft = x
  if ($('.route-overflow', el)) $('.route-overflow', el).scrollLeft = orderX
  syncPanTools()
}
function update(ref, base, run, trail, source) {
  const result = source?.result?.kind === 'schedule' ? source.result : null
  const answer = run?.result?.answer
  const requested = answer?.based_on === source?.id && answer?.strategy
  const choice = requested && result?.candidates[requested]?.valid ? requested : result?.recommended || null
  Object.assign(vm, {
    ref,
    base,
    s: base.snapshot,
    state: result?.state || base.state,
    events: result?.intent.events || base.snapshot.events,
    impact: result?.impact || base.impact,
    windows: result?.windows || base.windows,
    run,
    trail,
    sourceRun: source,
    result,
    choice,
    candidate: result?.candidates[choice] || null,
    progress: run?.events || [],
  })
  vm.draft = tab.getItem(draftKey()) || ''
  if (!run && vm.s.instruction && !vm.draft) vm.draft = vm.s.description + vm.s.instruction
}
function hash(page, ref, id) {
  return '#' + page + '/' + ref + (id ? '/' + id : '')
}
async function route(page, ref, id, { push = true, mobile, reset = false } = {}) {
  if (reset) dismissToast()
  execution.detach()
  const seq = ++generation
  controller?.abort()
  controller = new AbortController()
  const signal = controller.signal
  const main = $('#main')
  main.inert = true
  main.setAttribute('aria-busy', 'true')
  try {
    if ($('#overlay').open) close()
    const run = id ? await api('runs/' + id, undefined, signal) : null
    if (run) ref = run.ref
    const [base, trail, source] = await Promise.all([
      vm.base?.snapshot.ref === ref ? vm.base : api('snapshots/' + ref, undefined, signal),
      run ? api('runs/' + id + '/trail', undefined, signal) : [],
      run?.result?.kind === 'schedule'
        ? run
        : run?.context?.last
          ? api('runs/' + run.context.last, undefined, signal)
          : null,
    ])
    if (seq !== generation) return
    const prior = vm.run?.id
    if (ref !== vm.ref || reset || prior !== id) {
      vm.zoom = 1
      vm.view = 'gantt'
      vm.changedOnly = false
      vm.trace = ''
      vm.orderFocus = ''
    }
    vm.page = page
    update(ref, base, run, trail, source)
    restoreView(vm, reset && page === 'desk' && vm.run == null && !id)
    if (mobile) vm.mobile = mobile
    if (!mobile && run?.status === 'running') vm.mobile = 'chat'
    const uri = hash(page, ref, run?.id)
    if (push && uri !== location.hash) history.pushState(null, '', uri)
    else history.replaceState(null, '', uri)
    refresh()
    main.dataset.run = run?.id || ''
    if (prior !== id || reset) window.scrollTo({ top: 0 })
    if (run?.status === 'running') actOn(() => monitor(run, seq, signal))
    else if (page === 'desk') await execution.resume(reset)
  } finally {
    if (seq === generation) {
      main.inert = false
      main.removeAttribute('aria-busy')
    }
  }
}
async function monitor(run, seq, signal) {
  let after = run.count,
    done = false
  while (!done && !signal.aborted && seq === generation) {
    try {
      await follow(run.id, after, signal, (p) => {
        if (seq !== generation) return
        vm.progress = vm.progress.concat(p.events)
        after = p.count
        done = p.status !== 'running'
        if ($('#progress')) {
          const area = $('.messages')
          const pinned = area.scrollHeight - area.scrollTop - area.clientHeight < 35
          $('#progress').innerHTML = progress(vm)
          if (pinned) bottom()
        }
      })
    } catch (err) {
      if (signal.aborted) return
      if ($('#progress')) $('#progress').innerHTML = '<p class="notice amber">连接中断，正在尝试恢复进度…</p>'
      await new Promise((resolve) => setTimeout(resolve, 1600))
      if (signal.aborted) return
      try {
        vm.boot = await api('bootstrap')
      } catch (retry) {
        if (retry.message.includes('刷新')) {
          location.reload()
          return
        }
      }
    }
  }
  if (done && seq === generation) await route(vm.page, vm.ref, run.id, { push: false })
}
async function fromUrl() {
  const [name, ref, id] = location.hash.slice(1).split('/')
  const valid = vm.boot.catalog.some((s) => s.ref === ref)
  const key = /^[0-9a-f]{32}$/.test(id) ? id : null
  try {
    await route(Object.hasOwn(pages, name) ? name : 'desk', valid ? ref : 'BASE', key, { push: false })
  } catch (err) {
    if (err.name === 'AbortError') return
    if (!key) throw err
    report(err)
    await route('desk', valid ? ref : 'BASE', null, { push: false })
  }
}
async function submit(text, extra = {}) {
  if (sending) return
  if (!text.trim() && !extra.sample && !extra.replay) {
    $('#query')?.focus()
    toast('请描述异常或输入问题。')
    return
  }
  if (vm.run?.status === 'running' && vm.page === 'desk') return
  if (!validDraft(text)) throw Error('请勿在调度输入中填写 API Key 等凭证。')
  const before = draftKey(),
    seq = generation
  dismissToast()
  sending = true
  const input = {
    ref: vm.ref,
    text: text.trim(),
    mode: vm.mode,
    parent: vm.run?.id || null,
    profile: vm.mode === 'live' ? active(vm).id : null,
    revision: vm.mode === 'live' ? active(vm).revision : undefined,
    request_id: crypto.randomUUID(),
    ...extra,
  }
  const button = $('#composer .send')
  if (button) button.disabled = true
  try {
    const receipt = await beginSubmission(input, before)
    let reply
    try {
      reply = await api('runs', input, AbortSignal.timeout(20000))
    } catch (error) {
      if (error.status) {
        clearSubmission()
        throw error
      }
      // Confirm receipt before sending again. A destroyed page cannot reissue the job.
      if (seq !== generation) return
      try {
        const accepted = await api('requests/' + receipt.id, undefined, AbortSignal.timeout(6000))
        if (seq !== generation) return
        reply = accepted.id ? accepted : await api('runs', input, AbortSignal.timeout(20000))
      } catch (retry) {
        if (retry.status) {
          clearSubmission()
          throw retry
        }
        throw Error('尚未收到提交回执，请刷新工作台找回结果。草稿已保留。')
      }
    }
    await acknowledged(receipt)
    if (seq !== generation) {
      clearSubmission()
      toast('已提交，可在调度记录中查看。')
      return
    }
    if (reply.duplicate) toast('已定位相同请求的记录。')
    await route('desk', vm.ref, reply.id, { mobile: 'chat' })
    clearSubmission()
  } finally {
    sending = false
    if (button?.isConnected) button.disabled = false
  }
}
function current() {
  return vm.page === 'data'
    ? {
        ...vm,
        result: null,
        candidate: null,
        events: vm.base.snapshot.events,
        state: vm.base.state,
        windows: vm.base.windows,
        impact: vm.base.impact,
      }
    : vm
}
async function action(btn) {
  const { act, id } = btn.dataset
  switch (act) {
    case 'walkthrough':
      return execution.walkthrough()
    case 'archive-lab':
      return execution.archives()
    case 'execution-resume':
    case 'execution':
    case 'execution-edit':
    case 'execution-start':
    case 'execution-project':
    case 'execution-recovery':
      return execution.open(btn.dataset)
    case 'page':
      return route(id, vm.ref, vm.run?.id, { reset: vm.page !== id })
    case 'close':
      return close()
    case 'system':
      return systemInfo(vm)
    case 'settings':
      vm.boot.connections = await api('connections')
      return connections(vm)
    case 'profile':
      return connections(vm, id)
    case 'add-profile':
      return connections(vm, '')
    case 'select-profile':
    case 'delete-profile':
    case 'probe':
      return changeConnection(vm, act, refresh)
    case 'backup': {
      const node = $('#backup-result')
      const r = await api('backup', {})
      node.textContent = `已备份 ${r.runs} 轮 · ${r.branches} 个沙盘分支 · ${r.name}${r.branch_errors ? '。另有 '+r.branch_errors+' 个分支未通过复算，未纳入备份。':''}`
      return
    }
    case 'mode':
      return modeMenu(vm)
    case 'adopt':
      return adoptDraft(vm)
    case 'policy':
      return policyEditor(vm)
    case 'inspect':
      return inspectDraft(vm, (text) => actOn(() => submit(text)))
    case 'incidents':
      return incidentEditor(vm)
    case 'recovery':
      return recovery(vm)
    case 'set-mode':
      close()
      vm.mode = id
      tab.setItem('dispatch-mode', id)
      refresh()
      return
    case 'scenes':
      return scenePicker(vm)
    case 'scene':
      return route('desk', id, null, { reset: true, mobile: vm.mobile })
    case 'fresh':
      return route('desk', vm.ref, null, { reset: true, mobile: 'chat' })
    case 'quick': {
      const prompt = prompts(vm)[0]
      const draft = $('#query').value.trim()
      // An edited incident must never be silently ignored by the scenario button.
      if (draft && draft !== prompt.trim()) return inspectDraft(vm, (text) => actOn(() => submit(text)))
      return submit(prompt)
    }
    case 'prompt': {
      const field = $('#query')
      field.value = prompts(vm)[Number(id)]
      field.dispatchEvent(new Event('input', { bubbles: true }))
      field.focus()
      return
    }
    case 'cancel':
      btn.disabled = true
      try {
        const cancel = await api('runs/' + vm.run.id + '/cancel', {})
        if (!btn.isConnected) return
        btn.textContent = cancel.requested ? '正在取消…' : '正在获取结果…'
        toast(cancel.requested ? '已请求取消分析' : '此轮已结束')
      } catch (error) {
        btn.disabled = false
        throw error
      }
      return
    case 'retry':
      return submit(vm.run.text, { parent: vm.run.parent, force: true })
    case 'assess-delivery':
      return submit('请按当前日历核对交期，比较任务右移与设备替代，给出可执行的局部调整。')
    case 'retry-offline':
      vm.mode = 'offline'
      tab.setItem('dispatch-mode', vm.mode)
      refresh()
      return submit(vm.run.text, { parent: vm.run.parent, force: true })
    case 'replay':
      return submit('', { mode: 'replay', replay: vm.run.id, force: true })
    case 'archive-group':
      vm.archive = id
      $('#archives').innerHTML = archives(vm)
      return
    case 'sample':
      return submit('', {
        mode: 'replay',
        sample: id,
        channel: btn.dataset.channel || vm.archive,
        force: true,
      })
    case 'mobile-chat':
    case 'mobile-plan':
      mobilePane(act.split('-')[1])
      window.scrollTo({ top: 0 })
      if (execution.visible) execution.mobile(vm.mobile)
      else if (vm.mobile === 'chat') bottom()
      return
    case 'earlier-turns': {
      const messages = btn.closest('.messages')
      btn.disabled = true
      try {
        const turns = await api('runs/' + id + '/trail')
        if (!messages.isConnected) return
        const anchor = $('.turn', messages).getBoundingClientRect().top
        vm.trail = [...turns, ...vm.trail]
        const scroll = messages.scrollTop
        const total = turns.length
        $('#assistant').innerHTML = assistant(vm)
        const fresh = $('.messages')
        fresh.scrollTop = $$('.turn', fresh)[total].getBoundingClientRect().top - anchor
        if (fresh.scrollTop < 0) fresh.scrollTop = scroll
      } finally {
        btn.disabled = false
      }
      return
    }
    case 'history-item':
      return route('desk', vm.ref, id, { mobile: 'chat' })
    case 'next':
    case 'previous':
      return records(Number(id))
    case 'differences':
      return differences(vm)
    case 'track-order': {
      if ($('#overlay').open) close()
      if (btn.dataset.strategy && vm.result.candidates[btn.dataset.strategy]?.valid) {
        vm.choice = btn.dataset.strategy
        vm.candidate = vm.result.candidates[vm.choice]
      }
      mobilePane('plan')
      vm.view = 'orders'
      vm.orderFocus = id
      renderBoard()
      const row = $('.route-row.chosen')
      $('button', row).focus({ preventScroll: true })
      if (row.getBoundingClientRect().top < 48 || row.getBoundingClientRect().bottom > innerHeight) {
        $('.route-overflow').scrollIntoView({ block: 'center', inline: 'nearest' })
      }
      return
    }
    case 'project':
      if (btn.dataset.strategy && vm.result.candidates[btn.dataset.strategy]?.valid) {
        vm.choice = btn.dataset.strategy
        vm.candidate = vm.result.candidates[vm.choice]
        renderBoard()
      }
      return projection(vm, id, btn.dataset.minutes)
    case 'ask-projection': {
      const field = $('#query')
      if (field.value.trim() && field.value.trim() !== btn.dataset.prompt) {
        btn.closest('.sim-foot').before(
          Object.assign(document.createElement('p'), {
            className: 'notice',
            textContent: '已保留原草稿。可以复制追问　' + btn.dataset.prompt,
          }),
        )
        btn.disabled = true
        return
      }
      close()
      mobilePane('chat')
      field.value = btn.dataset.prompt
      field.dispatchEvent(new Event('input', { bubbles: true }))
      field.focus()
      return
    }
    case 'clear-trace':
    case 'locate-task': {
      const large = !!$('#overlay[open] .chart.large')
      if (!large && $('#overlay').open) close()
      if (vm.page !== 'desk') await route('desk', vm.ref, vm.run?.id, { mobile: 'plan' })
      mobilePane('plan')
      vm.trace = act === 'clear-trace' ? '' : id
      vm.view = 'gantt'
      renderBoard()
      if (large) $('#overlay .chart').outerHTML = gantt(vm, true)
      syncPanTools()
      const chart = $(large ? '#overlay .chart' : '#board .chart')
      if (vm.trace) {
        revealTrace(chart, true)
        $('.trace-chain button[aria-pressed=true]', chart).focus({ preventScroll: true })
      } else {
        $('[data-track]', chart).focus({ preventScroll: true })
      }
      return
    }
    case 'review-choice':
    case 'choice': {
      if (act === 'review-choice') {
        close()
        vm.view = 'gantt'
      }
      const before = captureTasks()
      vm.choice = id
      vm.candidate = vm.result.candidates[id]
      renderBoard()
      const chart = $('#board .chart')
      if (chart && vm.trace) revealTrace(chart)
      else if (chart) locate(chart, true, false)
      transitionTasks(before)
      $('.option.picked').focus({ preventScroll: true })
      return
    }
    case 'view':
      vm.view = id
      renderBoard()
      $('[data-act=view][aria-pressed=true]').focus({ preventScroll: true })
      return
    case 'task':
    case 'order':
    case 'calendar':
    case 'machine':
      return detail(current(), act, id)
    case 'zoom-fit':
    case 'zoom-in':
    case 'zoom-out':
      zoomAction(vm, act)
      saveView(vm)
      return
    case 'locate-changes':
    case 'locate-now': {
      const chart = btn.closest('.chart')
      locate(chart, act === 'locate-changes')
      if (chart.getBoundingClientRect().top < 60) chart.scrollIntoView({ block: 'start' })
      return
    }
    case 'expand':
      modal(
        vm.candidate ? '计划对照 · ' + strategies[vm.choice] : '原计划甘特图',
        zoomTools(vm, true) + gantt(vm, true),
        'full-chart',
      )
      syncPanTools()
      if (vm.trace) revealTrace($('#overlay .chart'))
      return
    case 'evidence':
      return evidence(vm.run)
    case 'audit':
      return audit(vm.run, vm.boot)
    case 'revision':
      return revision(vm)
    case 'original':
      return original(vm)
    case 'export':
      return exportMenu(vm)
    case 'brief':
      return handover(vm)
    case 'download-json':
    case 'download-csv':
    case 'download-svg':
      return downloadPlan(vm, act.split('-')[1])
    case 'verify': {
      const r = await api('runs/' + vm.sourceRun.id + '/verify', {})
      modal(
        '按当前原件复核',
        `<h3 class="success">${icon('verify')} 全部可用候选通过复核</h3><p>推荐策略仍为${strategies[r.recommended]}。本次复核未修改历史记录。</p>${Object.entries(
          r.reports,
        )
          .map(
            ([k, c]) =>
              `<h3>${strategies[k]}</h3><div class="checks">${c.checks.map((t) => `<p>${icon('check', 16)}${vm.boot.checks[t][0]}<small>${vm.boot.checks[t][1]}</small></p>`).join('')}</div>`,
          )
          .join('')}`,
        'side',
      )
      return
    }
  }
}
$('.skip').addEventListener('click', (e) => {
  e.preventDefault()
  $('#main').focus()
})
document.addEventListener('click', (e) => {
  const btn = e.target.closest('[data-act]')
  if (btn && !btn.disabled) actOn(() => action(btn))
  const d = $('#overlay')
  if (e.target === d && d.open) {
    const r = d.getBoundingClientRect()
    if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) close()
  }
})
$('#overlay').addEventListener('close', () => {
  if (!$('#overlay').open) $('#overlay').replaceChildren()
})
document.addEventListener('input', (e) => {
  if (e.target.id === 'query') {
    const text = e.target.value
    vm.draft = validDraft(text) ? text : ''
    if (vm.draft) tab.setItem(draftKey(), vm.draft)
    else tab.removeItem(draftKey())
  } else if (['history-query', 'kb-search'].includes(e.target.id)) {
    const area = e.target.id === 'history-query' ? $('#records') : $('#documents')
    if (area) area.inert = true
    clearTimeout(debounce)
    debounce = setTimeout(() => actOn(e.target.id === 'history-query' ? () => records() : search), 150)
  }
})
document.addEventListener('change', (e) => {
  if (e.target.matches('[data-track]')) {
    const id = e.target.value
    actOn(() => action({ dataset: { act: id ? 'locate-task' : 'clear-trace', id } }))
  }
  if (e.target.id === 'changed') {
    vm.changedOnly = e.target.checked
    renderBoard()
  }
  if (e.target.id === 'kb-kind') actOn(search)
  if (['history-status', 'history-mode', 'history-ref', 'history-session'].includes(e.target.id))
    actOn(() => records())
})
document.addEventListener('keydown', (e) => {
  if (e.target.id === 'query' && e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
    e.preventDefault()
    $('#composer').requestSubmit()
  }
})
document.addEventListener('submit', (e) => {
  e.preventDefault()
  if (e.target.id === 'composer') actOn(() => submit($('#query').value))
  if (e.target.id === 'profile-form') actOn(() => changeConnection(vm, 'save', refresh))
})
window.addEventListener('popstate', () => actOn(fromUrl))
bindTips(current)
async function boot() {
  vm.boot = await api('bootstrap')
  if (matchMedia('(max-width:940px)').matches && tab.getItem('dispatch-pane') === 'chat') vm.mobile = 'chat'
  const mode = tab.getItem('dispatch-mode')
  vm.mode = available(vm) && (mode === 'live' || (!mode && active(vm).id !== 'go')) ? 'live' : 'offline'
  const interrupted = await recoverSubmission()
  if (interrupted) {
    try {
      await route('desk', 'BASE', interrupted, { push: false, mobile: 'chat' })
      clearSubmission()
      return
    } catch (error) {
      report(error)
      clearSubmission()
    }
  }
  await fromUrl()
}
boot().catch((error) => {
  $('#main').innerHTML = `<div class="loading">${esc(error.message)} <a href="./">刷新工作台</a></div>`
})
