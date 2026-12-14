import { $, $$, api, close, clock, download, esc, icon, modal, options, strategies, toast } from './ui.js'
import { confirmedText } from './policy.js'
import { beforeSwitch, afterSwitch } from './motion.js'
import { jump, recordedAnswer } from './guide.js'
import { inspectStation } from './station.js'
import { active, available } from './connections.js'
import { tab } from './session.js'
import {
  bindDrag,
  fitViewport,
  charts,
  forecast,
  showRequest,
  locateLane,
  redrawLinks,
  summaryFooter,
  syncLanes,
} from './lanes.js'
import { archiveRows, conditions, previewResult, review, sidebar, suggestions } from './cockpit.js'
import {
  updateCells,
  frameAt,
  head,
  locked,
  names,
  readTime,
  stage,
  summary,
  timings,
  exbutton,
} from './instruments.js'

const narrow = () => matchMedia('(max-width:940px)').matches
const key = 'execution.v5'
const pendingKey = 'execution.request'
const tryRead = (k) => {
  try {
    return JSON.parse(tab.getItem(k))
  } catch {
    return null
  }
}
const idAttr = (id) => 'data-id="' + esc(id) + '"'
const clamp = (n, min, max) => Math.min(max, Math.max(min, n))
const origin = (vm) => ({ ref: vm.ref, run: vm.result ? vm.sourceRun.id : null })
const identity = (vm) => vm.ref + '-' + (vm.run?.id || 'start')
const savedTrack = (t) => t && { recipe: t.recipe, receipt: t.receipt }
const newState = (x) => ({
  guideIndex: x.guideIndex,
  trial: savedTrack(x.tracks.trial),
  pinned: savedTrack(x.tracks.pinned),
  pinnedName: x.pinnedName,
  current: x.current,
  reference: x.reference,
  task: x.focus,
  at: x.at,
  view: x.view,
  panel: x.panel,
  speed: x.speed,
  pauseEvent: x.pauseEvent,
  zoom: x.zoom,
  recipe: x.track.recipe,
  receipt: x.track.receipt,
  referenceRecipe: x.other.recipe,
  referenceReceipt: x.other.receipt,
  name: x.name,
})
function expected(track, receipt) {
  if (receipt && track.receipt !== receipt) throw Error('复算结果与原分支不符，已停止载入。')
  return track
}
export class Execution {
  constructor(vm, hooks) {
    this.vm = vm
    this.fx = hooks
    this.epoch = 0
    this.visible = false
    this.tick = () => this.advance()
    this.act = (fn) =>
      Promise.resolve()
        .then(fn)
        .catch((e) => {
          if (e.name !== 'AbortError') hooks.report(e)
        })
    document.addEventListener('click', (e) => {
      const node = e.target.closest('[data-ex]')
      if (!node || node.disabled) return
      if (this.suppressClick > performance.now() && node.dataset.ex === 'select') return
      this.act(() => this.action(node, e))
    })
    document.addEventListener('visibilitychange', () => {
      if (document.hidden) this.pause()
    })
    document.addEventListener('keydown', (e) => {
      if (!this.visible || $('#overlay').open || e.isComposing) return
      if (e.target.id === 'ex-question' && e.key === 'Enter' && !e.shiftKey) {
        e.preventDefault()
        $('#ex-question-form').requestSubmit()
        return
      }
      if (e.key === 'Escape' && this.wide && !$('.xl-chart.dragging')) {
        this.pause()
        this.wide = false
        this.mount()
        return
      }
      if (e.target.closest('input,textarea,select,button,summary,[contenteditable]')) return
      if (e.code === 'Space' && !e.repeat) {
        e.preventDefault()
        this.toggle()
      }
      if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') {
        e.preventDefault()
        this.step(e.key === 'ArrowRight' ? 1 : -1)
      }
    })
    document.addEventListener('input', (e) => {
      const el = e.target
      if (!this.visible) return
      if (el.id === 'ex-scrub') {
        const requested = Number(el.value)
        this.pause()
        this.seek(requested)
        locateLane(this)
      } else if (el.id === 'ex-question') this.question = el.value
      else if (['ex-start', 'ex-start-day', 'ex-machine'].includes(el.id))
        this.act(() => this.checkInput(125))
    })
    document.addEventListener('change', (e) => this.act(() => this.change(e.target)))
    document.addEventListener('submit', (e) => {
      if (e.target.id === 'ex-question-form') {
        e.preventDefault()
        this.act(() => this.ask(this.question))
      }
      if (e.target.id === 'ex-name-form') {
        e.preventDefault()
        this.act(() => this.save())
      }
    })
    this.resize = new ResizeObserver(() => {
      if (this.visible) {
        fitViewport(this)
        redrawLinks(this)
        syncLanes(this)
      }
    })
    this.editorResize = new ResizeObserver(() => this.revealPreview())
    window.addEventListener('pagehide', () => {
      this.stopQuestion()
      this.pause()
      this.remember()
    })
  }
  get frame() {
    return frameAt(this.track, this.at)
  }
  get s() {
    return this.vm.s
  }
  get track() {
    return this.tracks[this.current]
  }
  get end() {
    return Math.max(this.track.end, this.other.end)
  }
  get timeline() {
    if (this.view !== 'parallel') return this.track.frames
    const at = new Map(this.other.frames.map((f) => [f.at, f]))
    for (const f of this.track.frames) {
      const same = at.get(f.at)
      at.set(f.at, same ? { ...f, changes: [...f.changes, ...same.changes] } : f)
    }
    return [...at.values()].sort((a, b) => a.at - b.at)
  }
  get other() {
    return this.tracks[this.reference]
  }
  get choices() {
    const keys = ['nominal', 'disrupted', 'right_shift', 'substitute', 'example', 'trial', 'pinned']
    return keys.filter((id) => this.tracks[id]).map((id) => [id, this.label(id)])
  }
  label(id = this.current) {
    if (id === 'trial') return this.name || '沙盘草案'
    if (id === 'pinned') return this.pinnedName || '上个分支'
    return names[id]
  }
  hasTrial() {
    const stored = tryRead(key + '.' + identity(this.vm))
    return !!stored?.trial?.receipt
  }
  refreshWorkspace() {
    const profile = active(this.vm)
    const mode = this.vm.mode === 'live' && available(this.vm) ? 'live' : 'offline'
    const target = [profile?.id, profile?.revision, mode].join('/')
    if (this.connection !== target) {
      this.connection = target
      this.model = this.guide ? 'offline' : mode
    }
    this.mount()
  }
  get stateKey() {
    return key + '.' + identity(this.vm) + (this.guide ? '.guide' : '')
  }
  remember() {
    if (!this.visible) return
    tab.setItem(this.stateKey, JSON.stringify({ key: this.context.key, ...newState(this) }))
  }
  detach() {
    if (this.visible) this.remember()
    this.visible = false
    this.epoch++
    this.pause()
    this.cancelPreview()
    this.resize.disconnect()
    this.editorResize.disconnect()
    this.archive = null
    this.controller?.abort()
    this.stopQuestion()
  }
  exit() {
    if (!this.visible) return
    const selected = this.track.recipe.seed
    if (this.vm.result?.candidates[selected]?.valid && this.track.origin === 'record' && !this.track.manual) {
      this.vm.choice = selected
      this.vm.candidate = this.vm.result.candidates[selected]
    }
    this.detach()
    tab.removeItem(key)
    this.vm.mobile = 'plan'
    this.fx.refresh()
    window.scrollTo({ top: 0 })
  }
  async resume(reset) {
    const pending = tryRead(pendingKey)
    if (pending) {
      const run = this.vm.run,
        seq = this.epoch
      if (
        reset ||
        !/^[a-f0-9-]{36}$/.test(pending.request) ||
        !Number.isFinite(pending.created) ||
        Date.now() - pending.created > 600000
      )
        tab.removeItem(pendingKey)
      else if (run && pending.ref === this.vm.ref && run.parent === pending.parent) {
        const receipt = await api('requests/' + pending.request)
        if (seq !== this.epoch) return
        tab.removeItem(pendingKey)
        if (receipt.id === run.id && run.status === 'done' && this.vm.result) {
          return this.open({ id: pending.task, at: pending.at, afterDispatch: true })
        }
      }
    }
    const remembered = tab.getItem(key)
    if (!reset && remembered === identity(this.vm) + '.guide')
      return this.open({ restore: true, guide: true })
    if (!reset && remembered === identity(this.vm)) await this.open({ restore: true })
  }
  async walkthrough() {
    if (this.vm.ref !== 'S2' || this.vm.run || this.vm.page !== 'desk')
      await this.fx.route('desk', 'S2', null, { reset: true, mobile: 'plan' })
    if (this.vm.ref === 'S2' && !this.vm.run && this.vm.page === 'desk') return this.open({ guide: true })
  }
  async open(spec = {}) {
    if ($('#overlay').open) close()
    this.detach()
    const seq = this.epoch
    const vm = this.vm
    this.controller = new AbortController()
    const payload = await api('lab/open', origin(vm), this.controller.signal)
    const guide = spec.guide ? await api('lab/guide', undefined, this.controller.signal) : null
    if (guide && guide.key !== payload.context.key) throw Error('实测回放与当前快照不一致。')
    if (seq !== this.epoch) return
    const trackId = vm.choice && payload.tracks[vm.choice] ? vm.choice : 'disrupted'
    const source = payload.tracks[trackId]
    const focus =
      spec.id ||
      vm.trace ||
      Object.keys(vm.impact.direct)[0] ||
      Object.keys(vm.s.tasks).find((i) => !vm.s.tasks[i].protected)
    Object.assign(this, {
      ...payload,
      guide,
      guideIndex: 0,
      current: trackId,
      reference: trackId === 'disrupted' ? 'nominal' : 'disrupted',
      name: '',
      pinnedName: '',
      connection: null,
      view: 'machines',
      focus: vm.s.tasks[focus] ? focus : Object.keys(vm.s.tasks)[0],
      speed: 10,
      at: clamp(
        Number(spec.at) || vm.s.as_of,
        source.start,
        Math.max(source.end, payload.tracks.disrupted.end),
      ),
      playing: false,
      pauseEvent: true,
      zoom: 1,
      panel: 'task',
      wide: false,
      question: '',
      messages: [],
      model: vm.mode === 'live' && available(vm) ? 'live' : 'offline',
      undo: [],
      redo: [],
      asking: false,
      draft: null,
      preview: null,
      revealEvent: false,
      reviewPacket: null,
      editing: spec.act === 'execution-edit',
    })
    if (guide) {
      Object.assign(this.tracks, guide.tracks)
      jump(this, 0)
    }
    const stored = tryRead(this.stateKey)
    if (stored && stored.key === this.context.key) {
      try {
        if (spec.restore || spec.act === 'execution-resume') {
          await this.restore(stored)
          if (guide && guide.steps[stored.guideIndex]) recordedAnswer(this, stored.guideIndex)
          if (spec.act === 'execution-resume') {
            if (!this.tracks.trial) throw Error('找不到此前的草案。')
            if (this.reference === 'trial') this.reference = this.current
            this.current = 'trial'
            this.at = clamp(Math.max(this.at, this.track.floor), this.track.start, this.end)
            this.panel = 'task'
          }
        } else {
          const branches = await this.scratch(stored)
          this.tracks = { ...this.tracks, ...branches }
          this.namesFrom(stored)
        }
      } catch (error) {
        if (error.name === 'AbortError') throw error
        toast('原分支无法复算。已回到调度版本。', true)
        this.tracks = payload.tracks
        this.current = trackId
        this.reference = trackId === 'disrupted' ? 'nominal' : 'disrupted'
      }
    }
    if (seq !== this.epoch) return
    if (spec.row) {
      const branch = expected(await this.evaluate(spec.row.recipe), spec.row.receipt)
      if (seq !== this.epoch) return
      if (this.tracks.trial && this.tracks.trial.receipt !== branch.receipt) {
        this.tracks.pinned = this.tracks.trial
        this.pinnedName = this.name
      }
      this.current = 'trial'
      this.tracks.trial = branch
      this.name = spec.row.name
      this.reference = trackId
      this.at = branch.floor
      this.focus = branch.log.at(-1)?.move.task || this.focus
    } else if (spec.act === 'execution-project' && Number(spec.minutes) > 0) {
      const slot = source.plan[this.focus]
      const move = {
        task: this.focus,
        machine: slot.machine,
        at: vm.s.as_of,
        start: slot.start + Number(spec.minutes),
        method: 'flow',
      }
      const branch = await this.evaluate({ ...source.recipe, moves: [move] })
      if (branch.plan_sha256 !== spec.expected) throw Error('两项推演的复核凭据不一致，未创建分支。')
      this.install(branch)
    } else if (spec.act === 'execution-recovery') {
      const scenario = {
        recoveries: { [spec.event]: Number(spec.end) },
        allow: spec.allow === 'true',
        blocked: JSON.parse(spec.blocked),
      }
      const res = await this.request('replan', { scenario })
      const expectedMetrics = JSON.parse(spec.expected)
      const actual = res.decision.metrics
      const equivalent =
        Object.keys(expectedMetrics).length === Object.keys(actual).length &&
        Object.entries(expectedMetrics).every(([k, values]) => {
          const metrics = actual[k]
          return (
            metrics &&
            Object.keys(values).length === Object.keys(metrics).length &&
            Object.entries(values).every(([id, v]) => metrics[id] === v)
          )
        })
      if (res.decision.strategy !== spec.strategy || !equivalent)
        throw Error('恢复推演与新方案的策略或指标不符，已停止载入。')
      this.install(res.tracks[res.decision.strategy])
    }
    if (seq !== this.epoch) return
    if (spec.act === 'execution-start') this.at = this.track.start
    this.visible = true
    this.vm.mobile = this.editing && narrow() ? 'chat' : 'plan'
    tab.setItem(key, identity(this.vm) + (this.guide ? '.guide' : ''))
    this.fx.refresh()
    this.remember()
    if (this.editing) {
      const time = $('#ex-start')
      if (time) {
        time.focus({ preventScroll: true })
        time.select()
      }
      $('.xp-form')?.classList.add('xp-edit-ready')
    }
    window.scrollTo({ top: 0 })
    if (spec.act === 'execution-start') this.toggle()
    if (spec.afterDispatch) this.announce('已切换到本轮推荐，可在同一时刻对照受阻轨迹。')
  }
  async scratch(item) {
    // Store only replay commands. Server verification is required even in the same tab.
    const branches = {}
    for (const id of ['trial', 'pinned']) {
      const entry = item[id]
      if (!entry) continue
      if (!entry.receipt) throw Error('草案缺少复核凭据。')
      branches[id] = expected(await this.evaluate(entry.recipe), entry.receipt)
      if (!branches[id].manual && branches[id].origin !== 'scenario') throw Error('草案来源无效。')
    }
    return branches
  }
  namesFrom(item) {
    for (const k of ['name', 'pinnedName']) this[k] = typeof item[k] === 'string' ? item[k].slice(0, 36) : ''
  }
  async restore(item) {
    const tracks = { ...this.tracks, ...(await this.scratch(item)) }
    for (const [id, recipe, receipt] of [
      [item.current, item.recipe, item.receipt],
      [item.reference, item.referenceRecipe, item.referenceReceipt],
    ]) {
      if (!Object.hasOwn(names, id) && id !== 'trial' && id !== 'pinned') throw Error('找不到分支。')
      if (!tracks[id]) tracks[id] = expected(await this.evaluate(recipe), receipt)
      expected(tracks[id], receipt)
    }
    if (
      item.reference === item.current ||
      !Object.hasOwn(this.s.tasks, item.task) ||
      !Number.isInteger(item.at)
    )
      throw Error('存储的推演位置无效。')
    this.namesFrom(item)
    Object.assign(this, {
      tracks,
      current: item.current,
      reference: item.reference,
      focus: item.task,
      at: clamp(
        item.at,
        tracks[item.current].start,
        Math.max(tracks[item.current].end, tracks[item.reference].end),
      ),
      panel: item.panel === 'chat' ? 'chat' : 'task',
      view: ['orders', 'parallel', 'delta', 'events'].includes(item.view) ? item.view : 'machines',
      speed: [1, 5, 10, 30, 60, 240, 1440].includes(item.speed) ? item.speed : 10,
      zoom: clamp(Number(item.zoom) || 1, 1, 5),
      pauseEvent: item.pauseEvent !== false,
    })
  }
  request(action, params, signal = this.controller.signal) {
    const { key, ref, run } = this.context
    return api('lab/' + action, { key, ref, run, ...params }, signal)
  }
  evaluate(recipe) {
    return this.request('evaluate', { recipe })
  }
  scope() {
    return { recipe: this.track.recipe, receipt: this.track.receipt }
  }

  announce(message) {
    if ($('.ex-a11y')) $('.ex-a11y').textContent = message
  }
  mount() {
    const compact = narrow()
    $('#main').innerHTML = `<div class="mobile-tabs segment ex-mobile">
      <button data-act="mobile-plan">${icon('play', 15)}执行推演</button>
      <button data-act="mobile-chat">${icon('edit', 15)}调整与追问</button></div>
      <div class="workspace execution ${this.wide && !compact ? 'ex-wide' : ''}">
        <div class="board" id="board"></div>
        <aside class="panel" id="assistant" aria-label="推演助手"></aside>
      </div><div class="ex-a11y" role="status"></div>`
    this.fx.mobilePane(this.vm.mobile)
    this.render(false)
  }
  render(preserve = true) {
    if (!this.visible) return
    const animateFrom = preserve && this.rendered !== this.track.receipt ? beforeSwitch() : null
    this.rendered = this.track.receipt
    const sx = preserve ? $('.xl-scroll')?.scrollLeft || 0 : 0
    const bx = preserve ? $('.ex-cells')?.scrollLeft || 0 : 0
    $('#board').innerHTML = head(this) + stage(this) + forecast(this) + charts(this) + summaryFooter(this)
    this.renderSidebar()
    this.initChart(sx)
    afterSwitch(this, animateFrom)
    if (!preserve && narrow()) locateLane(this, this.focus)
    const nav = $('.ex-track'),
      on = $('.ex-track button[aria-pressed=true]')
    if (on && nav.scrollWidth > nav.clientWidth) nav.scrollLeft = on.offsetLeft - nav.offsetLeft - 15
    $('.ex-cells').scrollLeft = bx
    timings(this)
    this.remember()
  }
  initChart(sx = 0) {
    const scroll = $('.xl-scroll')
    if (scroll) {
      scroll.scrollLeft = sx
      this.viewportWidth = scroll.clientWidth
      this.autoPan = scroll.scrollLeft
      this.chartAim = null
      scroll.addEventListener(
        'scroll',
        () => {
          if (!this.playing && Math.abs(scroll.scrollLeft - this.autoPan) > 1) this.chartAim = false
        },
        { passive: true },
      )
    }
    this.resize.disconnect()
    if ($('.xl-chart')) this.resize.observe($('.xl-chart'))
    if (scroll) this.resize.observe(scroll)
    bindDrag(this)
    syncLanes(this, true)
    showRequest(this)
    this.revealEvent = false
  }
  revealPreview() {
    if (!this.visible || !this.preview || this.panel !== 'task') return
    const body = $('.xp-scroll'),
      first = $('.xp-checked'),
      end = $('.xp-option:last-child .xp-resultline') || $('.xp-option:last-child')
    if (!body?.clientHeight || !first || !end || $('.xp-option details[open]')) return
    const a = body.getBoundingClientRect(),
      b = first.getBoundingClientRect(),
      c = end.getBoundingClientRect()
    const active = document.activeElement
    const top = active?.closest('.xp-fields') ? active.getBoundingClientRect().top : b.top
    if (top < a.top + 4) body.scrollTop += top - a.top - 4
    else if (c.bottom > a.bottom - 6) body.scrollTop += Math.min(top - a.top - 5, c.bottom - a.bottom + 10)
  }
  renderSidebar(keep = false, bottom = false) {
    if (!this.visible) return
    const old = $('.xp-scroll')?.scrollTop || 0
    const field = $('#ex-question')
    const active = field && field === document.activeElement
    const caret = active ? field.selectionStart : 0
    $('#assistant').innerHTML = sidebar(this)
    const area = $('.xp-scroll')
    this.editorResize.disconnect()
    this.editorResize.observe(area)
    area.scrollTop = bottom ? area.scrollHeight : keep ? old : 0
    if (active) {
      const next = $('#ex-question')
      next.focus({ preventScroll: true })
      next.setSelectionRange(caret, caret)
    }
  }
  mobile(name) {
    if (name === 'chat') {
      this.pause()
      this.renderSidebar(true)
    } else this.initChart($('.xl-scroll')?.scrollLeft || 0)
  }
  revealPanel() {
    if (this.wide) {
      this.wide = false
      $('.execution').classList.remove('ex-wide')
    }
    if (narrow()) {
      this.fx.mobilePane('chat')
      window.scrollTo({ top: 0 })
    }
  }
  pause() {
    this.playing = false
    cancelAnimationFrame(this.handle)
    if (this.visible && $('#ex-scrub')) {
      timings(this)
      this.remember()
    }
  }
  toggle() {
    if (this.playing) return this.pause()
    if (this.at >= this.end) this.seek(this.track.start)
    this.cancelPreview()
    if (this.panel === 'task') this.renderSidebar(true)
    this.stops = this.timeline.filter(
      (f) => f.at >= this.s.as_of && f.changes.some((c) => c.kind === 'event_start'),
    )
    this.started = performance.now()
    this.from = this.at
    this.playing = true
    timings(this)
    this.handle = requestAnimationFrame(this.tick)
  }
  advance() {
    if (!this.visible || !this.playing) return
    if ($('#overlay').open || document.hidden) return this.pause()
    const now = Math.min(
      this.end,
      this.from + Math.floor(((performance.now() - this.started) * this.speed) / 1000),
    )
    if (now > this.at) {
      const stop = this.pauseEvent && this.stops.find((f) => f.at > this.at && f.at <= now)
      this.seek(stop ? stop.at : now)
      if (stop || this.at === this.end) {
        this.pause()
        if (stop) {
          const here = this.frame.at === stop.at && this.frame.changes.some((c) => c.kind === 'event_start')
          toast(clock(stop.at) + (here ? ' · 出现异常' : ' · 对照方案出现异常') + '，播放已暂停。')
        }
        return
      }
    }
    this.handle = requestAnimationFrame(this.tick)
  }
  seek(value) {
    const before = this.frame,
      previous = this.at
    this.at = clamp(Math.round(value), this.track.start, this.end)
    if (!Number.isFinite(this.at)) {
      this.at = previous
      return
    }
    const changed = this.frame !== before
    if (this.preview || this.draft) this.cancelPreview()
    if (changed) {
      updateCells(this, before)
      $('.ex-summary').innerHTML = summary(this)
    }
    timings(this)
    syncLanes(this, changed)
    const side = $('[data-ex-clock-side]')
    if (side) side.textContent = clock(this.at)
    if (this.panel === 'task') {
      const lockedNow =
        (previous <= this.s.as_of && this.at > this.s.as_of) ||
        (previous > this.s.as_of && this.at <= this.s.as_of)
      if (changed || lockedNow || !this.playing) this.renderSidebar(true)
      else {
        const p = this.track.plan[this.focus]
        if (this.frame.tasks[this.focus].state === 'running') {
          const t = this.s.tasks[this.focus]
          $('.xp-guide p').textContent =
            `整批需 ${t.duration} 分钟，已加工 ${this.at - p.start} 分钟，预计 ${clock(p.end)} 完工。`
        }
        const text = $('.xp-form-head small')
        if (text && this.at > this.s.as_of) text.textContent = clock(this.at) + ' · 锁定已开工'
      }
    }
    if (!this.playing || changed) this.remember()
  }
  step(dir) {
    this.pause()
    const frames = this.timeline
    const next = dir > 0 ? frames.find((f) => f.at > this.at) : frames.findLast((f) => f.at < this.at)
    if (!next) {
      this.seek(dir > 0 ? this.end : this.track.start)
      locateLane(this)
      return
    }
    if (next) {
      this.revealEvent = true
      this.seek(next.at)
      locateLane(this)
    }
  }
  select(i, show = false) {
    this.pause()
    this.cancelPreview()
    if (this.s.tasks[i]) this.focus = i
    this.panel = 'task'
    if (show) this.revealPanel()
    this.render()
    locateLane(this, i)
    const station = $('.ex-station.chosen')
    const strip = $('.ex-cells')
    if (station && strip.scrollWidth > strip.clientWidth)
      strip.scrollLeft +=
        station.getBoundingClientRect().left -
        strip.getBoundingClientRect().left -
        (strip.clientWidth - station.offsetWidth) / 2
  }
  go(at, i) {
    this.pause()
    this.revealEvent = true
    this.seek(at)
    if (i && this.s.tasks[i]) this.select(i)
    else locateLane(this)
  }
  snapshot() {
    return {
      current: this.current,
      tracks: { ...this.tracks },
      name: this.name,
      pinnedName: this.pinnedName,
      reference: this.reference,
      at: this.at,
      focus: this.focus,
    }
  }
  install(track, name = '') {
    const previous = this.snapshot()
    this.undo.push(previous)
    if (this.undo.length > 40) this.undo.shift()
    this.redo = []
    if (this.current === 'trial') {
      this.tracks.pinned = this.track
      this.pinnedName = this.name
      this.reference = 'pinned'
    } else {
      this.reference = this.current
      if (this.current !== 'pinned' && this.tracks.trial && this.tracks.trial.receipt !== track.receipt) {
        this.tracks.pinned = this.tracks.trial
        this.pinnedName = this.name
      }
    }
    this.tracks.trial = track
    this.current = 'trial'
    this.name = name
    this.at = clamp(Math.max(this.at, track.floor), track.start, this.end)
    this.cancelPreview()
  }
  accept(track, name = '') {
    this.pause()
    this.install(track, name)
    this.panel = 'task'
    if (!['orders', 'machines'].includes(this.view)) this.view = 'machines'
    this.vm.mobile = 'plan'
    this.fx.mobilePane('plan')
    this.render()
    locateLane(this, this.focus)
    if (narrow()) window.scrollTo({ top: 0 })
    this.announce('已在沙盘试用，原调度记录不变。')
  }
  async rewind(undo) {
    const source = undo ? this.undo : this.redo
    if (!source.length && undo && this.track.log.length) {
      const t = this.track
      const moves = t.recipe.moves.slice(0, -1)
      const prior = await this.evaluate({ ...t.recipe, moves })
      if (this.track !== t || !this.visible) return
      this.redo.push(this.snapshot())
      if (!moves.length && prior.origin !== 'scenario') {
        const seed = t.recipe.seed
        if (this.reference === seed) this.reference = this.current
        this.current = seed
      } else {
        this.tracks[this.current] = prior
        this[this.current === 'pinned' ? 'pinnedName' : 'name'] = ''
      }
      this.focus = t.log.at(-1).move.task
      this.at = clamp(this.at, prior.start, this.end)
      this.cancelPreview()
      this.panel = 'task'
      this.render()
      return
    }
    if (!source.length) return
    const prev = source.pop()
    ;(undo ? this.redo : this.undo).push(this.snapshot())
    Object.assign(this, prev)
    this.cancelPreview()
    this.panel = 'task'
    this.render()
  }
  choose(id) {
    this.pause()
    if (id === this.current || !this.tracks[id]) return
    if (this.reference === id || this.at > Math.max(this.tracks[id].end, this.other.end))
      this.reference = this.current
    this.current = id
    this.at = clamp(this.at, this.track.start, this.end)
    this.cancelPreview()
    this.render()
  }
  cancelPreview() {
    clearTimeout(this.defer)
    this.previewController?.abort()
    this.preview = null
    this.draft = null
    $('.xl-request')?.remove()
    if ($('.xv-current')) $('.xv-current').textContent = '预计交付'
  }
  async checkInput(delay = 0) {
    this.pause()
    const target = $('#ex-validation')
    if (!target) return
    this.cancelPreview()
    const start = readTime('ex-start'),
      machine = $('#ex-machine').value
    const task = this.focus
    if (start === null) {
      target.innerHTML = '<p class="xp-invalid">请输入完整时刻，例如 11:10。</p>'
      return
    }
    const move = { task, machine, start, at: Math.max(this.at, this.s.as_of) }
    this.draft = move
    if (start === this.track.plan[task].start && machine === this.track.plan[task].machine) {
      target.innerHTML = '<p class="xp-instruct">设备和时刻未变。</p>'
      return
    }
    target.innerHTML = '<p class="xp-instruct">核对整批窗口、工序依赖和订单交期…</p>'
    this.previewController = new AbortController()
    const signal = this.previewController.signal
    const token = this.track.receipt
    const scope = this.scope()
    this.defer = setTimeout(async () => {
      try {
        const data = await this.request('preview', { ...scope, move }, signal)
        if (
          !this.visible ||
          this.draft !== move ||
          signal.aborted ||
          this.track.receipt !== token ||
          data.receipt !== token
        )
          return
        this.preview = data
        if ($('#ex-validation')) {
          $('#ex-validation').innerHTML = previewResult(this)
          this.revealPreview()
          showRequest(this)
        }
      } catch (error) {
        if (!signal.aborted && target.isConnected)
          target.innerHTML = `<p class="xp-invalid">${esc(error.message)}</p>`
      }
    }, delay)
  }
  async edit(move) {
    this.select(move.task, true)
    if (locked(this, move.task)) {
      toast(locked(this, move.task), true)
      return
    }
    this.draft = move
    this.renderSidebar()
    await this.checkInput()
    $('.xp-form').scrollIntoView({ block: 'nearest' })
  }
  async keep(method) {
    const row = this.preview?.choices[method]
    if (!row?.valid || !Object.keys(row.delta).length) return
    const stamp = this.preview
    const next = await this.evaluate({ ...this.track.recipe, moves: [...this.track.recipe.moves, row.move] })
    if (stamp !== this.preview || !this.visible) return
    if (next.plan_sha256 !== row.plan_sha256) throw Error('与上次预览的结果不同，请重新核对。')
    this.accept(next)
  }

  async change(el) {
    if (!this.visible) return
    if (el.id === 'ex-speed') {
      this.speed = Number(el.value)
      this.from = this.at
      this.started = performance.now()
    }
    if (el.id === 'ex-model') {
      this.model = el.value
      this.renderSidebar(true)
    }
    if (el.id === 'ex-focus') this.select(el.value, true)
    if (el.id === 'ex-compare') {
      this.pause()
      this.reference = el.value
      this.at = Math.min(this.at, this.end)
      this.render()
    }
    if (el.id === 'ex-allow') $('#ex-permits').inert = !el.checked
    this.remember()
  }
  stopQuestion() {
    const q = this.inflight
    if (!q || q.stopping) return
    q.stopping = true
    q.controller.abort()
    const cancel = api('lab/cancel', { request_id: q.id })
    cancel.catch(() => {
      if (this.visible && q.epoch === this.epoch) toast('本机已停止等待，服务端取消状态未知。', true)
    })
  }
  async ask(value, mode = this.model) {
    if (this.asking) return
    const text = value.trim()
    if (!text) {
      $('#ex-question').focus()
      return
    }
    if (/(sk-|bearer |api.?key|密钥|token|[a-zA-Z0-9_./+-]{36,})/i.test(text))
      throw Error('请勿在对话中填写密钥。')
    this.pause()
    const query = {
      text,
      mode,
      at: this.at,
      focus: this.focus,
      compare: this.other.recipe,
      synchronized: true,
    }
    const last = this.messages.at(-1)
    if (
      last?.answer?.receipt === this.track.receipt &&
      last.answer.at === this.at &&
      last.focus === this.focus
    ) {
      const { receipt, at, task, move = null } = last.answer
      query.prior = { receipt, at, task, move }
    }
    if (mode === 'live') {
      const p = active(this.vm)
      query.profile = p.id
      query.revision = p.revision
    }
    this.asking = true
    if (text === this.question.trim()) this.question = ''
    this.panel = 'chat'
    const entry = {
      text,
      name: this.label(),
      focus: this.focus,
      observed: this.at,
      recipe: this.track.recipe,
      comparison: this.other.recipe,
      prior: query.prior,
    }
    this.messages.push(entry)
    this.revealPanel()
    this.renderSidebar(false, true)
    this.remember()
    const epoch = this.epoch
    const pending = (this.inflight = {
      id: crypto.randomUUID().replaceAll('-', ''),
      controller: new AbortController(),
      epoch,
    })
    try {
      const answer = await this.request(
        'ask',
        { ...this.scope(), query, request_id: pending.id },
        pending.controller.signal,
      )
      if (!pending.stopping) entry.answer = answer
      else entry.error = '已停止等待。'
    } catch (error) {
      entry.error = pending.stopping
        ? mode === 'live'
          ? '已停止等待。已经发出的模型请求仍可能计费。'
          : '已停止本次追问。'
        : error.message
    } finally {
      if (this.inflight === pending) this.inflight = null
      if (epoch === this.epoch) {
        this.asking = false
        if (this.panel === 'chat') {
          this.renderSidebar(false, true)
          const last = $('.xp-turn:last-child')
          if (last) $('.xp-scroll').scrollTop = Math.min($('.xp-scroll').scrollTop, last.offsetTop + 2)
        }
      }
    }
  }
  async exportAnswer(n) {
    const entry = this.messages[n]
    if (!entry?.answer) return
    const a = entry.answer
    const [main, other] = await Promise.all([
      this.request('review', { recipe: entry.recipe, receipt: a.receipt }),
      this.request('review', { recipe: entry.comparison, receipt: a.reference }),
    ])
    if (!this.visible || !this.messages.includes(entry)) return
    // Preserve the original, possibly earlier turn. Never issue a second model request on export.
    const packet = {
      title: '时序 · 推演追问与双轨复核',
      notice: '仅供沙盘复核。按原命令重新计算两条轨迹，追问保留原回答和所引规则。',
      verified_at: main.checked_at,
      context: main.context,
      question: { text: entry.text, focus: entry.focus, observed: entry.observed, prior: entry.prior },
      replay: entry.recorded
        ? {
            source: this.guide.source,
            decision_digest: this.guide.digest,
            questions_digest: this.guide.questions,
          }
        : undefined,
      answer: a,
      baseline: main.baseline,
      execution: main.execution,
      comparison: other.execution,
    }
    download(
      `时序-追问-${this.s.ref}-${a.task}-${a.receipt.slice(0, 9)}.json`,
      JSON.stringify(packet, null, 2),
    )
  }
  async suggestion(n) {
    const answer = this.messages[n].answer
    if (answer.receipt !== this.track.receipt) throw Error('分支已切换，请在当前轨迹上重新提问。')
    const next = expected(await this.evaluate(answer.suggestion.recipe), answer.suggestion.receipt)
    if (answer.receipt !== this.track.receipt) return
    if (answer.action === 'improve' && this.at !== answer.at)
      throw Error('仿真时刻已改变，请重新比较后再预览。')
    this.accept(next)
    if (answer.suggestion.explicit?.length) {
      this.focus = answer.suggestion.explicit[0].task
      this.select(this.focus)
    }
    if (answer.action === 'recovery') this.seek(this.s.as_of)
  }
  async replan() {
    const recoveries = {}
    for (const [k, el] of $$('.xc-fault').entries()) {
      const end = readTime('ex-fault-' + k)
      if (end === null) throw Error('请用 HH:MM 输入恢复时刻。')
      recoveries[el.dataset.id] = end
    }
    const blocked = {}
    for (const box of $$('[data-transfer]'))
      if (!box.checked) (blocked[box.dataset.transfer] ??= []).push(box.value)
    const scenario = { recoveries, allow: $('#ex-allow').checked, blocked }
    const target = $('[data-ex=replan]')
    const reply = await this.request('replan', { scenario })
    if (!target.isConnected) return
    const rec = reply.decision.strategy
    this.replanned = reply.tracks
    modal(
      '重算结果 · 独立分支',
      `<div class="xc-note">回到 ${clock(this.s.as_of)} 重新排程，未沿用手动时段。按 D07 比较，优先${strategies[rec]}。检查 ${reply.decision.trials.length} 个候选。</div>
      ${Object.entries(reply.tracks)
        .map(
          ([
            id,
            t,
          ]) => `<div class="xr-proposal"><div><b>${strategies[id]}</b>${id === rec ? '<small>本次优先</small>' : ''}</div>
        <p>急单延期 ${t.metrics.urgent_delay} 分钟 · 延期 ${t.metrics.late_orders} 单 · 总延期 ${t.metrics.total_delay} 分钟</p>
        <p>${clock(t.finish)} 全部完工 · ${t.metrics.machine_changes} 项换机 · 偏移 ${t.metrics.total_shift} 分钟</p>
        ${exbutton('replanned', 'branch', '在沙盘试用' + strategies[id], id === rec ? 'primary' : 'small-button', idAttr(id))}</div>`,
        )
        .join('')}
      ${!reply.tracks.substitute ? '<p class="subtext">换机范围或当前日历下没有可用的设备替代候选。</p>' : ''}
      ${exbutton('conditions', 'undo', '返回条件', 'text-button')}`,
      'lab-dialog',
    )
  }
  async archives(scoped = false) {
    const seq = this.epoch
    const list = await api('lab/branches')
    if (this.epoch !== seq) return
    this.archive = scoped
      ? { ...list, items: list.items.filter((row) => row.source === this.context.key) }
      : list
    if (scoped) this.branches = this.archive
    modal(
      scoped ? '本轮沙盘分支' : '沙盘分支',
      archiveRows(this.archive) +
        (scoped ? exbutton('all-branches', 'history', '查看所有调度记录的分支', 'text-button') : ''),
      'lab-dialog',
    )
  }
  async load(n) {
    const row = this.archive.items[n]
    close()
    if (this.visible && this.context.key === row.source) {
      const track = expected(await this.evaluate(row.recipe), row.receipt)
      this.accept(track, row.name)
      this.focus = track.log.at(-1)?.move.task || this.focus
      this.go(track.floor, this.focus)
      return
    }
    const ref = row.ref
    if (
      !this.vm.boot.catalog.some((c) => c.ref === ref) ||
      (row.run !== null && !/^[a-f0-9]{32}$/.test(row.run))
    )
      throw Error('该分支来源不正确。')
    await this.fx.route('desk', ref, row.run, { reset: true, mobile: 'plan' })
    if (this.vm.ref === ref && origin(this.vm).run === row.run) await this.open({ row })
  }
  async save() {
    const input = $('#ex-name')
    const row = await this.request('save', { ...this.scope(), name: input.value.trim() })
    if (!input.isConnected || this.track.receipt !== row.receipt) return
    close()
    this.branches.items.unshift(row)
    if (this.current === 'trial') this.name = row.name
    if (this.current === 'pinned') this.pinnedName = row.name
    this.render()
    toast('已保存到本机沙盘分支，可从调度记录恢复。')
  }
  async transfer() {
    const t = this.track,
      vm = this.vm
    if (t.origin !== 'scenario') return
    const pseudo = {
      ref: vm.ref,
      id: vm.run?.id || null,
      context: vm.run?.context || { events: vm.s.events, allow: true },
      result: { intent: { events: t.events, hypothetical: true } },
    }
    const text = await confirmedText(pseudo, t)
    if (!this.visible || this.track !== t) return
    const draft = vm.draft.trim()
    const busy = draft && draft !== text && draft !== (vm.s.description + vm.s.instruction).trim()
    this.nextDraft = text
    modal(
      '带回调度对话',
      `<div class="xc-note">仅带回设备日历与换机条件。人工任务时刻不会写入推荐。已经按原对话核对全部条件，仍需在对话中发送并重新验证。</div>
     <p>${esc(text)}</p>
     ${busy ? '<p class="danger-link">输入框里还有草稿。已保留原文，可复制上面的条件。</p>' : ''}
     <div class="xc-bottom"><button class="small-button" data-act="close">返回沙盘</button>${busy ? '' : exbutton('carry', 'chat', '填入对话草稿', 'primary')}</div>`,
      'lab-dialog',
    )
  }
  carry() {
    if (!this.nextDraft) return
    close()
    this.exit()
    this.fx.mobilePane('chat')
    const q = $('#query')
    q.value = this.nextDraft
    q.dispatchEvent(new Event('input', { bubbles: true }))
    q.focus()
    this.nextDraft = null
  }
  async dispatch() {
    if (this.context.run || this.vm.run) {
      this.exit()
      this.fx.mobilePane('chat')
      return
    }
    const at = this.at,
      task = this.focus,
      s = this.s
    const prompt = s.instruction
      ? s.description + s.instruction
      : '请比较当前异常下的任务右移与设备替代方案，优先保障急单和交期。'
    const existing = this.vm.draft.trim()
    if (existing && existing !== prompt.trim()) {
      this.exit()
      this.fx.mobilePane('chat')
      toast('已保留正在编辑的调度草稿，请核对后发送。')
      return
    }
    const request = crypto.randomUUID()
    tab.setItem(
      pendingKey,
      JSON.stringify({ request, created: Date.now(), parent: null, ref: s.ref, task, at }),
    )
    this.exit()
    try {
      await this.fx.submit(prompt, { request_id: request })
    } catch (e) {
      tab.removeItem(pendingKey)
      throw e
    }
  }
  async action(node, e) {
    const { ex: cmd, id } = node.dataset
    if (cmd === 'load') return this.load(Number(id))
    if (!this.visible) return
    if (!['toggle', 'toggle-branch', 'pause-event'].includes(cmd)) this.pause()
    switch (cmd) {
      case 'tour':
        return jump(this, Number(id))
      case 'transfer':
        return this.transfer()
      case 'carry':
        return this.carry()
      case 'conversation':
        this.exit()
        this.fx.mobilePane('chat')
        $('#query')?.focus()
        return
      case 'exit':
        this.exit()
        return
      case 'toggle-branch':
      case 'toggle':
        return this.toggle()
      case 'pause-event':
        this.pauseEvent = !this.pauseEvent
        node.setAttribute('aria-pressed', this.pauseEvent)
        this.remember()
        return
      case 'begin':
        return this.go(this.track.start)
      case 'prev':
        return this.step(-1)
      case 'next':
        return this.step(1)
      case 'snapshot':
        return this.go(this.s.as_of)
      case 'seek': {
        const box = node.getBoundingClientRect()
        return this.go(this.axis.left + (this.axis.width * (e.clientX - box.left)) / box.width)
      }
      case 'event-path':
        this.view = 'machines'
        this.go(Number(node.dataset.at), id)
        return
      case 'goto':
        if ($('#overlay').open) close()
        return this.go(Number(node.dataset.at), id)
      case 'station':
        return inspectStation(this, id)
      case 'usage':
        close()
        return this.ask(id + ' 从开班至当前的累计加工时间与对照相比如何？', 'offline')
      case 'select':
        if ($('#overlay').open) close()
        return this.select(id, true)
      case 'order':
        this.view = 'orders'
        this.focus = this.s.tasks[this.focus].order === id ? this.focus : this.track.orders[id].last[0]
        this.vm.mobile = 'plan'
        this.fx.mobilePane('plan')
        this.select(this.focus)
        if (narrow()) $('.xl-panel').scrollIntoView({ block: 'nearest' })
        return
      case 'track':
        this.choose(id)
        return
      case 'lens':
      case 'moment':
        this.view = cmd === 'moment' ? 'events' : id
        this.revealEvent = true
        this.render()
        if (cmd === 'moment') $('.xl-panel').scrollIntoView({ block: 'nearest' })
        return
      case 'undo':
      case 'redo':
        this.rewind(cmd === 'undo')
        return
      case 'in':
      case 'out':
      case 'fit':
        this.zoom = cmd === 'fit' ? 1 : clamp(this.zoom + (cmd === 'in' ? 1 : -1), 1, 5)
        this.render(false)
        locateLane(this, this.focus)
        return
      case 'wide':
        this.wide = !this.wide
        this.mount()
        window.scrollTo({ top: 0 })
        return
      case 'panel':
        this.panel = id
        this.renderSidebar(false, id === 'chat')
        this.remember()
        return
      case 'nudge': {
        const start = readTime('ex-start')
        if (start === null) throw Error('请先填写有效时刻。')
        const n = clamp(start + Number(id), 0, Math.max(31, Math.floor(start / 1440)) * 1440 + 1439)
        $('#ex-start-day').value = String(Math.floor(n / 1440))
        $('#ex-start').value = clock(n % 1440)
        return this.checkInput(40)
      }
      case 'reset-move':
        this.cancelPreview()
        this.renderSidebar()
        return
      case 'keep':
        return this.keep(id)
      case 'compact':
        return this.ask('利用空档提前加工，保留指定。', 'offline')
      case 'improve':
        return this.ask('保留人工指定，重新比较。')
      case 'compare':
        return this.ask('与对照相比，哪些任务和订单有变化？')
      case 'cause':
        return this.ask(this.focus + ' 为什么这样安排？')
      case 'prompt':
        return this.ask(suggestions(this)[Number(id)])
      case 'stop-question':
        return this.stopQuestion()
      case 'answer-export':
        return this.exportAnswer(Number(id))
      case 'reply-move':
        return this.edit(this.messages[Number(id)].answer.move)
      case 'suggestion':
        return this.suggestion(Number(id))
      case 'conditions':
        modal('推演条件 · 从快照重算', conditions(this), 'lab-dialog')
        $('#ex-permits').inert = !$('#ex-allow').checked
        return
      case 'replan':
        return this.replan()
      case 'replanned':
        close()
        this.accept(this.replanned[id])
        this.go(this.s.as_of)
        return
      case 'archive':
        return this.archives(true)
      case 'all-branches':
        return this.archives()
      case 'save':
        modal(
          '保留沙盘分支',
          `<form id="ex-name-form"><label>分支名称<input type="text" id="ex-name" maxlength="36" required value="${esc(this.s.ref + ' · ' + names[this.track.recipe.seed] + ' · ' + (this.branches.items.length + 1))}"></label>
        <p>仅保存方案来源、推演条件和操作记录。再次打开会重新计算，不替换调度推荐。</p>
        <div class="xc-bottom"><button data-act="close" type="button" class="small-button">取消</button><button class="primary" type="submit">保存到本机</button></div></form>`,
          'lab-dialog',
        )
        $('#ex-name').select()
        return
      case 'review': {
        const t = this.track
        const report = await this.request('review', this.scope())
        if (this.track !== t || !this.visible) return
        this.reviewPacket = report
        modal('推演复核与导出', review(this, report), 'lab-dialog side')
        return
      }
      case 'download':
        return download(
          '时序-推演-' + this.s.ref + '-' + this.reviewPacket.execution.receipt.slice(0, 10) + '.json',
          JSON.stringify(this.reviewPacket, null, 2),
        )
      case 'dispatch':
        return this.dispatch()
      case 'hint':
        return modal(
          '操作与读图',
          `<h3>从开班到交付</h3><p>在时间尺上定位，使用空格播放或暂停，方向键跳转到上、下一个事件时刻。每个时刻先处理完工与日历，再处理开工。设备图只展示工序状态，不代表物理位置。</p>
        <h3>切换同一时刻的执行结果</h3><p>原计划忽略本次异常。受阻等待保持原机、原队列，并逐项等待整批窗口。正式方案和沙盘分支按选中计划执行。下方实条是当前计划，上方虚线为对照。实线箭头表示工艺依赖，虚线箭头表示同机等待。</p>
        <h3>试排时保护已执行任务</h3><p>${clock(this.s.as_of)} 的调整取开工前课程快照，播放显示本分钟事件处理后的状态。之后调整时会锁定已开工任务。调整只发生在沙盘里，可撤销、重做和保存。条件重算会回到快照另开分支。</p>
        <h3>选择调整规则</h3><p>只移此项固定指定时刻，找连续空档保留其他人的安排，联动顺延会推迟冲突的队列及后序。后两种方式把目标开工当作下限。可在右侧向智能体询问交付差异。</p>`,
          'lab-dialog',
        )
    }
  }
}
