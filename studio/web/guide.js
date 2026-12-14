// Three independently replayed operator questions. These pins never join a live conversation.
import { esc, icon, clock } from './ui.js'
const sections = { cause: '故障传播', move: '手动试排', improve: '保留指定' }
export const inReplay = (x) => x.guide && !['trial', 'pinned'].includes(x.current)
export function lesson(x) {
  if (!x.guide) return ''
  return `<div class="xg-route">
    <div><b>${icon('history', 15)} S2 实测</b><small>回放在本机复算</small></div>
    <div class="xg-steps" role="group" aria-label="定位记录中的实测问题">${x.guide.steps
      .map((step, n) => {
        const a = step.answer
        const current = x.guideIndex === n && x.track.receipt === a.receipt
        return `<button type="button" data-ex="tour" data-id="${n}" aria-pressed="${current}" title="${esc(clock(a.at) + ' · ' + step.text)}"><i>${n + 1}</i><span>${sections[a.action]}</span><small>${a.task}</small></button>`
      })
      .join(icon('right', 13))}</div>
  </div>`
}

export function recordedAnswer(x, index) {
  const step = x.guide.steps[index]
  x.guideIndex = index
  x.messages = [
    {
      ...step,
      name: x.label(step.current),
      recorded: true,
      observed: step.answer.at,
      recipe: x.tracks[step.current].recipe,
      comparison: x.tracks[step.reference].recipe,
    },
    ...x.messages.filter((t) => !t.recorded),
  ]
}

export function jump(x, index) {
  if (!x.guide || !x.guide.steps[index]) return
  const step = x.guide.steps[index]
  x.pause()
  x.cancelPreview()
  Object.assign(x, {
    focus: step.focus,
    at: step.answer.at,
    current: step.current,
    reference: step.reference,
    panel: 'chat',
    view: 'machines',
    zoom: 1,
  })
  recordedAnswer(x, index)
  if (x.visible) {
    x.render(false)
    x.announce('已复算 ' + sections[step.answer.action] + '，可在推演追问中核对依据。')
    window.scrollTo({ top: 0 })
  }
}
export function verification(x, a) {
  if (a.model.mode !== 'replay') return ''
  return `<p>复算与课程实测一致。原调用 ${a.model.recorded_requests} 次 · ${Number(a.model.usage.total_tokens)} tokens · ${esc(a.model.submitted)}。本次回放未发出模型请求。</p>
    <p>调度校验号 ${x.guide.source.slice(0, 12)} · 提问摘要 ${a.model.input_sha256.slice(0, 12)}</p>`
}
