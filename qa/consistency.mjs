// Compare the rendered desktop with the response received by the UI. No direct API calls,
// internal component state or externally supplied production fixtures are used here.
import { strict as assert } from 'node:assert'
import { randomUUID } from 'node:crypto'
import { mkdirSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { isDeepStrictEqual } from 'node:util'

process.env.DISPATCH_QA_PORT ||= '39531'
const { address, browserSession, shots } = await import('./browser-kit.mjs')
const instance = 'consistency-' + randomUUID().slice(0, 8)
const folder = join(shots, instance)
mkdirSync(folder, { recursive: true })
const results = {
  offline: true,
  instance,
  points: 0,
  readings: 0,
  stations: 0,
  operations: 0,
  pairedStations: 0,
  orderRows: 0,
  deliveryRows: 0,
  edgeChecks: 0,
  maxEdgeErrorPx: 0,
  events: 0,
  differences: 0,
  mismatches: [],
  paths: [],
}
const write = () => writeFileSync(join(folder, 'observations.json'), JSON.stringify(results, null, 2) + '\n')
const refs = ['S1', 'S2', 'S3', 'E01', 'E02', 'E03', 'E04', 'E05', 'BASE', 'EXT_A', 'EXT_B', 'EXT_C']
const taskLabels = {
  completed: '已完工',
  pending: '待开工',
  running: '加工中',
  blocked: '受阻',
  queued: '同机排队',
}
const device = {
  idle: '空闲',
  running: '加工中',
  busy: '占用',
  maintenance: '维护',
  fault: '故障',
  waiting: '等待开工',
}
const padded = (n) => String(n).padStart(2, '0')
const clock = (t) =>
  (t < 1440 ? '' : t < 2880 ? '次日 ' : '+' + Math.floor(t / 1440) + '天 ') +
  padded(Math.floor((t % 1440) / 60)) +
  ':' +
  padded(t % 60)
const span = (slot) => clock(slot.start) + '–' + clock(slot.end)
const orderResult = (o) =>
  o.delay ? '晚 ' + o.delay + ' 分' : o.due === o.end ? '压线按期' : '提前 ' + (o.due - o.end) + ' 分'
const frameAt = (track, minute) => track.frames.findLast((f) => f.at <= minute)
const work = (t, at) =>
  Object.values(t.plan).reduce((n, p) => n + Math.max(0, Math.min(at, p.end) - p.start), 0)
const queued = (row) => row.state === 'blocked' && row.rules.length === 1 && row.rules[0] === 'D16'
const taskText = (row) => taskLabels[queued(row) ? 'queued' : row.state]
const edge = (times) => times.flatMap((t) => [t - 1, t, t + 1])
const sorted = (times, min, max) =>
  [...new Set(times.filter((t) => min <= t && t <= max))].sort((a, b) => a - b)
let context
function check(field, got, expected) {
  results.readings++
  if (isDeepStrictEqual(got, expected)) return
  results.differences++
  if (results.mismatches.length < 25) {
    const mismatch = { ...context, field, got, expected }
    results.mismatches.push(mismatch)
    if (results.mismatches.length < 4) console.error('MISMATCH', mismatch)
  }
}

// Only the visible operators' controls, labels, accessibility names and bar positions.
function readDisplay() {
  const elem = (selector, root = document) => root.querySelector(selector)
  const list = (selector, root = document) => [...root.querySelectorAll(selector)]
  const text = (selector, root) => elem(selector, root).innerText.trim().replace(/\s+/g, ' ')
  const scrub = elem('#ex-scrub')
  return {
    clock: text('[data-ex-clock]'),
    aside: text('[data-ex-clock-side]'),
    slider: [Number(scrub.value), Number(scrub.min), Number(scrub.max), scrub.getAttribute('aria-valuetext')],
    current: elem('.ex-track [aria-pressed=true]').dataset.id,
    reference: elem('#ex-compare').value,
    tick: text('.ex-latest b'),
    counts: list('.ex-counts b').map((el) => el.innerText),
    kpi: list('.ex-kpis strong').map((el) => Number(el.innerText)),
    delta: text('.ex-go-delta em'),
    focus: elem('#ex-focus').value,
    status: text('.xp-status'),
    reservation: text('.xp-reservation span'),
    reason: text('.xp-guide p'),
    cells: list('.ex-station').map((el) => ({
      id: el.dataset.id,
      label: text('.ex-station-label em', el),
      job: text('.ex-station-readout > span', el),
      value: text('[data-station-value]', el),
      title: el.title,
    })),
    needle: elem('.xl-needle') && text('.xl-needle b'),
    marker: elem('.xl-needle')?.getBoundingClientRect().left,
    calendar: list('.xl-hold').map((el) => [
      el.closest('.xl-line').dataset.lane,
      Number(el.dataset.at),
      el.getBoundingClientRect().left,
      el.getBoundingClientRect().right,
    ]),
    blocks: list('.xl-block').map((el) => ({
      task: el.dataset.id,
      left: el.getBoundingClientRect().left,
      right: el.getBoundingClientRect().right,
      track: el.closest('.xl-line').dataset.lane,
      label: el.getAttribute('aria-label'),
      locked: Boolean(el.dataset.locked),
      percent: parseFloat(elem('.xl-fill', el).style.width),
    })),
    orders: list('.by-order .xl-line').map((el) => [
      el.dataset.lane,
      text('.xl-due span', el),
      text('.xl-label small', el),
      elem('.xl-due', el).getBoundingClientRect().left,
    ]),
    sync: elem('.xs-comparison') && text('.xs-now b'),
    work: list('.xs-comparison .xs-title').map((el) => [
      elem('[data-work]', el).dataset.work,
      ...list('.xs-totals b', el).map((n) => Number(n.innerText)),
    ]),
    paired: list('.xs-row').map((row) => ({
      id: elem('.xs-label', row).dataset.id,
      states: list('.xs-slot', row).map((el) => [
        text('.xs-state', el),
        text('b', el),
        elem('small', el)?.innerText.trim() || '',
      ]),
    })),
  }
}

function inspect(s, track, other, ui) {
  const { current, reference, at, lens } = context
  const f = frameAt(track, at)
  check('trajectory', [ui.current, ui.reference], [current, reference])
  check('clock', [ui.clock, ui.aside], [clock(at), clock(at)])
  check('slider', ui.slider, [at, track.start, Math.max(track.end, other.end), clock(at)])
  // An event may belong to the first day while a paired clock spans later dates.
  const firstDay = f.at < 1440 && [track, other].some((t) => t.end >= 1440)
  check('last event', ui.tick, (firstDay ? '首日 ' : '') + clock(f.at))
  const counts = f.counts
  const q = Object.values(f.tasks).filter(queued).length
  check('counts', ui.counts, [
    String(counts.running),
    String(counts.blocked - q),
    ...(q ? [String(q)] : []),
    counts.completed + '/' + Object.keys(s.tasks).length,
  ])
  const delta = track.metrics.total_delay - other.metrics.total_delay
  check('orders on time and delay', ui.kpi, [
    Object.keys(track.orders).length - track.metrics.late_orders,
    track.metrics.total_delay,
  ])
  check(
    'delay vs reference',
    ui.delta.endsWith(delta ? (delta > 0 ? '多 ' : '少 ') + Math.abs(delta) + ' 分' : '持平'),
    true,
  )
  const focus = track.plan[ui.focus]
  const state = f.tasks[ui.focus]
  check('focus ' + ui.focus, ui.status, taskText(state))
  check('schedule ' + ui.focus, ui.reservation, focus.machine + ' ' + span(focus))
  if (state.reason) check('waiting reason', ui.reason.includes(state.reason), true)
  if (state.state === 'running')
    check('processed minutes', ui.reason.includes('已加工 ' + (at - focus.start) + ' 分钟'), true)
  check('resource count', ui.cells.length, Object.keys(s.machines).length)
  for (const cell of ui.cells) {
    const m = f.machines[cell.id]
    const task = m.task || m.queue[0]
    const holds = track.events.filter((e) => m.active.includes(e.id))
    const slot = task && track.plan[task]
    const value = m.task
      ? Math.floor((100 * (at - slot.start)) / (slot.end - slot.start)) + '%'
      : holds.length
        ? clock(Math.max(...holds.map((e) => e.end)))
        : task
          ? clock(slot.start)
          : '—'
    check(cell.id + ' resource', cell.label, m.state === 'waiting' ? '待开工' : device[m.state])
    check(cell.id + ' readout', cell.value, value)
    if (task) check(cell.id + ' operation', cell.job.endsWith(task), true)
    if (m.queue.length) check(cell.id + ' queue', cell.title.includes(m.queue.join(' → ')), true)
    results.stations++
  }
  if (lens === 'parallel') {
    check('paired clock', ui.sync, clock(at))
    check('paired rows', ui.paired.length, Object.keys(s.machines).length)
    for (const [index, t] of [other, track].entries()) {
      const comparison = frameAt(t, at)
      const { completed, delivered } = comparison.counts
      check('work ' + index, ui.work[index], [index ? current : reference, completed, delivered, work(t, at)])
      for (const row of ui.paired) {
        const stock = comparison.machines[row.id]
        const [label, assignment, remaining] = row.states[index]
        const id = row.id + ' side ' + index
        check(id, label, device[stock.state])
        if (stock.task) {
          const p = t.plan[stock.task]
          check(id + ' interval', assignment, stock.task + ' · ' + span(p))
          check(id + ' remaining', remaining, '剩余 ' + (p.end - at) + ' 分')
        } else if (stock.active.length) {
          for (const eid of stock.active) {
            const event = t.events.find((e) => e.id === eid)
            check(id + ' occupied', assignment.includes(clock(event.end)), true)
          }
        } else if (stock.queue.length) {
          const first = stock.queue[0]
          check(id + ' next', assignment, '下一项 ' + first + ' · ' + clock(t.plan[first].start))
        } else check(id + ' idle', assignment, '无后续任务')
        results.pairedStations++
      }
    }
  } else {
    // Match the rendered edges to an independently positioned time cursor. This
    // catches stale bar geometry even when labels and progress look correct.
    const aligns = (label, x) => {
      const error = Math.abs(x - ui.marker)
      results.maxEdgeErrorPx = Math.max(results.maxEdgeErrorPx, error)
      results.edgeChecks++
      check(label + ' px alignment', error < 1 ? true : error, true)
    }
    if (lens === 'machines') {
      const outages = track.events.filter((e) => e.kind !== 'material')
      check('calendar bands', ui.calendar.length, outages.length)
      for (const [machine, start, left, right] of ui.calendar) {
        const event = outages.find((e) => machine === e.target && e.start === start)
        assert.ok(event, machine + ' ' + start)
        if (at === start) aligns(event.id + ' onset', left)
        if (at === event.end) aligns(event.id + ' release', right)
      }
    }
    check('Gantt cursor', ui.needle, clock(at))
    check('Gantt count', ui.blocks.length, Object.keys(track.plan).length)
    for (const bar of ui.blocks) {
      const i = bar.task
      const p = track.plan[i]
      if (at === p.start) aligns(i + ' start', bar.left)
      if (at === p.end) aligns(i + ' end', bar.right)
      check(i + ' lane', bar.track, lens === 'orders' ? s.tasks[i].order : p.machine)
      check(i + ' slot', bar.label.includes(p.machine + ' ' + span(p)), true)
      check(i + ' state', bar.label.endsWith(taskText(f.tasks[i])), true)
      const expected = Math.min(100, Math.max(0, ((at - p.start) * 100) / (p.end - p.start)))
      check(i + ' progress', Math.abs(bar.percent - expected) < 0.001, true)
      const frozen =
        current === 'nominal' ||
        s.tasks[i].protected ||
        (at > s.as_of && p.start <= at) ||
        (track.manual && at < track.floor)
      check(i + ' lock', bar.locked, frozen)
      results.operations++
    }
    if (lens === 'orders') {
      check('order count', ui.orders.length, Object.keys(track.orders).length)
      for (const [job, due, margin, edge] of ui.orders) {
        if (at === track.orders[job].due) aligns(job + ' due', edge)
        check(
          job + ' delivery',
          [due, margin],
          ['交期 ' + clock(track.orders[job].due), orderResult(track.orders[job])],
        )
        results.orderRows++
      }
    }
  }
  results.points++
}

try {
  await browserSession(
    async ({ page, click, wait, errors, browser }) => {
      results.browser = browser.version()
      results.viewport = page.viewportSize()
      await page.route('**/*', (route) => {
        if (new URL(route.request().url()).origin === address) return route.continue()
        errors.push('Nonlocal request blocked')
        return route.abort()
      })
      const act = (name) => click('[data-act="' + name + '"]')
      const go = (name, id) => click('[data-ex="' + name + '"]' + (id ? '[data-id="' + id + '"]' : ''))
      const received = async (path, fn) => {
        const [r] = await Promise.all([
          page.waitForResponse(address + '/api/' + path, { timeout: 20000 }),
          fn(),
        ])
        assert.equal(r.status(), 200, path)
        return r.json()
      }
      const chosen = (id) => wait('.ex-track [data-id="' + id + '"][aria-pressed=true]')
      const scrub = page.locator('#ex-scrub')
      async function exercise(s, tracks, current, reference, extras = []) {
        const track = tracks[current]
        const other = tracks[reference]
        if (current !== 'trial') await go('track', current)
        await chosen(current)
        if ((await page.inputValue('#ex-compare')) !== reference)
          await page.selectOption('#ex-compare', reference)
        const times = track.frames.map((f) => f.at)
        const both = [...times, ...other.frames.map((f) => f.at)]
        const end = Math.max(track.end, other.end)
        const orders = Object.values(track.orders)
        const windows = {
          machines: [...edge(times), ...extras, end],
          orders: [s.as_of, ...orders.flatMap((o) => [o.end, o.due]), end],
          parallel: [...edge(both), ...extras],
        }
        const path = {
          ref: s.ref,
          current,
          reference,
          plan: track.plan_sha256,
          finish: track.finish,
          delay: track.metrics.total_delay,
          views: {},
        }
        for (const [lens, minutes] of Object.entries(windows)) {
          await click('.xl-toolbar [data-ex=lens][data-id=' + lens + ']')
          if (lens === 'orders') {
            const last = orders.sort((a, b) => b.end - a.end)[0].last[0]
            await page.selectOption('#ex-focus', last)
            assert.equal(await page.inputValue('#ex-focus'), last)
          }
          path.views[lens] = sorted(minutes, track.start, end)
          for (const at of path.views[lens]) {
            context = { ref: s.ref, current, reference, at, lens }
            await scrub.fill(String(at))
            const ui = await page.evaluate(readDisplay)
            inspect(s, track, other, ui)
            if (at === s.as_of && lens === 'machines') {
              path.snapshot = {
                clock: ui.clock,
                focus: ui.focus,
                state: ui.status,
                stations: ui.cells.map(({ id, label, job, value }) => [id, label, job, value]),
                kpi: ui.kpi,
                comparison: ui.delta,
              }
            }
            if (at === track.finish && lens === 'parallel') path.atFinish = { clock: ui.clock, work: ui.work }
          }
        }
        await go('snapshot')
        await click('.xl-toolbar [data-ex=lens][data-id=delta]')
        context = { ref: s.ref, current, reference, at: s.as_of, lens: 'delta' }
        const delta = await page.evaluate(() => ({
          metrics: [...document.querySelectorAll('.xd-metrics > div')].map((el) => [
            el.querySelector('small').innerText,
            parseInt(el.querySelector('b').innerText, 10),
            el.querySelector('em').innerText,
          ]),
          rows: [...document.querySelectorAll('button.xd-row')].map((el) => [
            el.dataset.id,
            ...[...el.children].slice(1).map((c) => c.innerText.trim().replace(/\s+/g, ' ')),
          ]),
        }))
        const keys = {
          急单延期: 'urgent_delay',
          延期订单: 'late_orders',
          总延期: 'total_delay',
          换机任务: 'machine_changes',
          变更任务: 'task_changes',
          总偏移: 'total_shift',
        }
        const signed = (n) => (n > 0 ? '+' : '') + n
        check('metric count', delta.metrics.length, Object.keys(keys).length)
        for (const [label, value, difference] of delta.metrics) {
          const k = keys[label]
          const d = track.metrics[k] - other.metrics[k]
          check('metric ' + label, [value, difference], [track.metrics[k], d ? signed(d) : '持平'])
        }
        check('delivery count', delta.rows.length, orders.length)
        for (const [id, ...row] of delta.rows) {
          const a = track.orders[id],
            b = other.orders[id]
          const d = a.end - b.end
          check(id + ' vs reference', row, [
            clock(b.end),
            clock(a.end),
            clock(a.due),
            d ? signed(d) + ' 分' : '—',
            orderResult(a),
          ])
          results.deliveryRows++
        }
        await click('.xl-toolbar [data-ex=lens][data-id=events]')
        context.lens = 'events'
        const log = await page.evaluate(() =>
          [...document.querySelectorAll('.xl-frame')].map((el) => [
            el.querySelector('.xl-timestamp').innerText.trim(),
            el.classList.contains('active'),
            ...[...el.querySelectorAll('.xl-event')].map((v) => v.innerText.trim()),
          ]),
        )
        check('frame count', log.length, track.frames.length)
        for (const [index, f] of track.frames.entries()) {
          check('ledger at ' + f.at, log[index], [
            clock(f.at),
            f.at === s.as_of,
            ...f.changes.map((c) => c.text),
          ])
          results.events += f.changes.length
        }
        results.paths.push(path)
        await click('.xl-toolbar [data-ex=lens][data-id=machines]')
      }
      for (const ref of refs) {
        await act('scenes')
        const snap = await received('snapshots/' + ref, () =>
          click('#overlay [data-act=scene][data-id=' + ref + ']'),
        )
        const s = snap.snapshot
        assert.equal(s.ref, ref)
        await wait('.switcher:has-text("' + (ref === 'BASE' ? '基础车间' : ref) + '")')
        const raw = await received('lab/open', () => act('execution'))
        await chosen('disrupted')
        const { tracks, context: ctx } = await received('lab/open', () => go('dispatch'))
        assert.equal(ctx.snapshot, s.digest)
        assert.equal(ctx.ref, ref)
        await chosen(ctx.recommended)
        for (const seed of ['nominal', 'disrupted'])
          assert.deepEqual(raw.tracks[seed].frames, tracks[seed].frames)
        for (const seed of ['nominal', 'disrupted', 'right_shift', 'substitute']) {
          const compare =
            seed === 'disrupted' ? 'nominal' : seed === 'right_shift' ? 'substitute' : 'disrupted'
          await exercise(s, tracks, seed, compare)
        }
        if (ref === 'S2') {
          await page.selectOption('#ex-focus', 'T05')
          await page.fill('#ex-start', '11:10')
          await wait('[data-ex=keep][data-id=flow]')
          const trial = await received('lab/evaluate', () => go('keep', 'flow'))
          assert.equal(trial.orders.J02.delay, 10)
          await exercise(s, { ...tracks, trial }, 'trial', 'substitute')
        }
        if (ref === 'E05') {
          await go('conditions')
          await page.selectOption('#ex-fault-0-day', '30')
          await page.fill('#ex-fault-0', '10:00')
          const reply = await received('lab/replan', () => go('replan'))
          const trial = reply.tracks.right_shift
          assert.ok(trial.finish > 30 * 1440)
          await go('replanned', 'right_shift')
          await exercise(s, { ...tracks, trial }, 'trial', 'substitute', edge([1440, 2880, 30 * 1440]))
        }
        console.log(ref, results.points, 'samples', results.differences, 'differences')
        write()
        await go('exit')
        await wait('.switcher')
      }
      results.errors = errors
      assert.equal(results.differences, 0)
    },
    instance,
    { offline: true },
  )
  results.complete = true
} finally {
  results.distinctTrackMinutes = results.paths.reduce(
    (n, path) => n + new Set(Object.values(path.views).flat()).size,
    0,
  )
  write()
  console.log(folder, results.distinctTrackMinutes, 'distinct trajectory minutes')
}
